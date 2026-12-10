import os
import sys
import json
import threading
import webbrowser
import traceback
from urllib.parse import urlparse, parse_qs
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
import numpy as np
import pandas as pd

# 确保当前脚本所在目录在 sys.path 中，以便直接导入同目录下的 smc_fvg_ifvg_analyzer.py
CURRENT_DIR = os.path.dirname(os.path.abspath(__file__))
if CURRENT_DIR not in sys.path:
    sys.path.insert(0, CURRENT_DIR)

try:
    from smc_fvg_ifvg_analyzer import SMCAnalyzer, fetch_us_stock_data, generate_mock_ohlc
except ImportError as e:
    print(f"❌ 导入 smc_fvg_ifvg_analyzer.py 失败: {e}")
    print("请确保 smc_web_app.py 与 smc_fvg_ifvg_analyzer.py 位于同一个文件夹中！")
    sys.exit(1)


# 周期预设映射：(默认回溯跨度, 默认最小FVG比例)
TIMEFRAME_CONFIG = {
    "15m": ("1mo", 0.0005),
    "1h":  ("2mo", 0.0008),
    "4h":  ("3mo", 0.0010),
    "1d":  ("1y",  0.0020),
    "1wk": ("3y",  0.0030),
}

# 全局缓存最近一次分析结果，方便一键导出高清 PNG 到 smc_charts 目录
LAST_ANALYSIS_STATE = {
    "analyzer": None,
    "symbol": "NVDA",
    "interval": "4h",
    "data_label": "NVDA (4h)"
}


def format_ts(ts, is_daily: bool = False) -> str:
    """将 Timestamp 安全转换为前端易读的字符串"""
    s = str(ts)
    return s[:10] if is_daily else s[:16]


def _simulate_zone_trade(
    df: pd.DataFrame,
    start_bar: int,
    end_bar: int,
    direction: str,
    top: float,
    bottom: float,
    atr: float
):
    """在历史 K 线上回测单次 FVG / iFVG 回踩限价单的盈亏结果 (1:1.5R 与 1:2.0R)"""
    n = len(df)
    opens = df["open"].values
    highs = df["high"].values
    lows = df["low"].values
    closes = df["close"].values

    zone_h = max(top - bottom, atr * 0.25)
    buffer = max(zone_h * 0.45, atr * 0.35)

    entry_bar = None
    entry_price = None
    stop_loss = None

    # 1. 寻找价格回踩缺口触发入场的 K 线
    for idx in range(start_bar, min(end_bar + 1, n - 1)):
        if direction == "BULLISH":
            if lows[idx] <= top and closes[idx] >= bottom - buffer * 0.5:
                entry_bar = idx
                entry_price = min(top, float(opens[idx])) if opens[idx] < top else top
                stop_loss = bottom - buffer
                break
        else:
            if highs[idx] >= bottom and closes[idx] <= top + buffer * 0.5:
                entry_bar = idx
                entry_price = max(bottom, float(opens[idx])) if opens[idx] > bottom else bottom
                stop_loss = top + buffer
                break

    if entry_bar is None or entry_price is None or stop_loss is None:
        return None

    risk = abs(entry_price - stop_loss)
    if risk <= 1e-6:
        return None

    tp_15 = entry_price + 1.5 * risk if direction == "BULLISH" else entry_price - 1.5 * risk
    tp_20 = entry_price + 2.0 * risk if direction == "BULLISH" else entry_price - 2.0 * risk

    res_15 = None
    res_20 = None

    # 2. 从入场次根 K 线开始追踪是否先触及止盈或止损
    for j in range(entry_bar + 1, n):
        if direction == "BULLISH":
            hit_sl = lows[j] <= stop_loss
            hit_15 = highs[j] >= tp_15
            hit_20 = highs[j] >= tp_20
        else:
            hit_sl = highs[j] >= stop_loss
            hit_15 = lows[j] <= tp_15
            hit_20 = lows[j] <= tp_20

        if res_15 is None:
            if hit_sl:
                res_15 = False
            elif hit_15:
                res_15 = True

        if res_20 is None:
            if hit_sl:
                res_20 = False
            elif hit_20:
                res_20 = True

        if res_15 is not None and res_20 is not None:
            break

    if res_15 is None:
        return None

    return {
        "win_15": bool(res_15),
        "win_20": bool(res_20) if res_20 is not None else False,
    }


