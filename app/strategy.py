import numpy as np

from app.config import (
    LAST_ANALYSIS_STATE,
    SMCAnalyzer,
    TIMEFRAME_CONFIG,
    fetch_us_stock_data,
    generate_mock_ohlc,
)
from app.paper_trading import PAPER_ENGINE
from app.quotes import fetch_realtime_quote, get_us_market_session


def format_ts(ts, is_daily: bool) -> str:
    """格式化时间戳字符串"""
    s = str(ts)
    return s[:10] if is_daily else s[:16]


def _local_atr(candles: list, end_index: int, window: int = 20) -> float:
    """计算指定 K 线位置之前的局部 ATR，避免回测使用未来波动率"""
    start = max(0, end_index - window + 1)
    subset = candles[start : end_index + 1]
    if not subset:
        return 0.5
    ranges = [c["high"] - c["low"] for c in subset]
    ref_close = subset[-1]["close"]
    return float(np.mean(ranges)) if ranges else max(ref_close * 0.015, 0.5)


def _simulate_zone_trade(candles: list, start_bar: int, direction: str, top: float, bottom: float, atr: float) -> dict:
    """基于历史 K 线真实推演单个 FVG / iFVG 区域的回踩入场与 1.5R / 2.0R 止盈止损结果"""
    e_low = min(top, bottom)
    e_high = max(top, bottom)
    entry_price = (e_low + e_high) / 2.0
    # 与 _build_plan_card 保持完全一致的止损规则
    pad = max((e_high - e_low) * 0.55, atr * 0.55)

    if direction == "BULLISH":
        sl = e_low - pad
        risk_dist = max(entry_price - sl, atr * 0.3, 0.05)
        tp15 = entry_price + risk_dist * 1.5
        tp20 = entry_price + risk_dist * 2.0
    else:
        sl = e_high + pad
        risk_dist = max(sl - entry_price, atr * 0.3, 0.05)
        tp15 = entry_price - risk_dist * 1.5
        tp20 = entry_price - risk_dist * 2.0

    entered = False
    hit_15 = False
    hit_20 = False
    active_sl = sl

    for j in range(start_bar + 1, len(candles)):
        c = candles[j]
        if not entered:
            if c["low"] <= e_high and c["high"] >= e_low:
                entered = True
            continue

        if direction == "BULLISH":
            if c["low"] <= active_sl:
                # 若已摸到 TP1.5 并推保本，按减仓 50% (+0.75R) 计算
                return {"entered": True, "win_15": hit_15, "win_20": hit_20, "r_res": 0.75 if hit_15 else -1.0}
            if not hit_15 and c["high"] >= tp15:
                hit_15 = True
                active_sl = entry_price
            if c["high"] >= tp20:
                hit_20 = True
                return {"entered": True, "win_15": True, "win_20": True, "r_res": 1.75}
        else:
            if c["high"] >= active_sl:
                return {"entered": True, "win_15": hit_15, "win_20": hit_20, "r_res": 0.75 if hit_15 else -1.0}
            if not hit_15 and c["low"] <= tp15:
                hit_15 = True
                active_sl = entry_price
            if c["low"] <= tp20:
                hit_20 = True
                return {"entered": True, "win_15": True, "win_20": True, "r_res": 1.75}

    return {"entered": entered, "win_15": hit_15, "win_20": hit_20, "r_res": 0.75 if hit_15 else None}