def generate_trading_plan_and_stats(
    analyzer: SMCAnalyzer,
    candles: list,
    swings: list,
    structures: list,
    fvgs: list
) -> dict:
    """结合历史回测统计与当前 SMC 多空结构，生成交易计划、胜率与情景概率"""
    df = analyzer.df
    n = len(df)
    latest_close = candles[-1]["close"]

    # 1. 计算 ATR(14) 作为动态波动率基准
    highs = df["high"].values
    lows = df["low"].values
    closes = df["close"].values
    prev_closes = np.roll(closes, 1)
    prev_closes[0] = closes[0]
    tr = np.maximum(
        highs - lows,
        np.maximum(np.abs(highs - prev_closes), np.abs(lows - prev_closes))
    )
    atr = float(pd.Series(tr).rolling(14, min_periods=1).mean().iloc[-1])
    atr = max(atr, latest_close * 0.003)

    # 2. 对当前标的历史 FVG 与 iFVG 信号进行真实回测统计
    fvg_trades = []
    ifvg_trades = []

    for f in analyzer.fvgs:
        prior_structs = [s for s in analyzer.structures if s.index <= f.created_index]
        is_trend_aligned = (prior_structs[-1].direction == f.direction) if prior_structs else True
        if is_trend_aligned:
            end_search = f.inverted_index if f.is_inverted and f.inverted_index is not None else (n - 2)
            t_res = _simulate_zone_trade(df, f.created_index + 1, end_search, f.direction, f.top, f.bottom, atr)
            if t_res is not None:
                fvg_trades.append(t_res)

        if f.is_inverted and f.inverted_index is not None and f.ifvg_direction:
            t_ifvg = _simulate_zone_trade(df, f.inverted_index + 1, n - 2, f.ifvg_direction, f.top, f.bottom, atr)
            if t_ifvg is not None:
                ifvg_trades.append(t_ifvg)

    all_trades = fvg_trades + ifvg_trades
    total_samples = len(all_trades)

    def calc_wr(trades_list, key="win_15", fallback=54.0):
        if not trades_list:
            return fallback
        wins = sum(1 for t in trades_list if t[key])
        return round(wins / len(trades_list) * 100.0, 1)

    overall_wr_15 = calc_wr(all_trades, "win_15", 54.5)
    overall_wr_20 = calc_wr(all_trades, "win_20", 46.0)
    fvg_wr_15 = calc_wr(fvg_trades, "win_15", 53.0)
    ifvg_wr_15 = calc_wr(ifvg_trades, "win_15", 57.5)

    p_win = overall_wr_15 / 100.0
    expectancy_r = round(p_win * 1.5 - (1.0 - p_win) * 1.0, 2)

    # 3. 多空共振因子评分与三情景概率计算
    bull_score = 20.0
    bear_score = 20.0
    range_score = 18.0
    confluence_reasons = []

    if analyzer.current_trend == "BULLISH":
        bull_score += 34.0
        confluence_reasons.append("主趋势结构 (Market Structure) 处于多头排列 (BULLISH)")
    elif analyzer.current_trend == "BEARISH":
        bear_score += 34.0
        confluence_reasons.append("主趋势结构 (Market Structure) 处于空头排列 (BEARISH)")
    else:
        range_score += 25.0
        confluence_reasons.append("当前市场尚未形成单边结构突破，处于中性震荡区间")

    if structures:
        last_st = structures[-1]
        weight = 22.0 if last_st["type"] == "CHoCH" else 16.0
        if last_st["direction"] == "BULLISH":
            bull_score += weight
            confluence_reasons.append(f"最近结构信号为看涨 {last_st['type']} (突破 ${last_st['broken_price']:.2f})")
        else:
            bear_score += weight
            confluence_reasons.append(f"最近结构信号为看跌 {last_st['type']} (跌破 ${last_st['broken_price']:.2f})")

    active_ifvgs = [f for f in fvgs if f["is_inverted"] and not f["ifvg_mitigated"]]
    active_fvgs = [f for f in fvgs if not f["is_inverted"] and not f["mitigated"]]

    bull_ifvgs = [z for z in active_ifvgs if z["ifvg_direction"] == "BULLISH"]
    bear_ifvgs = [z for z in active_ifvgs if z["ifvg_direction"] == "BEARISH"]
    bull_fvgs = [z for z in active_fvgs if z["direction"] == "BULLISH"]
    bear_fvgs = [z for z in active_fvgs if z["direction"] == "BEARISH"]

    bull_score += min(24.0, len(bull_ifvgs) * 14.0 + len(bull_fvgs) * 8.0)
    bear_score += min(24.0, len(bear_ifvgs) * 14.0 + len(bear_fvgs) * 8.0)

    if bull_ifvgs or bear_ifvgs:
        range_score -= 4.0
    if not active_ifvgs and not active_fvgs:
        range_score += 14.0

    total_score = max(1.0, bull_score + bear_score + range_score)
    bull_prob = int(round(bull_score / total_score * 100))
    bear_prob = int(round(bear_score / total_score * 100))
    range_prob = max(5, 100 - bull_prob - bear_prob)
    diff = 100 - (bull_prob + bear_prob + range_prob)
    if bull_prob >= bear_prob:
        bull_prob += diff
    else:
        bear_prob += diff

    # 4. 构建多情景交易计划矩阵 (Plan A 主推 / Plan B 深层流动性区 / Plan C 逆势反转剧本)
    primary_side = "LONG" if bull_prob >= bear_prob else "SHORT"
    unbroken_highs = sorted(
        [s["price"] for s in swings if s["type"] == "HIGH" and not s["broken"] and s["price"] > latest_close]
    )
    unbroken_lows = sorted(
        [s["price"] for s in swings if s["type"] == "LOW" and not s["broken"] and s["price"] < latest_close],
        reverse=True
    )

    def _build_plan_card(
        plan_id: str,
        tag: str,
        side: str,
        title: str,
        setup_source: str,
        entry_low: float,
        entry_high: float,
        est_wr: float,
        prob_weight: int,
        trigger_cond: str,
        reasons: list
    ) -> dict:
        e_low = round(min(entry_low, entry_high), 2)
        e_high = round(max(entry_low, entry_high), 2)
        e_opt = round((e_low + e_high) / 2.0, 2)
        zone_h = max(e_high - e_low, atr * 0.3)

        if side == "LONG":
            sl = round(e_low - max(zone_h * 0.5, atr * 0.45), 2)
            risk = max(0.01, e_opt - sl)
            tp1 = round(e_opt + risk * 1.5, 2)
            bsl = next((p for p in unbroken_highs if p >= e_opt + risk * 2.0), None)
            tp2 = round(bsl, 2) if bsl else round(e_opt + risk * 2.5, 2)
            tp3 = round(e_opt + risk * 3.5, 2)
            rr = round((tp2 - e_opt) / risk, 2)
        else:
            sl = round(e_high + max(zone_h * 0.5, atr * 0.45), 2)
            risk = max(0.01, sl - e_opt)
            tp1 = round(e_opt - risk * 1.5, 2)
            ssl = next((p for p in unbroken_lows if p <= e_opt - risk * 2.0), None)
            tp2 = round(ssl, 2) if ssl else round(e_opt - risk * 2.5, 2)
            tp3 = round(e_opt - risk * 3.5, 2)
            rr = round((e_opt - tp2) / risk, 2)

        r_pct = round(abs(e_opt - sl) / max(e_opt, 1e-4) * 100.0, 2)
        pos_pct = min(100, max(10, int(round(1.5 / max(r_pct, 0.3) * 100))))

        return {
            "id": plan_id,
            "tag": tag,
            "side": side,
            "title": title,
            "setup_source": setup_source,
            "estimated_win_rate": round(min(84.0, max(38.0, est_wr)), 1),
            "probability_weight": int(prob_weight),
            "rr_ratio": rr,
            "entry_low": e_low,
            "entry_high": e_high,
            "entry_optimal": e_opt,
            "stop_loss": sl,
            "risk_pct": r_pct,
            "tp1": tp1,
            "tp2": tp2,
            "tp3": tp3,
            "suggested_pos_pct": pos_pct,
            "trigger_condition": trigger_cond,
            "reasons": reasons[:4],
        }

    plans = []

    if primary_side == "LONG":
        # 收集所有位于现价下方的看涨 iFVG 与 FVG（按距离现价由近到远排序）
        all_bull_zones = sorted(
            [dict(z, _kind="iFVG") for z in bull_ifvgs if z["bottom"] <= latest_close + atr * 0.5]
            + [dict(z, _kind="FVG") for z in bull_fvgs if z["bottom"] <= latest_close + atr * 0.5],
            key=lambda x: abs(latest_close - x["mid"])
        )

        # --- Plan A: 主推高胜率回踩做多 ---
        if all_bull_zones:
            z1 = all_bull_zones[0]
            a_low, a_high = z1["bottom"], z1["top"]
            a_src = f"看涨{'反转 ' if z1['_kind'] == 'iFVG' else ''}{z1['_kind']} #{z1['id']} 支撑区"
            a_wr = (ifvg_wr_15 if z1["_kind"] == "iFVG" else fvg_wr_15) + 5.5
            a_reasons = list(confluence_reasons) + [
                f"回踩下方 {a_src} (${a_low:.2f} - ${a_high:.2f}) 形成机构买盘共振"
            ]
        else:
            a_low = latest_close - atr * 0.85
            a_high = latest_close - atr * 0.35
            a_src = "ATR 斐波那契 OTE 回调区间"
            a_wr = overall_wr_15 + 3.0
            a_reasons = list(confluence_reasons) + ["等待价格回踩 0.618-0.786 OTE 折价区企稳"]

        if unbroken_highs:
            a_reasons.append(f"上方 ${unbroken_highs[0]:.2f} 存在未猎杀买方流动性池 (BSL)")

        plan_a = _build_plan_card(
            plan_id="plan_a",
            tag="Plan A · 主推高胜率",
            side="LONG",
            title="顺势回踩低吸做多 (Primary Long)",
            setup_source=a_src,
            entry_low=a_low,
            entry_high=a_high,
            est_wr=a_wr + (4.0 if analyzer.current_trend == "BULLISH" else 0.0),
            prob_weight=bull_prob,
            trigger_cond=f"价格回落至 ${min(a_low, a_high):.2f}-${max(a_low, a_high):.2f} 出现下影线止跌或小周期 CHoCH 确认后入场。",
            reasons=a_reasons,
        )
        plans.append(plan_a)

        # --- Plan B: 深层流动性猎杀 / 次级缺口低吸 ---
        deeper_zones = [z for z in all_bull_zones[1:] if z["top"] < plan_a["entry_low"]]
        if deeper_zones:
            z2 = deeper_zones[0]
            b_low, b_high = z2["bottom"], z2["top"]
            b_src = f"深层看涨 {z2['_kind']} #{z2['id']} 机构需求区"
            b_wr = (ifvg_wr_15 if z2["_kind"] == "iFVG" else fvg_wr_15) + 2.0
            b_reasons = [
                f"若 Plan A 浅回调未能守住，下方 {b_src} (${b_low:.2f}-${b_high:.2f}) 为第二道强防守",
                "深折价区 (Deep Discount) 入场具备更优的盈亏比空间"
            ]
        elif unbroken_lows:
            ssl_p = unbroken_lows[0]
            b_low, b_high = ssl_p - atr * 0.25, ssl_p + atr * 0.20
            b_src = f"卖方流动性池 SSL (${ssl_p:.2f}) 假跌破回收"
            b_wr = overall_wr_15
            b_reasons = [
                f"主力量常先向下扫荡 ${ssl_p:.2f} 处多头止损盘 (Liquidity Sweep) 后再拉升",
                "等待刺穿前低后实体迅速收回至前低上方时右侧切入"
            ]
        else:
            b_low, b_high = plan_a["stop_loss"] - atr * 0.65, plan_a["stop_loss"] - atr * 0.15
            b_src = "极端折价区 (2x ATR 深度需求带)"
            b_wr = overall_wr_15 - 3.0
            b_reasons = ["极端洗盘情况下的深折价分批接多预案"]

        plan_b = _build_plan_card(
            plan_id="plan_b",
            tag="Plan B · 深层共振区",
            side="LONG",
            title="流动性扫荡 / 深折价做多 (Deep Sweep Long)",
            setup_source=b_src,
            entry_low=b_low,
            entry_high=b_high,
            est_wr=b_wr,
            prob_weight=max(15, range_prob),
            trigger_cond=f"若加速下探扫掉浅层多单止损，关注 ${min(b_low, b_high):.2f}-${max(b_low, b_high):.2f} 缩量止跌承接。",
            reasons=b_reasons,
        )
        plans.append(plan_b)

        # --- Plan C: 支撑失守逆势转空剧本 ---
        c_low = plan_a["stop_loss"] - atr * 0.20
        c_high = plan_a["stop_loss"] + atr * 0.15
        plan_c = _build_plan_card(
            plan_id="plan_c",
            tag="Plan C · 破位反转剧本",
            side="SHORT",
            title="支撑失效转空追击 (CHoCH Breakdown Short)",
            setup_source=f"跌破 ${plan_a['stop_loss']:.2f} 转化看跌 iFVG",
            entry_low=c_low,
            entry_high=c_high,
            est_wr=max(44.0, overall_wr_15 - 4.0),
            prob_weight=bear_prob,
            trigger_cond=f"当 K 线实体收盘有效跌破 ${plan_a['stop_loss']:.2f}，原多头计划作废，反抽该破位区转空。",
            reasons=[
                f"实体跌破关键防守位 ${plan_a['stop_loss']:.2f} 意味着多头结构被破坏 (CHoCH)",
                "原支撑区发生角色互换 (S/R Flip) 转化为看跌 iFVG 阻力"
            ],
        )
        plans.append(plan_c)

    else:
        # 收集所有位于现价上方的看跌 iFVG 与 FVG（按距离现价由近到远排序）
        all_bear_zones = sorted(
            [dict(z, _kind="iFVG") for z in bear_ifvgs if z["top"] >= latest_close - atr * 0.5]
            + [dict(z, _kind="FVG") for z in bear_fvgs if z["top"] >= latest_close - atr * 0.5],
            key=lambda x: abs(latest_close - x["mid"])
        )

        # --- Plan A: 主推高胜率反弹做空 ---
        if all_bear_zones:
            z1 = all_bear_zones[0]
            a_low, a_high = z1["bottom"], z1["top"]
            a_src = f"看跌{'反转 ' if z1['_kind'] == 'iFVG' else ''}{z1['_kind']} #{z1['id']} 阻力区"
            a_wr = (ifvg_wr_15 if z1["_kind"] == "iFVG" else fvg_wr_15) + 5.5
            a_reasons = list(confluence_reasons) + [
                f"反弹测试上方 {a_src} (${a_low:.2f} - ${a_high:.2f}) 形成机构抛压共振"
            ]
        else:
            a_low = latest_close + atr * 0.35
            a_high = latest_close + atr * 0.85
            a_src = "ATR 斐波那契 OTE 反弹阻力区"
            a_wr = overall_wr_15 + 3.0
            a_reasons = list(confluence_reasons) + ["等待价格反弹至 0.618-0.786 OTE 溢价区受阻"]

        if unbroken_lows:
            a_reasons.append(f"下方 ${unbroken_lows[0]:.2f} 存在未猎杀卖方流动性池 (SSL)")

        plan_a = _build_plan_card(
            plan_id="plan_a",
            tag="Plan A · 主推高胜率",
            side="SHORT",
            title="顺势反弹阻击做空 (Primary Short)",
            setup_source=a_src,
            entry_low=a_low,
            entry_high=a_high,
            est_wr=a_wr + (4.0 if analyzer.current_trend == "BEARISH" else 0.0),
            prob_weight=bear_prob,
            trigger_cond=f"价格反弹进入 ${min(a_low, a_high):.2f}-${max(a_low, a_high):.2f} 出现长上影线受阻或小周期 CHoCH 确认后做空。",
            reasons=a_reasons,
        )
        plans.append(plan_a)

        # --- Plan B: 深层溢价区 / 买方流动性猎杀做空 ---
        higher_zones = [z for z in all_bear_zones[1:] if z["bottom"] > plan_a["entry_high"]]
        if higher_zones:
            z2 = higher_zones[0]
            b_low, b_high = z2["bottom"], z2["top"]
            b_src = f"深层看跌 {z2['_kind']} #{z2['id']} 机构供给区"
            b_wr = (ifvg_wr_15 if z2["_kind"] == "iFVG" else fvg_wr_15) + 2.0
            b_reasons = [
                f"若短线轧空突破 Plan A 区域，上方 {b_src} (${b_low:.2f}-${b_high:.2f}) 为第二道核心供给带",
                "高溢价区 (Deep Premium) 放空具备更高盈亏比与安全边际"
            ]
        elif unbroken_highs:
            bsl_p = unbroken_highs[0]
            b_low, b_high = bsl_p - atr * 0.20, bsl_p + atr * 0.25
            b_src = f"买方流动性池 BSL (${bsl_p:.2f}) 假突破猎杀"
            b_wr = overall_wr_15
            b_reasons = [
                f"机构常先向上扫荡 ${bsl_p:.2f} 处空头止损盘 (BSL Sweep) 获取流动性后再下跌",
                "等待刺破前高后实体迅速跌回前高下方时右侧顺势做空"
            ]
        else:
            b_low, b_high = plan_a["stop_loss"] + atr * 0.15, plan_a["stop_loss"] + atr * 0.65
            b_src = "极端溢价区 (2x ATR 深度供给带)"
            b_wr = overall_wr_15 - 3.0
            b_reasons = ["极端逼空情况下的深溢价分批布局空单预案"]

        plan_b = _build_plan_card(
            plan_id="plan_b",
            tag="Plan B · 深层共振区",
            side="SHORT",
            title="流动性猎杀 / 深溢价做空 (Deep Sweep Short)",
            setup_source=b_src,
            entry_low=b_low,
            entry_high=b_high,
            est_wr=b_wr,
            prob_weight=max(15, range_prob),
            trigger_cond=f"若价格向上扫掉浅层空单止损，关注 ${min(b_low, b_high):.2f}-${max(b_low, b_high):.2f} 滞涨受阻信号。",
            reasons=b_reasons,
        )
        plans.append(plan_b)

        # --- Plan C: 阻力突破逆势转多剧本 ---
        c_low = plan_a["stop_loss"] - atr * 0.15
        c_high = plan_a["stop_loss"] + atr * 0.20
        plan_c = _build_plan_card(
            plan_id="plan_c",
            tag="Plan C · 破位反转剧本",
            side="LONG",
            title="阻力突破转多追击 (CHoCH Reclaim Long)",
            setup_source=f"站稳 ${plan_a['stop_loss']:.2f} 转化看涨 iFVG",
            entry_low=c_low,
            entry_high=c_high,
            est_wr=max(44.0, overall_wr_15 - 4.0),
            prob_weight=bull_prob,
            trigger_cond=f"当 K 线实体收盘强势站稳 ${plan_a['stop_loss']:.2f} 上方，空头结构被破坏，回踩该位置转多。",
            reasons=[
                f"实体突破关键防守位 ${plan_a['stop_loss']:.2f} 触发看涨结构转变 (CHoCH)",
                "原阻力带发生角色互换 (S/R Flip) 转化为看涨 iFVG 支撑"
            ],
        )
        plans.append(plan_c)

    return {
        "probabilities": {
            "bullish": bull_prob,
            "bearish": bear_prob,
            "range": range_prob,
        },
        "backtest": {
            "total_samples": total_samples,
            "fvg_samples": len(fvg_trades),
            "ifvg_samples": len(ifvg_trades),
            "overall_wr_15": overall_wr_15,
            "overall_wr_20": overall_wr_20,
            "fvg_wr_15": fvg_wr_15,
            "ifvg_wr_15": ifvg_wr_15,
            "expectancy_r": expectancy_r,
        },
        "primary_plan": plans[0],
        "plans": plans,
    }


def run_smc_payload(symbol: str, interval: str, swing_length: int, min_fvg_pct: float) -> dict:
    """拉取行情、执行 SMC 分析并序列化为前端 JSON 结构"""
    symbol = symbol.strip().upper() or "NVDA"
    interval = interval.strip().lower() if interval in TIMEFRAME_CONFIG else "4h"
    period, default_fvg = TIMEFRAME_CONFIG[interval]
    fvg_threshold = min_fvg_pct if min_fvg_pct >= 0 else default_fvg
    swing_len = max(2, min(15, int(swing_length)))

    is_mock = False
    error_msg = ""

    try:
        df_ohlc = fetch_us_stock_data(ticker=symbol, period=period, interval=interval)
        data_label = f"{symbol} ({interval})"
    except Exception as exc:
        is_mock = True
        error_msg = str(exc)
        df_ohlc = generate_mock_ohlc(periods=150, seed=108)
        data_label = f"{symbol} [模拟数据]"

    analyzer = SMCAnalyzer(df=df_ohlc, swing_length=swing_len, fvg_min_size_pct=fvg_threshold)
    analyzer.run_analysis()

    LAST_ANALYSIS_STATE["analyzer"] = analyzer
    LAST_ANALYSIS_STATE["symbol"] = symbol
    LAST_ANALYSIS_STATE["interval"] = interval
    LAST_ANALYSIS_STATE["data_label"] = data_label

    is_daily = interval in ("1d", "1wk")
    candles = []
    for idx, row in analyzer.df.iterrows():
        candles.append({
            "index": int(idx),
            "time": format_ts(analyzer.timestamps[idx], is_daily),
            "open": round(float(row["open"]), 4),
            "high": round(float(row["high"]), 4),
            "low": round(float(row["low"]), 4),
            "close": round(float(row["close"]), 4),
        })

    swings = [
        {
            "index": int(s.index),
            "time": format_ts(s.timestamp, is_daily),
            "price": round(float(s.price), 4),
            "type": s.type,
            "broken": bool(s.broken),
        }
        for s in analyzer.swings
    ]

    structures = [
        {
            "index": int(st.index),
            "swing_index": int(st.swing_index),
            "time": format_ts(st.timestamp, is_daily),
            "type": st.type,
            "direction": st.direction,
            "broken_price": round(float(st.broken_price), 4),
        }
        for st in analyzer.structures
    ]

    last_bar_idx = len(candles) - 1
    fvgs = []
    for f in analyzer.fvgs:
        fvg_end = (
            f.inverted_index
            if f.is_inverted
            else (f.mitigated_index if f.mitigated else last_bar_idx)
        )
        ifvg_end = (
            (f.ifvg_mitigated_index if f.ifvg_mitigated else last_bar_idx)
            if f.is_inverted
            else None
        )
        fvgs.append({
            "id": int(f.id),
            "created_index": int(f.created_index),
            "time": format_ts(f.timestamp, is_daily),
            "direction": f.direction,
            "top": round(float(f.top), 4),
            "bottom": round(float(f.bottom), 4),
            "mid": round(float((f.top + f.bottom) / 2.0), 4),
            "mitigated": bool(f.mitigated),
            "mitigated_index": int(f.mitigated_index) if f.mitigated_index is not None else None,
            "fvg_end_index": int(fvg_end) if fvg_end is not None else last_bar_idx,
            "is_inverted": bool(f.is_inverted),
            "inverted_index": int(f.inverted_index) if f.inverted_index is not None else None,
            "inverted_time": format_ts(f.inverted_timestamp, is_daily) if f.inverted_timestamp else None,
            "ifvg_direction": f.ifvg_direction,
            "ifvg_mitigated": bool(f.ifvg_mitigated),
            "ifvg_mitigated_index": int(f.ifvg_mitigated_index) if f.ifvg_mitigated_index is not None else None,
            "ifvg_end_index": int(ifvg_end) if ifvg_end is not None else None,
        })

    latest_close = candles[-1]["close"] if candles else 0.0
    prev_close = candles[-2]["close"] if len(candles) >= 2 else latest_close
    change_pct = ((latest_close - prev_close) / prev_close * 100.0) if prev_close else 0.0
    trading_plan = generate_trading_plan_and_stats(analyzer, candles, swings, structures, fvgs)

    return {
        "ok": True,
        "symbol": symbol,
        "interval": interval,
        "data_label": data_label,
        "is_mock": is_mock,
        "warning": error_msg,
        "current_trend": analyzer.current_trend,
        "latest_close": latest_close,
        "change_pct": round(change_pct, 2),
        "candles": candles,
        "swings": swings,
        "structures": structures,
        "fvgs": fvgs,
        "trading_plan": trading_plan,
    }