def generate_trading_plan_and_stats(analyzer: SMCAnalyzer, candles: list, swings: list, structures: list, fvgs: list) -> dict:
    """结合 SMC 市场结构、未回补 FVG/iFVG、流动性池与历史样本回测，生成多情景交易计划 (Plan A / B / C)"""
    if len(candles) < 10:
        return {}

    latest_close = candles[-1]["close"]
    recent_ranges = [c["high"] - c["low"] for c in candles[-20:]]
    atr = float(np.mean(recent_ranges)) if recent_ranges else max(latest_close * 0.015, 0.5)

    # 1. 回测历史所有已结束交易的 FVG 与 iFVG 胜率
    fvg_trades = []
    ifvg_trades = []
    for f in fvgs:
        fvg_atr = _local_atr(candles, f["created_index"])
        res_fvg = _simulate_zone_trade(candles, f["created_index"], f["direction"], f["top"], f["bottom"], fvg_atr)
        if res_fvg["entered"] and res_fvg["r_res"] is not None:
            fvg_trades.append(res_fvg)

        if f["is_inverted"] and f["inverted_index"] is not None and f["ifvg_direction"]:
            ifvg_atr = _local_atr(candles, f["inverted_index"])
            res_ifvg = _simulate_zone_trade(candles, f["inverted_index"], f["ifvg_direction"], f["top"], f["bottom"], ifvg_atr)
            if res_ifvg["entered"] and res_ifvg["r_res"] is not None:
                ifvg_trades.append(res_ifvg)

    all_trades = fvg_trades + ifvg_trades
    total_samples = len(all_trades)

    overall_wr_15 = round(sum(1 for t in all_trades if t["win_15"]) / total_samples * 100.0, 1) if total_samples > 0 else 58.5
    overall_wr_20 = round(sum(1 for t in all_trades if t["win_20"]) / total_samples * 100.0, 1) if total_samples > 0 else 48.0
    fvg_wr_15 = round(sum(1 for t in fvg_trades if t["win_15"]) / len(fvg_trades) * 100.0, 1) if fvg_trades else 56.0
    ifvg_wr_15 = round(sum(1 for t in ifvg_trades if t["win_15"]) / len(ifvg_trades) * 100.0, 1) if ifvg_trades else 63.5
    expectancy_r = round(float(np.mean([t["r_res"] for t in all_trades])), 2) if total_samples > 0 else 0.42

    # 2. 计算当前多头 / 空头 / 震荡三种情景的概率分布
    active_fvgs = [f for f in fvgs if not f["is_inverted"] and not f["mitigated"]]
    active_ifvgs = [f for f in fvgs if f["is_inverted"] and not f["ifvg_mitigated"]]

    bull_score = 35.0
    bear_score = 35.0
    range_score = 20.0
    confluence_reasons = []

    if analyzer.current_trend == "BULLISH":
        bull_score += 24.0
        bear_score -= 10.0
        confluence_reasons.append("主趋势结构 (Market Structure) 处于多头排列 (BULLISH)")
    elif analyzer.current_trend == "BEARISH":
        bear_score += 24.0
        bull_score -= 10.0
        confluence_reasons.append("主趋势结构 (Market Structure) 处于空头排列 (BEARISH)")
    else:
        range_score += 18.0
        confluence_reasons.append("当前市场结构处于中性震荡过渡期 (NEUTRAL)")

    if structures:
        last_st = structures[-1]
        if last_st["direction"] == "BULLISH":
            bull_score += 14.0 if last_st["type"] == "CHoCH" else 9.0
            confluence_reasons.append(f"最近结构信号为看涨 {last_st['type']} (突破 ${last_st['broken_price']:.2f})")
        else:
            bear_score += 14.0 if last_st["type"] == "CHoCH" else 9.0
            confluence_reasons.append(f"最近结构信号为看跌 {last_st['type']} (跌破 ${last_st['broken_price']:.2f})")

    bull_fvgs = [f for f in active_fvgs if f["direction"] == "BULLISH"]
    bear_fvgs = [f for f in active_fvgs if f["direction"] == "BEARISH"]
    bull_ifvgs = [f for f in active_ifvgs if f["ifvg_direction"] == "BULLISH"]
    bear_ifvgs = [f for f in active_ifvgs if f["ifvg_direction"] == "BEARISH"]

    bull_score += len(bull_fvgs) * 3.5 + len(bull_ifvgs) * 5.0
    bear_score += len(bear_fvgs) * 3.5 + len(bear_ifvgs) * 5.0

    total_score = max(bull_score + bear_score + range_score, 1.0)
    bull_prob = int(round(max(12.0, min(78.0, bull_score / total_score * 100.0))))
    bear_prob = int(round(max(12.0, min(78.0, bear_score / total_score * 100.0))))
    range_prob = max(8, 100 - bull_prob - bear_prob)
    if bull_prob + bear_prob + range_prob != 100:
        bull_prob += (100 - (bull_prob + bear_prob + range_prob))

    # 3. 寻找未猎杀流动性池 (BSL / SSL) 并构建三套交易计划 (Plan A / Plan B / Plan C)
    unbroken_highs = sorted([s["price"] for s in swings if s["type"] == "HIGH" and not s["broken"] and s["price"] > latest_close])
    unbroken_lows = sorted([s["price"] for s in swings if s["type"] == "LOW" and not s["broken"] and s["price"] < latest_close], reverse=True)

    primary_bias = "LONG" if bull_prob >= bear_prob else "SHORT"
    plans = []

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
        reasons: list,
    ) -> dict:
        e_low = min(entry_low, entry_high)
        e_high = max(entry_low, entry_high)
        e_opt = (e_low + e_high) / 2.0

        if side == "LONG":
            sl = e_low - max((e_high - e_low) * 0.55, atr * 0.55)
            risk_per_share = max(e_opt - sl, atr * 0.3, 0.05)
            tp1 = e_opt + risk_per_share * 1.5
            tp2_cand = next((h for h in unbroken_highs if h > e_opt + risk_per_share * 1.8), None)
            tp2 = tp2_cand if tp2_cand is not None else (e_opt + risk_per_share * 2.5)
            tp3_cand = next((h for h in unbroken_highs if h > tp2 + risk_per_share * 0.2), None)
            tp3 = tp3_cand if tp3_cand is not None else max(tp2 + risk_per_share, e_opt + risk_per_share * 3.5)
        else:
            sl = e_high + max((e_high - e_low) * 0.55, atr * 0.55)
            risk_per_share = max(sl - e_opt, atr * 0.3, 0.05)
            tp1 = e_opt - risk_per_share * 1.5
            tp2_cand = next((l for l in unbroken_lows if l < e_opt - risk_per_share * 1.8), None)
            tp2 = tp2_cand if tp2_cand is not None else (e_opt - risk_per_share * 2.5)
            tp3_cand = next((l for l in unbroken_lows if l < tp2 - risk_per_share * 0.2), None)
            tp3 = tp3_cand if tp3_cand is not None else min(tp2 - risk_per_share, e_opt - risk_per_share * 3.5)

        rr_ratio = round(abs(tp2 - e_opt) / max(risk_per_share, 1e-4), 1)
        risk_pct = round(risk_per_share / max(e_opt, 1e-4) * 100.0, 2)
        suggested_pos_pct = min(35, max(5, int(round(1.5 / max(risk_pct, 0.25) * 100.0))))

        return {
            "id": plan_id,
            "tag": tag,
            "side": side,
            "title": title,
            "setup_source": setup_source,
            "entry_low": round(e_low, 2),
            "entry_high": round(e_high, 2),
            "entry_optimal": round(e_opt, 2),
            "stop_loss": round(sl, 2),
            "tp1": round(tp1, 2),
            "tp2": round(tp2, 2),
            "tp3": round(tp3, 2),
            "rr_ratio": rr_ratio,
            "risk_pct": risk_pct,
            "suggested_pos_pct": suggested_pos_pct,
            "estimated_win_rate": round(min(84.5, max(42.0, est_wr)), 1),
            "probability_weight": prob_weight,
            "trigger_condition": trigger_cond,
            "reasons": reasons,
        }

    if primary_bias == "LONG":
        all_bull_zones = sorted(
            [dict(z, _kind="iFVG") for z in bull_ifvgs if z["bottom"] <= latest_close + atr * 0.5]
            + [dict(z, _kind="FVG") for z in bull_fvgs if z["bottom"] <= latest_close + atr * 0.5],
            key=lambda x: abs(latest_close - x["mid"]),
        )

        if all_bull_zones:
            z1 = all_bull_zones[0]
            a_low, a_high = z1["bottom"], z1["top"]
            a_src = f"看涨{'反转 ' if z1['_kind'] == 'iFVG' else ''}{z1['_kind']} #{z1['id']} 支撑区"
            a_wr = (ifvg_wr_15 if z1["_kind"] == "iFVG" else fvg_wr_15)
            a_reasons = list(confluence_reasons) + [
                f"回踩下方 {a_src} (${a_low:.2f} - ${a_high:.2f}) 形成机构买盘共振"
            ]
        else:
            a_low = latest_close - atr * 0.85
            a_high = latest_close - atr * 0.35
            a_src = "ATR 斐波那契 OTE 回调区间"
            a_wr = overall_wr_15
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
            est_wr=a_wr,
            prob_weight=bull_prob,
            trigger_cond=f"价格回落至 ${min(a_low, a_high):.2f}-${max(a_low, a_high):.2f} 出现下影线止跌或小周期 CHoCH 确认后入场。",
            reasons=a_reasons,
        )
        plans.append(plan_a)

        deeper_zones = [z for z in all_bull_zones[1:] if z["top"] < plan_a["entry_low"]]
        if deeper_zones:
            z2 = deeper_zones[0]
            b_low, b_high = z2["bottom"], z2["top"]
            b_src = f"深层看涨 {z2['_kind']} #{z2['id']} 机构需求区"
            b_wr = (ifvg_wr_15 if z2["_kind"] == "iFVG" else fvg_wr_15)
            b_reasons = [
                f"若 Plan A 浅回调未能守住，下方 {b_src} (${b_low:.2f}-${b_high:.2f}) 为第二道强防守",
                "深折价区 (Deep Discount) 入场具备更优的盈亏比空间",
            ]
        elif unbroken_lows:
            ssl_p = unbroken_lows[0]
            b_low, b_high = ssl_p - atr * 0.25, ssl_p + atr * 0.20
            b_src = f"卖方流动性池 SSL (${ssl_p:.2f}) 假跌破回收"
            b_wr = overall_wr_15
            b_reasons = [
                f"机构常先向下扫荡 ${ssl_p:.2f} 处多头止损盘 (Liquidity Sweep) 后再拉升",
                "等待刺穿前低后实体迅速收回至前低上方时右侧切入",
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
                "原支撑区发生角色互换 (S/R Flip) 转化为看跌 iFVG 阻力",
            ],
        )
        plans.append(plan_c)

    else:
        all_bear_zones = sorted(
            [dict(z, _kind="iFVG") for z in bear_ifvgs if z["top"] >= latest_close - atr * 0.5]
            + [dict(z, _kind="FVG") for z in bear_fvgs if z["top"] >= latest_close - atr * 0.5],
            key=lambda x: abs(latest_close - x["mid"]),
        )

        if all_bear_zones:
            z1 = all_bear_zones[0]
            a_low, a_high = z1["bottom"], z1["top"]
            a_src = f"看跌{'反转 ' if z1['_kind'] == 'iFVG' else ''}{z1['_kind']} #{z1['id']} 阻力区"
            a_wr = (ifvg_wr_15 if z1["_kind"] == "iFVG" else fvg_wr_15)
            a_reasons = list(confluence_reasons) + [
                f"反弹测试上方 {a_src} (${a_low:.2f} - ${a_high:.2f}) 形成机构抛压共振"
            ]
        else:
            a_low = latest_close + atr * 0.35
            a_high = latest_close + atr * 0.85
            a_src = "ATR 斐波那契 OTE 反弹阻力区"
            a_wr = overall_wr_15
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
            est_wr=a_wr,
            prob_weight=bear_prob,
            trigger_cond=f"价格反弹进入 ${min(a_low, a_high):.2f}-${max(a_low, a_high):.2f} 出现长上影线受阻或小周期 CHoCH 确认后做空。",
            reasons=a_reasons,
        )
        plans.append(plan_a)

        higher_zones = [z for z in all_bear_zones[1:] if z["bottom"] > plan_a["entry_high"]]
        if higher_zones:
            z2 = higher_zones[0]
            b_low, b_high = z2["bottom"], z2["top"]
            b_src = f"深层看跌 {z2['_kind']} #{z2['id']} 机构供给区"
            b_wr = (ifvg_wr_15 if z2["_kind"] == "iFVG" else fvg_wr_15)
            b_reasons = [
                f"若短线轧空突破 Plan A 区域，上方 {b_src} (${b_low:.2f}-${b_high:.2f}) 为第二道核心供给带",
                "高溢价区 (Deep Premium) 放空具备更高盈亏比与安全边际",
            ]
        elif unbroken_highs:
            bsl_p = unbroken_highs[0]
            b_low, b_high = bsl_p - atr * 0.20, bsl_p + atr * 0.25
            b_src = f"买方流动性池 BSL (${bsl_p:.2f}) 假突破猎杀"
            b_wr = overall_wr_15
            b_reasons = [
                f"机构常先向上扫荡 ${bsl_p:.2f} 处空头止损盘 (BSL Sweep) 获取流动性后再下跌",
                "等待刺破前高后实体迅速跌回前高下方时右侧顺势做空",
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
                "原阻力带发生角色互换 (S/R Flip) 转化为看涨 iFVG 支撑",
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
    quote_session = get_us_market_session()
    quote_source = "K线收盘"
    quote_time = candles[-1]["time"] if candles else "--"

    rt_quote = None if is_mock else fetch_realtime_quote(symbol)
    if rt_quote and rt_quote.get("price", 0) > 0:
        latest_close = rt_quote["price"]
        change_pct = rt_quote["change_pct"]
        quote_session = rt_quote["session"]
        quote_source = rt_quote["source"]
        quote_time = rt_quote["updated_at"]
        if candles:
            candles[-1]["close"] = round(float(latest_close), 4)
            candles[-1]["high"] = max(candles[-1]["high"], candles[-1]["close"])
            candles[-1]["low"] = min(candles[-1]["low"], candles[-1]["close"])

    trading_plan = generate_trading_plan_and_stats(analyzer, candles, swings, structures, fvgs)

    if candles:
        LAST_ANALYSIS_STATE["latest_close"] = latest_close
        LAST_ANALYSIS_STATE["latest_high"] = candles[-1]["high"]
        LAST_ANALYSIS_STATE["latest_low"] = candles[-1]["low"]
        PAPER_ENGINE.update_market_tick(symbol, latest_close, candles[-1]["high"], candles[-1]["low"])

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
        "quote_session": quote_session,
        "quote_source": quote_source,
        "quote_time": quote_time,
        "candles": candles,
        "swings": swings,
        "structures": structures,
        "fvgs": fvgs,
        "trading_plan": trading_plan,
        "paper_account": PAPER_ENGINE.get_summary(),
    }