HTML_PAGE = r"""<!DOCTYPE html>
<html lang="zh-CN" class="dark">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>SMC / FVG / iFVG 量化结构分析工作台</title>
  <script src="https://cdn.tailwindcss.com"></script>
  <link rel="preconnect" href="https://fonts.googleapis.com">
  <link href="https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700&family=JetBrains+Mono:wght@400;500;600;700&display=swap" rel="stylesheet">
  <style>
    body {
      font-family: 'Inter', -apple-system, BlinkMacSystemFont, sans-serif;
      background-color: #090d16;
      color: #e2e8f0;
    }
    .font-mono-num {
      font-family: 'JetBrains Mono', monospace;
      font-variant-numeric: tabular-nums;
    }
    ::-webkit-scrollbar { width: 6px; height: 6px; }
    ::-webkit-scrollbar-track { background: #0f172a; }
    ::-webkit-scrollbar-thumb { background: #334155; border-radius: 9999px; }
    ::-webkit-scrollbar-thumb:hover { background: #475569; }
    canvas { touch-action: none; }
  </style>
</head>
<body class="min-h-screen flex flex-col selection:bg-sky-500/30">

  <!-- 顶部导航与参数控制台 -->
  <header class="border-b border-slate-800/90 bg-slate-900/90 backdrop-blur sticky top-0 z-30">
    <div class="max-w-[1600px] mx-auto px-4 py-3 flex flex-wrap items-center justify-between gap-3">
      <!-- 品牌标识 -->
      <div class="flex items-center gap-3">
        <div class="w-9 h-9 rounded-xl bg-gradient-to-br from-sky-500 to-indigo-600 flex items-center justify-center shadow-lg shadow-sky-500/20">
          <svg class="w-5 h-5 text-white" fill="none" stroke="currentColor" stroke-width="2.2" viewBox="0 0 24 24">
            <path stroke-linecap="round" stroke-linejoin="round" d="M3 17l6-6 4 4 8-8M14 7h7v7"/>
          </svg>
        </div>
        <div>
          <div class="flex items-center gap-2">
            <h1 class="text-base font-bold tracking-tight text-white">SMC & iFVG 结构分析工作台</h1>
            <span class="px-2 py-0.5 text-[11px] font-medium rounded-full bg-sky-500/15 text-sky-400 border border-sky-500/30">Pro Web</span>
          </div>
          <p class="text-xs text-slate-400">无未来函数 Swing · BOS / CHoCH · 公允价值缺口与反转状态追踪</p>
        </div>
      </div>

      <!-- 核心控制表单 -->
      <div class="flex flex-wrap items-center gap-2.5">
        <div class="flex items-center bg-slate-950 border border-slate-700/80 rounded-xl px-3 py-1.5 focus-within:border-sky-500 transition">
          <span class="text-xs text-slate-400 mr-2">标的</span>
          <input id="inputSymbol" type="text" value="NVDA" placeholder="如 NVDA"
                 class="w-20 bg-transparent text-sm font-bold text-white uppercase focus:outline-none font-mono-num" />
        </div>

        <div class="flex items-center bg-slate-950 border border-slate-700/80 rounded-xl p-1" id="tfGroup">
          <button data-tf="15m" class="tf-btn px-2.5 py-1 text-xs font-medium rounded-lg text-slate-400 hover:text-white transition">15M</button>
          <button data-tf="1h"  class="tf-btn px-2.5 py-1 text-xs font-medium rounded-lg text-slate-400 hover:text-white transition">1H</button>
          <button data-tf="4h"  class="tf-btn px-2.5 py-1 text-xs font-semibold rounded-lg bg-sky-600 text-white shadow">4H</button>
          <button data-tf="1d"  class="tf-btn px-2.5 py-1 text-xs font-medium rounded-lg text-slate-400 hover:text-white transition">1D</button>
          <button data-tf="1wk" class="tf-btn px-2.5 py-1 text-xs font-medium rounded-lg text-slate-400 hover:text-white transition">1W</button>
        </div>

        <div class="flex items-center bg-slate-950 border border-slate-700/80 rounded-xl px-3 py-1.5" title="确认波段高低点所需的左右K线数">
          <span class="text-xs text-slate-400 mr-2">Swing</span>
          <input id="inputSwing" type="number" min="2" max="15" value="4"
                 class="w-11 bg-transparent text-sm font-semibold text-white text-center focus:outline-none font-mono-num" />
        </div>

        <div class="flex items-center bg-slate-950 border border-slate-700/80 rounded-xl px-3 py-1.5" title="过滤微小杂波缺口的最小百分比">
          <span class="text-xs text-slate-400 mr-1.5">FVG过滤%</span>
          <input id="inputMinFvg" type="number" step="0.02" min="0" max="5" value="0.10"
                 class="w-14 bg-transparent text-sm font-semibold text-white text-center focus:outline-none font-mono-num" />
        </div>

        <button id="btnAnalyze"
                class="px-4 py-2 rounded-xl bg-sky-600 hover:bg-sky-500 active:scale-[0.99] text-white text-xs font-semibold shadow-lg shadow-sky-600/20 flex items-center gap-1.5 transition cursor-pointer">
          <svg id="spinnerIcon" class="w-4 h-4 hidden animate-spin" fill="none" viewBox="0 0 24 24">
            <circle class="opacity-25" cx="12" cy="12" r="10" stroke="currentColor" stroke-width="4"></circle>
            <path class="opacity-75" fill="currentColor" d="M4 12a8 8 0 018-8v8H4z"></path>
          </svg>
          <span>刷新分析</span>
        </button>

        <button id="btnSavePng"
                class="px-3.5 py-2 rounded-xl bg-slate-800 hover:bg-slate-700 border border-slate-700 text-slate-200 text-xs font-medium flex items-center gap-1.5 transition cursor-pointer"
                title="保存高清静态图表到本地 smc_charts 目录">
          <svg class="w-4 h-4 text-emerald-400" fill="none" stroke="currentColor" stroke-width="2" viewBox="0 0 24 24">
            <path stroke-linecap="round" stroke-linejoin="round" d="M4 16v2a2 2 0 002 2h12a2 2 0 002-2v-2M7 10l5 5 5-5M12 15V3"/>
          </svg>
          <span>保存PNG</span>
        </button>
      </div>
    </div>

    <!-- 快捷自选股栏 -->
    <div class="max-w-[1600px] mx-auto px-4 pb-2.5 flex items-center gap-2 overflow-x-auto text-xs">
      <span class="text-slate-500 shrink-0">快捷自选:</span>
      <div class="flex items-center gap-1.5" id="watchlistBar">
        <button data-sym="NVDA" class="watch-pill px-2.5 py-0.5 rounded-lg bg-slate-800/90 hover:bg-slate-700 text-slate-200 border border-slate-700/70 font-mono-num transition">NVDA</button>
        <button data-sym="AAPL" class="watch-pill px-2.5 py-0.5 rounded-lg bg-slate-800/90 hover:bg-slate-700 text-slate-200 border border-slate-700/70 font-mono-num transition">AAPL</button>
        <button data-sym="TSLA" class="watch-pill px-2.5 py-0.5 rounded-lg bg-slate-800/90 hover:bg-slate-700 text-slate-200 border border-slate-700/70 font-mono-num transition">TSLA</button>
        <button data-sym="MSFT" class="watch-pill px-2.5 py-0.5 rounded-lg bg-slate-800/90 hover:bg-slate-700 text-slate-200 border border-slate-700/70 font-mono-num transition">MSFT</button>
        <button data-sym="META" class="watch-pill px-2.5 py-0.5 rounded-lg bg-slate-800/90 hover:bg-slate-700 text-slate-200 border border-slate-700/70 font-mono-num transition">META</button>
        <button data-sym="AMD"  class="watch-pill px-2.5 py-0.5 rounded-lg bg-slate-800/90 hover:bg-slate-700 text-slate-200 border border-slate-700/70 font-mono-num transition">AMD</button>
        <button data-sym="QQQ"  class="watch-pill px-2.5 py-0.5 rounded-lg bg-slate-800/90 hover:bg-slate-700 text-slate-200 border border-slate-700/70 font-mono-num transition">QQQ</button>
        <button data-sym="SPY"  class="watch-pill px-2.5 py-0.5 rounded-lg bg-slate-800/90 hover:bg-slate-700 text-slate-200 border border-slate-700/70 font-mono-num transition">SPY</button>
      </div>
    </div>
  </header>

  <!-- 消息提示浮层 -->
  <div id="toastBanner" class="fixed bottom-5 right-5 z-50 hidden max-w-md px-4 py-3 rounded-xl border shadow-2xl backdrop-blur text-xs font-medium transition-all"></div>

  <!-- 主体工作区 -->
  <main class="flex-1 max-w-[1600px] w-full mx-auto p-4 grid grid-cols-1 lg:grid-cols-12 gap-4">

    <!-- 左侧主图表区域 (占 8 列) -->
    <section class="lg:col-span-8 flex flex-col gap-3">
      <!-- 顶部指标概览条 -->
      <div class="grid grid-cols-2 sm:grid-cols-4 gap-3">
        <div class="bg-slate-900/90 border border-slate-800 rounded-2xl p-3.5">
          <div class="text-xs text-slate-400">当前报价 / 涨跌</div>
          <div class="mt-1 flex items-baseline gap-2">
            <span id="statPrice" class="text-lg font-bold text-white font-mono-num">--</span>
            <span id="statChange" class="text-xs font-semibold font-mono-num">--</span>
          </div>
        </div>

        <div class="bg-slate-900/90 border border-slate-800 rounded-2xl p-3.5">
          <div class="text-xs text-slate-400">SMC 市场结构趋势</div>
          <div class="mt-1 flex items-center gap-2">
            <span id="statTrend" class="px-2.5 py-0.5 rounded-lg text-xs font-bold tracking-wide bg-slate-800 text-slate-300">--</span>
          </div>
        </div>

        <div class="bg-slate-900/90 border border-slate-800 rounded-2xl p-3.5">
          <div class="text-xs text-slate-400">有效常规 FVG</div>
          <div class="mt-1 flex items-baseline gap-2">
            <span id="statActiveFvg" class="text-lg font-bold text-emerald-400 font-mono-num">0</span>
            <span class="text-xs text-slate-500">个未回补</span>
          </div>
        </div>

        <div class="bg-slate-900/90 border border-slate-800 rounded-2xl p-3.5">
          <div class="text-xs text-slate-400">有效反转 iFVG</div>
          <div class="mt-1 flex items-baseline gap-2">
            <span id="statActiveIfvg" class="text-lg font-bold text-amber-400 font-mono-num">0</span>
            <span class="text-xs text-slate-500">个未回测</span>
          </div>
        </div>
      </div>

      <!-- 交互式 K 线画布卡片 -->
      <div class="bg-slate-900/90 border border-slate-800 rounded-2xl p-3 flex flex-col flex-1 min-h-[520px]">
        <!-- 图层显隐开关与缩放工具栏 -->
        <div class="flex flex-wrap items-center justify-between gap-2 pb-2.5 mb-2 border-b border-slate-800/80 text-xs">
          <div class="flex flex-wrap items-center gap-3">
            <label class="inline-flex items-center gap-1.5 cursor-pointer select-none text-slate-300">
              <input id="chkStructure" type="checkbox" checked class="accent-sky-500 rounded" />
              <span>BOS / CHoCH</span>
            </label>
            <label class="inline-flex items-center gap-1.5 cursor-pointer select-none text-slate-300">
              <input id="chkActiveFvg" type="checkbox" checked class="accent-emerald-500 rounded" />
              <span>有效 FVG</span>
            </label>
            <label class="inline-flex items-center gap-1.5 cursor-pointer select-none text-slate-300">
              <input id="chkIfvg" type="checkbox" checked class="accent-amber-500 rounded" />
              <span>反转 iFVG</span>
            </label>
            <label class="inline-flex items-center gap-1.5 cursor-pointer select-none text-slate-400">
              <input id="chkMitigated" type="checkbox" class="accent-slate-500 rounded" />
              <span>已失效历史缺口</span>
            </label>
            <label class="inline-flex items-center gap-1.5 cursor-pointer select-none text-slate-400">
              <input id="chkSwings" type="checkbox" checked class="accent-indigo-500 rounded" />
              <span>波段高低点</span>
            </label>
            <label class="inline-flex items-center gap-1.5 cursor-pointer select-none text-cyan-300 font-medium">
              <input id="chkTradePlan" type="checkbox" checked class="accent-cyan-400 rounded" />
              <span>交易计划线</span>
            </label>
          </div>

          <div class="flex items-center gap-1.5">
            <button id="btnZoomIn" class="px-2 py-1 rounded-lg bg-slate-800 hover:bg-slate-700 text-slate-300 font-mono-num" title="放大 K 线">＋</button>
            <button id="btnZoomOut" class="px-2 py-1 rounded-lg bg-slate-800 hover:bg-slate-700 text-slate-300 font-mono-num" title="缩小 K 线">－</button>
            <button id="btnResetView" class="px-2.5 py-1 rounded-lg bg-slate-800 hover:bg-slate-700 text-slate-300" title="重置视图">重置</button>
          </div>
        </div>

        <!-- 十字光标悬浮 OHLC 读数条 -->
        <div class="flex flex-wrap items-center justify-between gap-2 text-xs font-mono-num text-slate-400 mb-2 px-1">
          <div id="hudTitle" class="font-semibold text-slate-200">加载中...</div>
          <div id="hudOhlc" class="flex items-center gap-3">
            <span>移动鼠标查看单根 K 线详情 · 滚轮缩放 · 拖拽平移</span>
          </div>
        </div>

        <!-- 主 Canvas 容器 -->
        <div id="canvasWrapper" class="relative flex-1 min-h-[420px] w-full rounded-xl overflow-hidden bg-[#0b1120] border border-slate-800/80">
          <canvas id="smcCanvas" class="w-full h-full block cursor-crosshair"></canvas>
        </div>
      </div>
    </section>

    <!-- 右侧交易计划与结构情报面板 (占 4 列) -->
    <aside class="lg:col-span-4 bg-slate-900/90 border border-slate-800 rounded-2xl p-4 flex flex-col max-h-[820px]">
      <!-- 标签页切换 -->
      <div class="grid grid-cols-4 gap-1 bg-slate-950 p-1 rounded-xl border border-slate-800 mb-3 text-xs font-medium">
        <button data-tab="plan" class="tab-btn py-1.5 rounded-lg bg-sky-600 text-white shadow transition">
          交易计划
        </button>
        <button data-tab="zones" class="tab-btn py-1.5 rounded-lg text-slate-400 hover:text-white transition">
          缺口 (<span id="tabCountZones">0</span>)
        </button>
        <button data-tab="structures" class="tab-btn py-1.5 rounded-lg text-slate-400 hover:text-white transition">
          结构 (<span id="tabCountStruct">0</span>)
        </button>
        <button data-tab="swings" class="tab-btn py-1.5 rounded-lg text-slate-400 hover:text-white transition">
          极值 (<span id="tabCountSwings">0</span>)
        </button>
      </div>

      <p id="panelHint" class="text-[11px] text-slate-500 mb-2.5">🎯 基于当前 SMC 结构共振与历史同类形态回测生成的量化交易计划。</p>

      <!-- 列表滚动容器 -->
      <div id="panelContent" class="flex-1 overflow-y-auto space-y-2.5 pr-1">
        <div class="text-center py-12 text-xs text-slate-500">正在加载分析数据...</div>
      </div>
    </aside>
  </main>

  <script>
    // ================= 全局交互状态 =================
    const state = {
      data: null,
      interval: '4h',
      viewStart: 0,
      viewCount: 95,
      isDragging: false,
      dragStartX: 0,
      dragStartViewStart: 0,
      mouseX: null,
      mouseY: null,
      highlightZoneId: null,
      highlightStructIdx: null,
      activeTab: 'plan',
      selectedPlanId: 'plan_a'
    };

    const TIMEFRAME_DEFAULT_FVG = {
      '15m': 0.05,
      '1h':  0.08,
      '4h':  0.10,
      '1d':  0.20,
      '1wk': 0.30
    };

    // ================= 工具与提示消息 =================
    function showToast(msg, type = 'info') {
      const el = document.getElementById('toastBanner');
      const styles = {
        info: 'bg-slate-900/95 border-sky-500/40 text-sky-200',
        success: 'bg-emerald-950/95 border-emerald-500/40 text-emerald-200',
        warning: 'bg-amber-950/95 border-amber-500/40 text-amber-200',
        error: 'bg-rose-950/95 border-rose-500/40 text-rose-200'
      };
      el.className = `fixed bottom-5 right-5 z-50 max-w-md px-4 py-3 rounded-xl border shadow-2xl backdrop-blur text-xs font-medium transition-all ${styles[type] || styles.info}`;
      el.textContent = msg;
      el.classList.remove('hidden');
      clearTimeout(el._timer);
      el._timer = setTimeout(() => el.classList.add('hidden'), 4200);
    }

    // ================= 数据请求 =================
    async function fetchAnalysis() {
      const symbol = document.getElementById('inputSymbol').value.trim().toUpperCase() || 'NVDA';
      const swingLen = parseInt(document.getElementById('inputSwing').value, 10) || 4;
      const minFvgPct = (parseFloat(document.getElementById('inputMinFvg').value) || 0) / 100.0;

      const btn = document.getElementById('btnAnalyze');
      const spinner = document.getElementById('spinnerIcon');
      btn.disabled = true;
      spinner.classList.remove('hidden');

      try {
        const params = new URLSearchParams({
          symbol,
          interval: state.interval,
          swing_length: swingLen,
          min_fvg: minFvgPct
        });
        const resp = await fetch(`/api/analyze?${params.toString()}`);
        const json = await resp.json();

        if (!json.ok) {
          throw new Error(json.error || '分析失败');
        }

        state.data = json;
        state.highlightZoneId = null;
        state.highlightStructIdx = null;
        state.selectedPlanId = 'plan_a';

        const total = json.candles.length;
        state.viewCount = Math.min(total, 95);
        state.viewStart = Math.max(0, total - state.viewCount);

        updateSummaryCards();
        renderSidePanel();
        drawChart();

        if (json.is_mock) {
          showToast(`网络拉取受限，已自动切换为模拟数据 (${json.warning})`, 'warning');
        }
      } catch (err) {
        showToast(`请求出错: ${err.message}`, 'error');
      } finally {
        btn.disabled = false;
        spinner.classList.add('hidden');
      }
    }

    async function saveHighResPng() {
      try {
        const resp = await fetch('/api/save_png');
        const json = await resp.json();
        if (json.ok) {
          showToast(`高清图表已保存至: ${json.path}`, 'success');
        } else {
          showToast(`保存失败: ${json.error}`, 'error');
        }
      } catch (err) {
        showToast(`保存失败: ${err.message}`, 'error');
      }
    }

    // ================= 更新顶部卡片与右侧面板 =================
    function updateSummaryCards() {
      const d = state.data;
      if (!d) return;

      document.getElementById('hudTitle').textContent = d.data_label;
      document.getElementById('statPrice').textContent = `$${d.latest_close.toFixed(2)}`;

      const chgEl = document.getElementById('statChange');
      const sign = d.change_pct >= 0 ? '+' : '';
      chgEl.textContent = `${sign}${d.change_pct.toFixed(2)}%`;
      chgEl.className = `text-xs font-semibold font-mono-num ${d.change_pct >= 0 ? 'text-emerald-400' : 'text-rose-400'}`;

      const trendEl = document.getElementById('statTrend');
      if (d.current_trend === 'BULLISH') {
        trendEl.textContent = 'BULLISH 多头结构';
        trendEl.className = 'px-2.5 py-1 rounded-lg text-xs font-bold bg-emerald-500/15 text-emerald-400 border border-emerald-500/30';
      } else if (d.current_trend === 'BEARISH') {
        trendEl.textContent = 'BEARISH 空头结构';
        trendEl.className = 'px-2.5 py-1 rounded-lg text-xs font-bold bg-rose-500/15 text-rose-400 border border-rose-500/30';
      } else {
        trendEl.textContent = 'NEUTRAL 震荡中性';
        trendEl.className = 'px-2.5 py-1 rounded-lg text-xs font-bold bg-slate-800 text-slate-300';
      }

      const activeFvgs = d.fvgs.filter(f => !f.is_inverted && !f.mitigated);
      const activeIfvgs = d.fvgs.filter(f => f.is_inverted && !f.ifvg_mitigated);

      document.getElementById('statActiveFvg').textContent = activeFvgs.length;
      document.getElementById('statActiveIfvg').textContent = activeIfvgs.length;
      document.getElementById('tabCountZones').textContent = activeFvgs.length + activeIfvgs.length;
      document.getElementById('tabCountStruct').textContent = d.structures.length;
      document.getElementById('tabCountSwings').textContent = d.swings.length;
    }

    function focusChartOnIndex(targetIdx) {
      if (!state.data) return;
      const total = state.data.candles.length;
      const half = Math.floor(state.viewCount / 2);
      state.viewStart = Math.max(0, Math.min(total - state.viewCount, targetIdx - half));
      drawChart();
    }

    function renderSidePanel() {
      const container = document.getElementById('panelContent');
      const hintEl = document.getElementById('panelHint');
      const d = state.data;
      if (!d) return;

      container.innerHTML = '';

      if (state.activeTab === 'plan') {
        hintEl.textContent = '🎯 点击任意交易计划卡片，即可在左侧 K 线图中实时预览该计划的入场/止损/止盈点位。';
        const tp = d.trading_plan;
        if (!tp) return;

        const probs = tp.probabilities;
        const bt = tp.backtest;
        const plans = tp.plans || (tp.primary_plan ? [tp.primary_plan] : []);

        const sampleNote = bt.total_samples > 0
          ? `基于近 ${d.candles.length} 根K线中 ${bt.total_samples} 次历史同类形态实测`
          : '历史已完结样本较少，采用 SMC 基准先验概率模型';

        const planCardsHtml = plans.map(plan => {
          const isLong = plan.side === 'LONG';
          const isSelected = state.selectedPlanId === plan.id;

          const sideBadge = isLong
            ? 'bg-emerald-500/20 text-emerald-300 border-emerald-500/40'
            : 'bg-rose-500/20 text-rose-300 border-rose-500/40';

          const cardBorder = isSelected
            ? 'border-cyan-400 ring-1 ring-cyan-400/40 bg-gradient-to-b from-slate-900 to-slate-950 shadow-lg shadow-cyan-500/10'
            : 'border-slate-800 hover:border-slate-700 bg-slate-950/85 opacity-90 hover:opacity-100';

          const chartBadge = isSelected
            ? `<span class="px-2 py-0.5 rounded-full text-[10px] font-semibold bg-cyan-500/20 text-cyan-300 border border-cyan-500/40">📍 图表显示中</span>`
            : `<span class="px-2 py-0.5 rounded-full text-[10px] font-medium bg-slate-800 text-slate-400 hover:text-white">点击同步图表</span>`;

          const reasonsHtml = (plan.reasons || [])
            .map(r => `<li class="flex items-start gap-1.5"><span class="text-sky-400 mt-0.5">•</span><span>${r}</span></li>`)
            .join('');

          return `
            <div data-plan-id="${plan.id}" class="plan-card p-3.5 rounded-xl border transition cursor-pointer space-y-2.5 ${cardBorder}">
              <div class="flex items-center justify-between gap-2">
                <div class="flex items-center gap-1.5 flex-wrap">
                  <span class="px-2 py-0.5 rounded text-[11px] font-bold bg-slate-800 text-slate-200 border border-slate-700">${plan.tag}</span>
                  <span class="px-2 py-0.5 rounded text-[11px] font-bold border ${sideBadge}">
                    ${isLong ? '做多 LONG' : '做空 SHORT'}
                  </span>
                </div>
                ${chartBadge}
              </div>

              <div class="flex items-center justify-between text-xs">
                <span class="font-bold text-white">${plan.title}</span>
                <div class="font-mono-num text-right shrink-0">
                  <span class="text-[11px] text-slate-400">预估胜率 </span>
                  <span class="text-sm font-bold text-cyan-300">${plan.estimated_win_rate}%</span>
                </div>
              </div>

              <div class="text-[11px] text-slate-300 bg-slate-900/90 px-2.5 py-1.5 rounded-lg border border-slate-800 flex items-center justify-between">
                <span>依托：<strong class="text-white">${plan.setup_source}</strong></span>
                <span class="font-mono-num text-sky-400">盈亏比 1 : ${plan.rr_ratio}</span>
              </div>

              <!-- 精确点位矩阵 -->
              <div class="grid grid-cols-2 gap-2 text-xs font-mono-num">
                <div class="p-2 rounded-lg bg-cyan-950/30 border border-cyan-500/30">
                  <div class="text-[10px] text-cyan-300">建议入场区间 (Entry)</div>
                  <div class="font-bold text-white mt-0.5">$${plan.entry_low.toFixed(2)} - $${plan.entry_high.toFixed(2)}</div>
                  <div class="text-[10px] text-slate-400 mt-0.5">最佳挂单(50%): $${plan.entry_optimal.toFixed(2)}</div>
                </div>

                <div class="p-2 rounded-lg bg-rose-950/30 border border-rose-500/30">
                  <div class="text-[10px] text-rose-300">止损防守位 (Stop Loss)</div>
                  <div class="font-bold text-rose-400 mt-0.5">$${plan.stop_loss.toFixed(2)}</div>
                  <div class="text-[10px] text-slate-400 mt-0.5">单笔风险幅度: -${plan.risk_pct}%</div>
                </div>

                <div class="p-2 rounded-lg bg-emerald-950/25 border border-emerald-500/25">
                  <div class="text-[10px] text-emerald-300">第一止盈 TP1 (1:1.5R)</div>
                  <div class="font-bold text-emerald-400 mt-0.5">$${plan.tp1.toFixed(2)}</div>
                  <div class="text-[10px] text-slate-400 mt-0.5">建议减仓 50% 推保本</div>
                </div>

                <div class="p-2 rounded-lg bg-emerald-950/35 border border-emerald-500/35">
                  <div class="text-[10px] text-emerald-300">核心目标 TP2 (流动性池)</div>
                  <div class="font-bold text-emerald-300 mt-0.5">$${plan.tp2.toFixed(2)}</div>
                  <div class="text-[10px] text-slate-400 mt-0.5">延伸目标 TP3: $${plan.tp3.toFixed(2)}</div>
                </div>
              </div>

              <div class="flex items-center justify-between text-[11px] px-2 py-1 rounded bg-slate-900 text-slate-300 font-mono-num">
                <span>风控仓位 (按1.5%净值止损): <strong class="text-amber-300">≤ ${plan.suggested_pos_pct}%</strong></span>
                <span>情景概率权重: <strong class="text-slate-200">${plan.probability_weight}%</strong></span>
              </div>

              <div class="text-[11px] text-amber-200/90 bg-amber-950/20 border border-amber-500/20 rounded-lg px-2.5 py-1.5 leading-relaxed">
                <strong>触发条件：</strong>${plan.trigger_condition}
              </div>

              ${isSelected ? `
                <div class="pt-1 border-t border-slate-800/80">
                  <div class="text-[11px] font-semibold text-slate-300 mb-1">核心共振依据：</div>
                  <ul class="space-y-1 text-[11px] text-slate-400 leading-relaxed">
                    ${reasonsHtml}
                  </ul>
                </div>
              ` : ''}
            </div>
          `;
        }).join('');

        container.innerHTML = `
          <!-- 1. 多空情景概率分布条 -->
          <div class="p-3 rounded-xl bg-slate-950/90 border border-slate-800 space-y-2">
            <div class="flex items-center justify-between text-xs">
              <span class="font-semibold text-slate-200">多空演变概率评估</span>
              <span class="text-[11px] text-slate-400 font-mono-num">多 ${probs.bullish}% · 震荡 ${probs.range}% · 空 ${probs.bearish}%</span>
            </div>
            <div class="w-full h-2.5 rounded-full overflow-hidden flex bg-slate-800">
              <div style="width: ${probs.bullish}%" class="bg-emerald-500 transition-all" title="多头概率 ${probs.bullish}%"></div>
              <div style="width: ${probs.range}%" class="bg-slate-500 transition-all" title="震荡洗盘 ${probs.range}%"></div>
              <div style="width: ${probs.bearish}%" class="bg-rose-500 transition-all" title="空头概率 ${probs.bearish}%"></div>
            </div>
            <div class="grid grid-cols-3 gap-1.5 pt-1 text-center font-mono-num text-[11px]">
              <div class="rounded-lg bg-emerald-950/40 border border-emerald-500/20 py-1 text-emerald-300">看涨 ${probs.bullish}%</div>
              <div class="rounded-lg bg-slate-900 border border-slate-700/60 py-1 text-slate-300">震荡 ${probs.range}%</div>
              <div class="rounded-lg bg-rose-950/40 border border-rose-500/20 py-1 text-rose-300">看跌 ${probs.bearish}%</div>
            </div>
          </div>

          <!-- 2. 历史策略回测胜率面板 -->
          <div class="p-3 rounded-xl bg-slate-950/90 border border-slate-800 space-y-2">
            <div class="flex items-center justify-between">
              <span class="text-xs font-semibold text-slate-200">同周期历史回测胜率统计</span>
              <span class="text-[11px] font-mono-num px-2 py-0.5 rounded bg-sky-500/15 text-sky-300 border border-sky-500/30">
                期望值 ${bt.expectancy_r >= 0 ? '+' : ''}${bt.expectancy_r}R
              </span>
            </div>
            <div class="grid grid-cols-3 gap-2 text-center font-mono-num">
              <div class="p-2 rounded-lg bg-slate-900 border border-slate-800">
                <div class="text-[10px] text-slate-400">1:1.5R 综合胜率</div>
                <div class="text-sm font-bold text-white mt-0.5">${bt.overall_wr_15}%</div>
              </div>
              <div class="p-2 rounded-lg bg-slate-900 border border-slate-800">
                <div class="text-[10px] text-slate-400">iFVG 反转胜率</div>
                <div class="text-sm font-bold text-amber-400 mt-0.5">${bt.ifvg_wr_15}%</div>
              </div>
              <div class="p-2 rounded-lg bg-slate-900 border border-slate-800">
                <div class="text-[10px] text-slate-400">顺势 FVG 胜率</div>
                <div class="text-sm font-bold text-emerald-400 mt-0.5">${bt.fvg_wr_15}%</div>
              </div>
            </div>
            <div class="flex items-center justify-between text-[11px] text-slate-500">
              <span>${sampleNote}</span>
              <span class="font-mono-num">1:2R 胜率: ${bt.overall_wr_20}%</span>
            </div>
          </div>

          <!-- 3. 三套可执行交易计划列表 (Plan A / Plan B / Plan C) -->
          ${planCardsHtml}

          <div class="text-[10px] text-slate-500 text-center pb-1">
            * 以上模型基于 SMC 结构与历史样本量化测算，不构成投资建议，请严格执行止损。
          </div>
        `;

        // 绑定点击计划卡片切换左侧图表辅助线事件
        container.querySelectorAll('.plan-card').forEach(cardEl => {
          cardEl.addEventListener('click', () => {
            state.selectedPlanId = cardEl.dataset.planId;
            renderSidePanel();
            drawChart();
          });
        });
        return;
      }

      hintEl.textContent = '💡 点击下方任意卡片，左侧图表将自动定位并高亮该区域。';

      if (state.activeTab === 'zones') {
        const activeIfvgs = d.fvgs.filter(f => f.is_inverted && !f.ifvg_mitigated).reverse();
        const activeFvgs = d.fvgs.filter(f => !f.is_inverted && !f.mitigated).reverse();
        const combined = [
          ...activeIfvgs.map(z => ({ ...z, kind: 'iFVG' })),
          ...activeFvgs.map(z => ({ ...z, kind: 'FVG' }))
        ];

        if (combined.length === 0) {
          container.innerHTML = `<div class="text-center py-10 text-xs text-slate-500">当前周期下暂无未回补的有效 FVG 或 iFVG</div>`;
          return;
        }

        combined.forEach(z => {
          const isIfvg = z.kind === 'iFVG';
          const dir = isIfvg ? z.ifvg_direction : z.direction;
          const isBull = dir === 'BULLISH';
          const distPct = ((z.mid - d.latest_close) / d.latest_close * 100).toFixed(2);
          const distSign = distPct >= 0 ? '+' : '';

          const badgeClass = isIfvg
            ? (isBull ? 'bg-sky-500/15 text-sky-400 border-sky-500/30' : 'bg-amber-500/15 text-amber-400 border-amber-500/30')
            : (isBull ? 'bg-emerald-500/15 text-emerald-400 border-emerald-500/30' : 'bg-rose-500/15 text-rose-400 border-rose-500/30');

          const card = document.createElement('div');
          card.className = `p-3 rounded-xl border transition cursor-pointer ${
            state.highlightZoneId === z.id
              ? 'bg-slate-800 border-sky-500'
              : 'bg-slate-950/80 border-slate-800/90 hover:border-slate-700'
          }`;
          card.innerHTML = `
            <div class="flex items-center justify-between mb-1.5">
              <div class="flex items-center gap-1.5">
                <span class="px-2 py-0.5 rounded text-[11px] font-bold border ${badgeClass}">
                  ${z.kind} #${z.id} · ${isBull ? '看涨支撑' : '看跌阻力'}
                </span>
              </div>
              <span class="text-[11px] font-mono-num text-slate-400">距现价 ${distSign}${distPct}%</span>
            </div>
            <div class="flex items-center justify-between text-xs font-mono-num text-slate-200">
              <span>区间: $${z.bottom.toFixed(2)} - $${z.top.toFixed(2)}</span>
              <span class="text-slate-400">50%中轴: $${z.mid.toFixed(2)}</span>
            </div>
            <div class="mt-1 text-[11px] text-slate-500">
              ${isIfvg ? `反转时间: ${z.inverted_time}` : `形成时间: ${z.time}`}
            </div>
          `;
          card.addEventListener('click', () => {
            state.highlightZoneId = z.id;
            focusChartOnIndex(isIfvg ? z.inverted_index : z.created_index);
            renderSidePanel();
          });
          container.appendChild(card);
        });
      } else if (state.activeTab === 'structures') {
        const list = [...d.structures].reverse();
        if (list.length === 0) {
          container.innerHTML = `<div class="text-center py-10 text-xs text-slate-500">暂无结构突破信号</div>`;
          return;
        }
        list.forEach(st => {
          const isBull = st.direction === 'BULLISH';
          const isChoch = st.type === 'CHoCH';
          const card = document.createElement('div');
          card.className = `p-3 rounded-xl border transition cursor-pointer ${
            state.highlightStructIdx === st.index
              ? 'bg-slate-800 border-sky-500'
              : 'bg-slate-950/80 border-slate-800/90 hover:border-slate-700'
          }`;
          card.innerHTML = `
            <div class="flex items-center justify-between">
              <div class="flex items-center gap-2">
                <span class="px-2 py-0.5 rounded text-[11px] font-bold ${
                  isChoch
                    ? 'bg-purple-500/20 text-purple-300 border border-purple-500/40'
                    : 'bg-slate-800 text-slate-200 border border-slate-700'
                }">${st.type}</span>
                <span class="text-xs font-semibold ${isBull ? 'text-emerald-400' : 'text-rose-400'}">
                  ${isBull ? '多头突破' : '空头跌破'}
                </span>
              </div>
              <span class="text-xs font-bold font-mono-num text-white">$${st.broken_price.toFixed(2)}</span>
            </div>
            <div class="mt-1.5 text-[11px] text-slate-500 font-mono-num">${st.time}</div>
          `;
          card.addEventListener('click', () => {
            state.highlightStructIdx = st.index;
            focusChartOnIndex(st.index);
            renderSidePanel();
          });
          container.appendChild(card);
        });
      } else {
        const list = [...d.swings].reverse();
        list.forEach(sw => {
          const isHigh = sw.type === 'HIGH';
          const card = document.createElement('div');
          card.className = 'p-2.5 rounded-xl bg-slate-950/80 border border-slate-800/90 hover:border-slate-700 transition cursor-pointer flex items-center justify-between';
          card.innerHTML = `
            <div>
              <span class="text-xs font-bold ${isHigh ? 'text-rose-400' : 'text-emerald-400'}">
                ${isHigh ? 'Swing High 波段高点' : 'Swing Low 波段低点'}
              </span>
              <div class="text-[11px] text-slate-500 font-mono-num mt-0.5">${sw.time}</div>
            </div>
            <div class="text-right font-mono-num">
              <div class="text-xs font-bold text-white">$${sw.price.toFixed(2)}</div>
              <div class="text-[10px] ${sw.broken ? 'text-slate-500' : 'text-sky-400'}">${sw.broken ? '已被突破' : '未突破'}</div>
            </div>
          `;
          card.addEventListener('click', () => focusChartOnIndex(sw.index));
          container.appendChild(card);
        });
      }
    }

    // ================= 高清交互式 Canvas 渲染引擎 =================
    function drawChart() {
      const canvas = document.getElementById('smcCanvas');
      const wrapper = document.getElementById('canvasWrapper');
      if (!canvas || !wrapper || !state.data) return;

      const dpr = window.devicePixelRatio || 1;
      const rect = wrapper.getBoundingClientRect();
      canvas.width = Math.floor(rect.width * dpr);
      canvas.height = Math.floor(rect.height * dpr);

      const ctx = canvas.getContext('2d');
      ctx.scale(dpr, dpr);

      const W = rect.width;
      const H = rect.height;
      const padLeft = 14;
      const padRight = 68;
      const padTop = 18;
      const padBottom = 28;
      const plotW = W - padLeft - padRight;
      const plotH = H - padTop - padBottom;

      ctx.fillStyle = '#0b1120';
      ctx.fillRect(0, 0, W, H);

      const candles = state.data.candles;
      if (!candles.length) return;

      const startIdx = Math.max(0, Math.min(candles.length - 1, Math.floor(state.viewStart)));
      const endIdx = Math.min(candles.length - 1, startIdx + Math.floor(state.viewCount) - 1);
      const visibleCount = Math.max(1, endIdx - startIdx + 1);

      let minP = Infinity;
      let maxP = -Infinity;
      for (let i = startIdx; i <= endIdx; i++) {
        if (candles[i].low < minP) minP = candles[i].low;
        if (candles[i].high > maxP) maxP = candles[i].high;
      }
      const priceSpan = Math.max(maxP - minP, 1e-4);
      minP -= priceSpan * 0.08;
      maxP += priceSpan * 0.08;

      const idxToX = (idx) => padLeft + ((idx - startIdx + 0.5) / visibleCount) * plotW;
      const priceToY = (p) => padTop + ((maxP - p) / (maxP - minP)) * plotH;
      const yToPrice = (y) => maxP - ((y - padTop) / plotH) * (maxP - minP);

      // 1. 绘制网格线与右侧价格刻度
      ctx.strokeStyle = '#1e293b';
      ctx.lineWidth = 1;
      ctx.font = '11px "JetBrains Mono", monospace';
      ctx.fillStyle = '#64748b';
      ctx.textAlign = 'left';

      const gridRows = 6;
      for (let r = 0; r <= gridRows; r++) {
        const y = padTop + (r / gridRows) * plotH;
        const pVal = yToPrice(y);
        ctx.beginPath();
        ctx.moveTo(padLeft, y);
        ctx.lineTo(W - padRight, y);
        ctx.stroke();
        ctx.fillText(pVal.toFixed(2), W - padRight + 6, y + 4);
      }

      // 2. 绘制 FVG 与 iFVG 区域
      const showActiveFvg = document.getElementById('chkActiveFvg').checked;
      const showIfvg = document.getElementById('chkIfvg').checked;
      const showMitigated = document.getElementById('chkMitigated').checked;

      state.data.fvgs.forEach(f => {
        const isHighlighted = state.highlightZoneId === f.id;

        const isFvgAlive = !f.is_inverted && !f.mitigated;
        if ((isFvgAlive && showActiveFvg) || (!isFvgAlive && showMitigated)) {
          const zStart = Math.max(startIdx, f.created_index);
          const zEnd = Math.min(endIdx, f.fvg_end_index);
          if (zEnd >= zStart) {
            const x1 = idxToX(zStart) - (plotW / visibleCount) * 0.35;
            const x2 = idxToX(zEnd) + (plotW / visibleCount) * 0.35;
            const yTop = priceToY(f.top);
            const yBot = priceToY(f.bottom);
            const isBull = f.direction === 'BULLISH';

            ctx.fillStyle = isBull
              ? (isFvgAlive ? 'rgba(16, 185, 129, 0.20)' : 'rgba(16, 185, 129, 0.06)')
              : (isFvgAlive ? 'rgba(244, 63, 94, 0.20)' : 'rgba(244, 63, 94, 0.06)');
            ctx.fillRect(x1, yTop, Math.max(2, x2 - x1), Math.max(1, yBot - yTop));

            if (isFvgAlive || isHighlighted) {
              ctx.strokeStyle = isHighlighted ? '#38bdf8' : (isBull ? 'rgba(16, 185, 129, 0.65)' : 'rgba(244, 63, 94, 0.65)');
              ctx.lineWidth = isHighlighted ? 1.8 : 0.9;
              ctx.strokeRect(x1, yTop, Math.max(2, x2 - x1), Math.max(1, yBot - yTop));

              ctx.fillStyle = isBull ? '#34d399' : '#fb7185';
              ctx.font = '10px "JetBrains Mono", monospace';
              ctx.fillText(`FVG #${f.id}`, x1 + 4, (yTop + yBot) / 2 + 3);
            }
          }
        }

        if (f.is_inverted && f.inverted_index !== null) {
          const isIfvgAlive = !f.ifvg_mitigated;
          if ((isIfvgAlive && showIfvg) || (!isIfvgAlive && showMitigated)) {
            const zStart = Math.max(startIdx, f.inverted_index);
            const zEnd = Math.min(endIdx, f.ifvg_end_index);
            if (zEnd >= zStart) {
              const x1 = idxToX(zStart) - (plotW / visibleCount) * 0.35;
              const x2 = idxToX(zEnd) + (plotW / visibleCount) * 0.35;
              const yTop = priceToY(f.top);
              const yBot = priceToY(f.bottom);
              const isBull = f.ifvg_direction === 'BULLISH';

              ctx.fillStyle = isBull
                ? (isIfvgAlive ? 'rgba(56, 189, 248, 0.22)' : 'rgba(56, 189, 248, 0.07)')
                : (isIfvgAlive ? 'rgba(245, 158, 11, 0.22)' : 'rgba(245, 158, 11, 0.07)');
              ctx.fillRect(x1, yTop, Math.max(2, x2 - x1), Math.max(1, yBot - yTop));

              if (isIfvgAlive || isHighlighted) {
                ctx.save();
                ctx.setLineDash([4, 3]);
                ctx.strokeStyle = isHighlighted ? '#ffffff' : (isBull ? '#38bdf8' : '#fbbf24');
                ctx.lineWidth = isHighlighted ? 2.0 : 1.1;
                ctx.strokeRect(x1, yTop, Math.max(2, x2 - x1), Math.max(1, yBot - yTop));
                ctx.restore();

                ctx.fillStyle = isBull ? '#7dd3fc' : '#fcd34d';
                ctx.font = 'bold 10px "JetBrains Mono", monospace';
                ctx.fillText(`iFVG #${f.id}`, x1 + 4, (yTop + yBot) / 2 + 3);
              }
            }
          }
        }
      });

      // 3. 绘制 BOS / CHoCH 结构突破线
      if (document.getElementById('chkStructure').checked) {
        state.data.structures.forEach(st => {
          if (st.index >= startIdx && st.swing_index <= endIdx) {
            const x1 = idxToX(Math.max(startIdx, st.swing_index));
            const x2 = idxToX(Math.min(endIdx, st.index));
            const y = priceToY(st.broken_price);
            const isBull = st.direction === 'BULLISH';
            const isHi = state.highlightStructIdx === st.index;

            ctx.save();
            if (st.type === 'BOS') ctx.setLineDash([5, 4]);
            ctx.strokeStyle = isHi ? '#ffffff' : (isBull ? '#38bdf8' : '#fb7185');
            ctx.lineWidth = isHi ? 2.2 : 1.3;
            ctx.beginPath();
            ctx.moveTo(x1, y);
            ctx.lineTo(x2, y);
            ctx.stroke();
            ctx.restore();

            ctx.fillStyle = isBull ? '#38bdf8' : '#fb7185';
            ctx.font = 'bold 10px "JetBrains Mono", monospace';
            ctx.textAlign = 'center';
            ctx.fillText(st.type, (x1 + x2) / 2, isBull ? y - 4 : y + 11);
            ctx.textAlign = 'left';
          }
        });
      }

      // 4. 绘制 K 线蜡烛图
      const barWidth = Math.max(2, (plotW / visibleCount) * 0.66);
      for (let i = startIdx; i <= endIdx; i++) {
        const c = candles[i];
        const x = idxToX(i);
        const yHigh = priceToY(c.high);
        const yLow = priceToY(c.low);
        const yOpen = priceToY(c.open);
        const yClose = priceToY(c.close);
        const isUp = c.close >= c.open;
        const color = isUp ? '#10b981' : '#ef4444';

        ctx.strokeStyle = color;
        ctx.lineWidth = 1.1;
        ctx.beginPath();
        ctx.moveTo(x, yHigh);
        ctx.lineTo(x, yLow);
        ctx.stroke();

        const bodyTop = Math.min(yOpen, yClose);
        const bodyH = Math.max(1.5, Math.abs(yClose - yOpen));
        ctx.fillStyle = color;
        ctx.fillRect(x - barWidth / 2, bodyTop, barWidth, bodyH);
      }

      // 5. 绘制 Swing High / Low 圆点标记
      if (document.getElementById('chkSwings').checked) {
        state.data.swings.forEach(sw => {
          if (sw.index >= startIdx && sw.index <= endIdx) {
            const x = idxToX(sw.index);
            const isHigh = sw.type === 'HIGH';
            const y = priceToY(sw.price) + (isHigh ? -6 : 6);
            ctx.fillStyle = isHigh ? '#f43f5e' : '#10b981';
            ctx.beginPath();
            ctx.arc(x, y, 2.6, 0, Math.PI * 2);
            ctx.fill();
          }
        });
      }

      // 6. 绘制底部时间轴刻度
      ctx.fillStyle = '#64748b';
      ctx.font = '10px "JetBrains Mono", monospace';
      ctx.textAlign = 'center';
      const timeStep = Math.max(1, Math.floor(visibleCount / 7));
      for (let i = startIdx; i <= endIdx; i += timeStep) {
        const x = idxToX(i);
        ctx.fillText(candles[i].time, x, H - 9);
      }

      // 7. 绘制最新收盘价虚线标签
      const lastC = candles[candles.length - 1];
      if (lastC.close >= minP && lastC.close <= maxP) {
        const yLast = priceToY(lastC.close);
        ctx.save();
        ctx.setLineDash([2, 2]);
        ctx.strokeStyle = '#94a3b8';
        ctx.beginPath();
        ctx.moveTo(padLeft, yLast);
        ctx.lineTo(W - padRight, yLast);
        ctx.stroke();
        ctx.restore();

        ctx.fillStyle = '#0284c7';
        ctx.fillRect(W - padRight + 2, yLast - 9, padRight - 4, 18);
        ctx.fillStyle = '#ffffff';
        ctx.font = 'bold 10px "JetBrains Mono", monospace';
        ctx.textAlign = 'left';
        ctx.fillText(lastC.close.toFixed(2), W - padRight + 6, yLast + 3.5);
      }

      // 8. 绘制当前选中交易计划的辅助线 (Entry 区间 / Stop Loss / TP1 / TP2)
      const chkPlan = document.getElementById('chkTradePlan');
      if (chkPlan && chkPlan.checked && state.data.trading_plan) {
        const tp = state.data.trading_plan;
        const plan = (tp.plans || []).find(p => p.id === state.selectedPlanId) || tp.primary_plan;
        if (plan) {
          const planStartX = Math.max(padLeft, W - padRight - plotW * 0.45);
          const planEndX = W - padRight;
          const shortTag = plan.tag.split('·')[0].trim();

          const yEntryTop = priceToY(plan.entry_high);
          const yEntryBot = priceToY(plan.entry_low);
          if (yEntryBot >= padTop && yEntryTop <= H - padBottom) {
            ctx.fillStyle = plan.side === 'LONG'
              ? 'rgba(34, 211, 238, 0.14)'
              : 'rgba(251, 191, 36, 0.14)';
            ctx.fillRect(planStartX, yEntryTop, planEndX - planStartX, Math.max(2, yEntryBot - yEntryTop));
          }

          const drawPlanLine = (price, color, label) => {
            if (price < minP || price > maxP) return;
            const y = priceToY(price);
            ctx.save();
            ctx.setLineDash([4, 3]);
            ctx.strokeStyle = color;
            ctx.lineWidth = 1.2;
            ctx.beginPath();
            ctx.moveTo(planStartX, y);
            ctx.lineTo(planEndX, y);
            ctx.stroke();
            ctx.restore();

            ctx.fillStyle = color;
            ctx.font = 'bold 10px "JetBrains Mono", monospace';
            ctx.textAlign = 'right';
            ctx.fillText(`[${shortTag}] ${label} $${price.toFixed(2)}`, planEndX - 4, y - 3);
            ctx.textAlign = 'left';
          };

          drawPlanLine(plan.entry_optimal, '#22d3ee', 'ENTRY');
          drawPlanLine(plan.stop_loss, '#fb7185', 'SL');
          drawPlanLine(plan.tp1, '#34d399', 'TP1');
          drawPlanLine(plan.tp2, '#10b981', 'TP2');
        }
      }

      // 9. 绘制十字光标与悬浮读数
      if (state.mouseX !== null && state.mouseY !== null &&
          state.mouseX >= padLeft && state.mouseX <= W - padRight &&
          state.mouseY >= padTop && state.mouseY <= H - padBottom) {

        const relRatio = (state.mouseX - padLeft) / plotW;
        const hovered = Math.max(startIdx, Math.min(endIdx, startIdx + Math.floor(relRatio * visibleCount)));
        const snapX = idxToX(hovered);

        ctx.save();
        ctx.setLineDash([3, 3]);
        ctx.strokeStyle = 'rgba(148, 163, 184, 0.45)';
        ctx.lineWidth = 1;
        ctx.beginPath();
        ctx.moveTo(snapX, padTop);
        ctx.lineTo(snapX, H - padBottom);
        ctx.moveTo(padLeft, state.mouseY);
        ctx.lineTo(W - padRight, state.mouseY);
        ctx.stroke();
        ctx.restore();

        const cursorPrice = yToPrice(state.mouseY);
        ctx.fillStyle = '#334155';
        ctx.fillRect(W - padRight + 2, state.mouseY - 9, padRight - 4, 18);
        ctx.fillStyle = '#f8fafc';
        ctx.font = '10px "JetBrains Mono", monospace';
        ctx.textAlign = 'left';
        ctx.fillText(cursorPrice.toFixed(2), W - padRight + 6, state.mouseY + 3.5);

        const hc = candles[hovered];
        const hcColor = hc.close >= hc.open ? 'text-emerald-400' : 'text-rose-400';
        document.getElementById('hudOhlc').innerHTML =
          `<span>${hc.time}</span> · ` +
          `O:<span class="${hcColor}">${hc.open.toFixed(2)}</span> ` +
          `H:<span class="${hcColor}">${hc.high.toFixed(2)}</span> ` +
          `L:<span class="${hcColor}">${hc.low.toFixed(2)}</span> ` +
          `C:<span class="${hcColor}">${hc.close.toFixed(2)}</span>`;
      }
    }

    // ================= 事件绑定 =================
    document.addEventListener('DOMContentLoaded', () => {
      document.querySelectorAll('.tf-btn').forEach(btn => {
        btn.addEventListener('click', () => {
          document.querySelectorAll('.tf-btn').forEach(b => {
            b.className = 'tf-btn px-2.5 py-1 text-xs font-medium rounded-lg text-slate-400 hover:text-white transition';
          });
          btn.className = 'tf-btn px-2.5 py-1 text-xs font-semibold rounded-lg bg-sky-600 text-white shadow';
          state.interval = btn.dataset.tf;
          if (TIMEFRAME_DEFAULT_FVG[state.interval] !== undefined) {
            document.getElementById('inputMinFvg').value = TIMEFRAME_DEFAULT_FVG[state.interval].toFixed(2);
          }
          fetchAnalysis();
        });
      });

      document.querySelectorAll('.watch-pill').forEach(pill => {
        pill.addEventListener('click', () => {
          document.getElementById('inputSymbol').value = pill.dataset.sym;
          fetchAnalysis();
        });
      });

      document.getElementById('inputSymbol').addEventListener('keydown', (e) => {
        if (e.key === 'Enter') fetchAnalysis();
      });
      document.getElementById('btnAnalyze').addEventListener('click', fetchAnalysis);
      document.getElementById('btnSavePng').addEventListener('click', saveHighResPng);

      ['chkStructure', 'chkActiveFvg', 'chkIfvg', 'chkMitigated', 'chkSwings', 'chkTradePlan'].forEach(id => {
        const el = document.getElementById(id);
        if (el) el.addEventListener('change', drawChart);
      });

      document.querySelectorAll('.tab-btn').forEach(btn => {
        btn.addEventListener('click', () => {
          document.querySelectorAll('.tab-btn').forEach(b => {
            b.className = 'tab-btn py-1.5 rounded-lg text-slate-400 hover:text-white transition';
          });
          btn.className = 'tab-btn py-1.5 rounded-lg bg-sky-600 text-white shadow transition';
          state.activeTab = btn.dataset.tab;
          renderSidePanel();
        });
      });

      document.getElementById('btnZoomIn').addEventListener('click', () => {
        if (!state.data) return;
        const nextCount = Math.max(20, Math.floor(state.viewCount * 0.78));
        state.viewStart = Math.min(state.data.candles.length - nextCount, state.viewStart + (state.viewCount - nextCount));
        state.viewCount = nextCount;
        drawChart();
      });

      document.getElementById('btnZoomOut').addEventListener('click', () => {
        if (!state.data) return;
        const total = state.data.candles.length;
        const nextCount = Math.min(total, Math.ceil(state.viewCount * 1.28));
        state.viewStart = Math.max(0, state.viewStart - (nextCount - state.viewCount));
        state.viewCount = nextCount;
        drawChart();
      });

      document.getElementById('btnResetView').addEventListener('click', () => {
        if (!state.data) return;
        const total = state.data.candles.length;
        state.viewCount = Math.min(total, 95);
        state.viewStart = Math.max(0, total - state.viewCount);
        state.highlightZoneId = null;
        state.highlightStructIdx = null;
        drawChart();
        renderSidePanel();
      });

      const canvas = document.getElementById('smcCanvas');
      canvas.addEventListener('mousemove', (e) => {
        const rect = canvas.getBoundingClientRect();
        state.mouseX = e.clientX - rect.left;
        state.mouseY = e.clientY - rect.top;

        if (state.isDragging && state.data) {
          const dx = e.clientX - state.dragStartX;
          const candlesPerPx = state.viewCount / Math.max(100, rect.width - 80);
          const shift = Math.round(-dx * candlesPerPx);
          const total = state.data.candles.length;
          state.viewStart = Math.max(0, Math.min(total - state.viewCount, state.dragStartViewStart + shift));
        }
        drawChart();
      });

      canvas.addEventListener('mousedown', (e) => {
        state.isDragging = true;
        state.dragStartX = e.clientX;
        state.dragStartViewStart = state.viewStart;
      });

      window.addEventListener('mouseup', () => {
        state.isDragging = false;
      });

      canvas.addEventListener('mouseleave', () => {
        state.mouseX = null;
        state.mouseY = null;
        drawChart();
      });

      canvas.addEventListener('wheel', (e) => {
        e.preventDefault();
        if (!state.data) return;
        const total = state.data.candles.length;
        const factor = e.deltaY > 0 ? 1.15 : 0.85;
        const nextCount = Math.max(18, Math.min(total, Math.round(state.viewCount * factor)));
        const delta = state.viewCount - nextCount;
        state.viewStart = Math.max(0, Math.min(total - nextCount, state.viewStart + Math.floor(delta * 0.7)));
        state.viewCount = nextCount;
        drawChart();
      }, { passive: false });

      window.addEventListener('resize', drawChart);

      // 页面加载完成后自动拉取 NVDA 默认数据
      fetchAnalysis();
    });
  </script>
</body>
</html>
"""


class SMCRequestHandler(BaseHTTPRequestHandler):
    """处理前端页面与分析 API 请求的 HTTP 处理器"""

    def log_message(self, format, *args):
        pass

    def _send_json(self, payload: dict, status: int = 200):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        try:
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def do_GET(self):
        parsed = urlparse(self.path)
        path = parsed.path

        if path == "/" or path == "/index.html":
            html_bytes = HTML_PAGE.encode("utf-8")
            try:
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(html_bytes)))
                self.end_headers()
                self.wfile.write(html_bytes)
            except (BrokenPipeError, ConnectionResetError):
                pass
            return

        if path == "/api/analyze":
            qs = parse_qs(parsed.query)
            symbol = qs.get("symbol", ["NVDA"])[0]
            interval = qs.get("interval", ["4h"])[0]
            swing_len = int(qs.get("swing_length", ["4"])[0])
            min_fvg = float(qs.get("min_fvg", ["0.001"])[0])
            try:
                result = run_smc_payload(symbol, interval, swing_len, min_fvg)
                self._send_json(result, 200)
            except Exception as exc:
                traceback.print_exc()
                self._send_json({"ok": False, "error": str(exc)}, 500)
            return

        if path == "/api/save_png":
            analyzer = LAST_ANALYSIS_STATE.get("analyzer")
            if analyzer is None:
                self._send_json({"ok": False, "error": "尚无已分析的数据可供导出"}, 400)
                return
            try:
                symbol = LAST_ANALYSIS_STATE["symbol"]
                interval = LAST_ANALYSIS_STATE["interval"]
                data_label = LAST_ANALYSIS_STATE["data_label"]
                ts_str = pd.Timestamp.now().strftime("%Y%m%d_%H%M%S")
                out_dir = os.path.join(CURRENT_DIR, "smc_charts")
                out_path = os.path.join(out_dir, f"SMC_{symbol}_{interval}_{ts_str}.png")

                analyzer.plot_chart(
                    title=f"{data_label} - SMC (BOS/CHoCH), FVG & iFVG Analysis",
                    max_bars=120,
                    save_path=out_path,
                    show_chart=False
                )
                self._send_json({"ok": True, "path": out_path}, 200)
            except Exception as exc:
                self._send_json({"ok": False, "error": str(exc)}, 500)
            return

        self._send_json({"ok": False, "error": "Not Found"}, 404)


def start_server(start_port: int = 8765):
    """启动本地 Web 服务并自动打开默认浏览器"""
    server = None
    port = start_port
    for p in range(start_port, start_port + 10):
        try:
            server = ThreadingHTTPServer(("127.0.0.1", p), SMCRequestHandler)
            port = p
            break
        except OSError:
            continue

    if server is None:
        print("❌ 无法绑定本地端口 (8765-8774 均被占用)。")
        return

    url = f"http://127.0.0.1:{port}"
    print("=" * 64)
    print("🚀 SMC / FVG / iFVG 网页分析工作台已启动！")
    print(f"🌐 访问地址: {url}")
    print("💡 提示: 按 Ctrl + C 可随时停止服务")
    print("=" * 64)

    threading.Timer(0.8, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n👋 服务已安全停止。")
        server.server_close()


if __name__ == "__main__":
    start_server(8765)