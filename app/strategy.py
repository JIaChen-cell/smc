import math
import threading
import time
from typing import Dict, List, Optional, Tuple

import numpy as np

from app.config import (
    LAST_ANALYSIS_STATE,
    SMCAnalyzer,
    TIMEFRAME_CONFIG,
    fetch_us_stock_data,
    generate_mock_ohlc,
    local_atr_from_candles,
)
from app.paper_trading import PAPER_ENGINE
from app.quotes import fetch_realtime_quote, get_us_market_session

# 高一级周期映射 (MTF 共振)
HTF_MAP = {
    "15m": "1h",
    "1h": "4h",
    "4h": "1d",
    "1d": "1wk",
    "1wk": None,
}

_HTF_CACHE_LOCK = threading.Lock()
_HTF_CACHE: Dict[Tuple[str, str], Tuple[float, dict]] = {}
_HTF_CACHE_TTL = 180.0


def format_ts(ts, is_daily: bool) -> str:
    """格式化时间戳字符串"""
    s = str(ts)
    return s[:10] if is_daily else s[:16]


def _local_atr(candles: list, end_index: int, window: int = 14) -> float:
    """计算指定 K 线位置之前的局部标准 True Range ATR（含跳空，无未来函数）"""
    return local_atr_from_candles(candles, end_index, window=window)


def _zones_overlap(a_low: float, a_high: float, b_low: float, b_high: float) -> bool:
    """判断两个价格区间是否有重叠"""
    return min(a_high, b_high) >= max(a_low, b_low)


def _normalize_probs(bull_score: float, bear_score: float, range_score: float) -> Tuple[int, int, int]:
    """严格按非负得分比例归一化概率（最大余额法，保证加总=100且不倒置大小顺序）"""
    raw = [max(1.0, float(bull_score)), max(1.0, float(bear_score)), max(1.0, float(range_score))]
    total = sum(raw)
    exact = [v / total * 100.0 for v in raw]
    floors = [int(np.floor(x)) for x in exact]
    remainder = 100 - sum(floors)
    order = sorted(range(3), key=lambda i: exact[i] - floors[i], reverse=True)
    for k in range(remainder):
        floors[order[k]] += 1
    return floors[0], floors[1], floors[2]


def _shrink_win_rate(wins: int, samples: int, prior_wr: float = 50.0, prior_k: float = 6.0) -> Optional[float]:
    """贝叶斯收缩胜率：样本越少越保守地向中性先验靠拢；0 样本返回 None"""
    if samples <= 0:
        return None
    return round((wins + prior_k * (prior_wr / 100.0)) / (samples + prior_k) * 100.0, 1)


def _is_trend_aligned(candles: list, bar_idx: int, direction: str) -> bool:
    """无未来函数判断信号出现时刻是否顺应 EMA20/EMA50 趋势方向"""
    if bar_idx < 10:
        return True
    closes = [float(c["close"]) for c in candles[: bar_idx + 1]]
    if len(closes) >= 20:
        import pandas as pd
        ema20 = float(pd.Series(closes).ewm(span=20, adjust=False).mean().iloc[-1])
        ema50 = float(pd.Series(closes).ewm(span=50, adjust=False).mean().iloc[-1])
        cur_c = closes[-1]
        if direction == "BULLISH":
            return (ema20 >= ema50) or (cur_c >= ema20)
        return (ema20 <= ema50) or (cur_c <= ema20)
    return True


def _simulate_zone_trade(
    candles: list,
    start_bar: int,
    direction: str,
    top: float,
    bottom: float,
    atr: float,
    max_hold_bars: int = 40,
    cost_r: float = 0.05,
) -> dict:
    """
    基于历史 K 线保守推演单个 FVG / iFVG 区域的回踩入场与 1.5R / 2.0R 止盈止损结果：
    - 标准 TR-ATR 缓冲止损
    - 同 bar 触及 TP1.5 后不继续假定同 bar 摸 TP2.0
    - 超时 max_hold_bars 按期末收盘真实 R 结算
    - 扣除双边滑点/手续费估算 cost_r
    """
    e_low = min(top, bottom)
    e_high = max(top, bottom)
    entry_price = (e_low + e_high) / 2.0
    pad = max((e_high - e_low) * 0.55, atr * 0.90)

    if direction == "BULLISH":
        sl = e_low - pad
        risk_dist = max(entry_price - sl, atr * 0.35, 0.05)
        tp15 = entry_price + risk_dist * 1.5
        tp20 = entry_price + risk_dist * 2.0
    else:
        sl = e_high + pad
        risk_dist = max(sl - entry_price, atr * 0.35, 0.05)
        tp15 = entry_price - risk_dist * 1.5
        tp20 = entry_price - risk_dist * 2.0

    entered = False
    entry_bar = -1
    hit_15 = False
    hit_20 = False
    active_sl = sl

    for j in range(start_bar + 1, len(candles)):
        c = candles[j]
        if not entered:
            if c["low"] <= e_high and c["high"] >= e_low:
                entered = True
                entry_bar = j
                # 入场当根若收盘已击穿止损则保守按止损计，否则从下一根再评估 TP/SL
                if (direction == "BULLISH" and c["close"] <= active_sl) or (
                    direction == "BEARISH" and c["close"] >= active_sl
                ):
                    return {"entered": True, "win_15": False, "win_20": False, "r_res": round(-1.0 - cost_r, 3)}
            continue

        if direction == "BULLISH":
            if c["low"] <= active_sl:
                raw_r = 0.75 if hit_15 else -1.0
                return {"entered": True, "win_15": hit_15, "win_20": hit_20, "r_res": round(raw_r - cost_r, 3)}
            if not hit_15 and c["high"] >= tp15:
                hit_15 = True
                active_sl = entry_price
                # 保守原则：不假定同一根 K 线先到 TP1.5 再到 TP2.0
                continue
            if hit_15 and c["high"] >= tp20:
                hit_20 = True
                return {"entered": True, "win_15": True, "win_20": True, "r_res": round(1.75 - cost_r, 3)}
        else:
            if c["high"] >= active_sl:
                raw_r = 0.75 if hit_15 else -1.0
                return {"entered": True, "win_15": hit_15, "win_20": hit_20, "r_res": round(raw_r - cost_r, 3)}
            if not hit_15 and c["low"] <= tp15:
                hit_15 = True
                active_sl = entry_price
                continue
            if hit_15 and c["low"] <= tp20:
                hit_20 = True
                return {"entered": True, "win_15": True, "win_20": True, "r_res": round(1.75 - cost_r, 3)}

        # 超时平仓结算真实 R
        if (j - entry_bar) >= max_hold_bars:
            if hit_15:
                rem_r = ((c["close"] - entry_price) / risk_dist) if direction == "BULLISH" else ((entry_price - c["close"]) / risk_dist)
                raw_r = 0.75 + 0.5 * max(0.0, rem_r)
            else:
                raw_r = ((c["close"] - entry_price) / risk_dist) if direction == "BULLISH" else ((entry_price - c["close"]) / risk_dist)
                raw_r = max(-1.0, min(1.5, raw_r))
            return {"entered": True, "win_15": hit_15, "win_20": hit_20, "r_res": round(raw_r - cost_r, 3)}

    return {"entered": entered, "win_15": hit_15, "win_20": hit_20, "r_res": round(0.75 - cost_r, 3) if hit_15 else None}


def _wilson_ci(wins: int, samples: int, z: float = 1.96) -> Tuple[Optional[float], Optional[float]]:
    """Wilson 95% 置信区间，避免小样本胜率出现虚高/过窄区间"""
    if samples <= 0:
        return None, None
    p = wins / samples
    denom = 1.0 + z * z / samples
    center = (p + z * z / (2.0 * samples)) / denom
    half = z * math.sqrt(p * (1.0 - p) / samples + z * z / (4.0 * samples * samples)) / denom
    return round(max(0.0, center - half) * 100.0, 1), round(min(1.0, center + half) * 100.0, 1)


def _simulate_plan_trade(
    candles: list,
    start_bar: int,
    direction: str,
    top: float,
    bottom: float,
    atr: float,
    tp1_r: float,
    tp2_r: float,
    tp3_r: float,
    max_hold_bars: int = 40,
    cost_r: float = 0.05,
) -> dict:
    """按某套计划自身的止损/TP1/TP2/TP3 风险倍数回测历史同类型区间。
    执行假设：50% 仓位在 TP1 止盈并推保本，25% 在 TP2，25% 在 TP3；
    同根 K 线只处理一个目标，避免高估；未完成交易不计入样本。
    """
    e_low = min(top, bottom)
    e_high = max(top, bottom)
    entry_price = (e_low + e_high) / 2.0
    pad = max((e_high - e_low) * 0.55, atr * 0.90)

    if direction == "BULLISH":
        sl = e_low - pad
        risk_dist = max(entry_price - sl, atr * 0.35, 0.05)
        tp1 = entry_price + risk_dist * tp1_r
        tp2 = entry_price + risk_dist * tp2_r
        tp3 = entry_price + risk_dist * tp3_r
    else:
        sl = e_high + pad
        risk_dist = max(sl - entry_price, atr * 0.35, 0.05)
        tp1 = entry_price - risk_dist * tp1_r
        tp2 = entry_price - risk_dist * tp2_r
        tp3 = entry_price - risk_dist * tp3_r

    entered = False
    entry_bar = -1
    hit1 = hit2 = hit3 = False
    active_sl = sl
    realized_r = 0.0
    open_weight = 1.0

    def _finish(raw_r: float) -> dict:
        return {
            "entered": True,
            "win_tp1": hit1,
            "win_tp2": hit2,
            "win_tp3": hit3,
            "r_res": round(raw_r - cost_r, 3),
        }

    for j in range(start_bar + 1, len(candles)):
        c = candles[j]
        if not entered:
            if c["low"] <= e_high and c["high"] >= e_low:
                entered = True
                entry_bar = j
                if (direction == "BULLISH" and c["close"] <= sl) or (
                    direction == "BEARISH" and c["close"] >= sl
                ):
                    return {
                        "entered": True,
                        "win_tp1": False,
                        "win_tp2": False,
                        "win_tp3": False,
                        "r_res": round(-1.0 - cost_r, 3),
                    }
            continue

        if direction == "BULLISH":
            if c["low"] <= active_sl:
                rem_r = 0.0 if hit1 else -1.0
                return _finish(realized_r + open_weight * rem_r)
            if not hit1 and c["high"] >= tp1:
                hit1 = True
                realized_r += 0.5 * tp1_r
                open_weight = 0.5
                active_sl = entry_price
                if (j - entry_bar) >= max_hold_bars:
                    close_r = (c["close"] - entry_price) / risk_dist
                    return _finish(realized_r + open_weight * close_r)
                continue
            if hit1 and not hit2 and c["high"] >= tp2:
                hit2 = True
                realized_r += 0.25 * tp2_r
                open_weight = 0.25
                if (j - entry_bar) >= max_hold_bars:
                    close_r = (c["close"] - entry_price) / risk_dist
                    return _finish(realized_r + open_weight * close_r)
                continue
            if hit2 and not hit3 and c["high"] >= tp3:
                hit3 = True
                realized_r += 0.25 * tp3_r
                open_weight = 0.0
                return _finish(realized_r)
        else:
            if c["high"] >= active_sl:
                rem_r = 0.0 if hit1 else -1.0
                return _finish(realized_r + open_weight * rem_r)
            if not hit1 and c["low"] <= tp1:
                hit1 = True
                realized_r += 0.5 * tp1_r
                open_weight = 0.5
                active_sl = entry_price
                if (j - entry_bar) >= max_hold_bars:
                    close_r = (entry_price - c["close"]) / risk_dist
                    return _finish(realized_r + open_weight * close_r)
                continue
            if hit1 and not hit2 and c["low"] <= tp2:
                hit2 = True
                realized_r += 0.25 * tp2_r
                open_weight = 0.25
                if (j - entry_bar) >= max_hold_bars:
                    close_r = (entry_price - c["close"]) / risk_dist
                    return _finish(realized_r + open_weight * close_r)
                continue
            if hit2 and not hit3 and c["low"] <= tp3:
                hit3 = True
                realized_r += 0.25 * tp3_r
                open_weight = 0.0
                return _finish(realized_r)

        if (j - entry_bar) >= max_hold_bars:
            close_r = ((c["close"] - entry_price) / risk_dist) if direction == "BULLISH" else ((entry_price - c["close"]) / risk_dist)
            if hit1:
                return _finish(realized_r + open_weight * close_r)
            close_r = max(-1.0, min(tp1_r, close_r))
            return _finish(close_r)

    if entered and hit1 and len(candles) > 0:
        c = candles[-1]
        close_r = ((c["close"] - entry_price) / risk_dist) if direction == "BULLISH" else ((entry_price - c["close"]) / risk_dist)
        return _finish(realized_r + open_weight * close_r)
    return {"entered": entered, "win_tp1": hit1, "win_tp2": hit2, "win_tp3": hit3, "r_res": None}


def _evaluate_plan_history(plan: dict, fvgs: list, candles: list) -> dict:
    """针对单套计划，按它自己的 TP1/TP2/TP3 与止损倍数回测历史同向同类型结构，输出样本量与置信区间"""
    side = plan["side"]
    direction = "BULLISH" if side == "LONG" else "BEARISH"
    entry_price = max(float(plan["entry_optimal"]), 1e-4)
    risk = max(abs(entry_price - float(plan["stop_loss"])), 1e-4)
    tp1_r = max(abs(float(plan["tp1"]) - entry_price) / risk, 0.1)
    tp2_r = max(abs(float(plan["tp2"]) - entry_price) / risk, tp1_r)
    tp3_r = max(abs(float(plan["tp3"]) - entry_price) / risk, tp2_r)

    source = str(plan.get("setup_source", ""))
    fvg_zones = []
    ifvg_zones = []
    if "iFVG" in source:
        archetype = "历史同向 iFVG 反转区间"
        for f in fvgs:
            if f.get("is_inverted") and f.get("inverted_index") is not None and f.get("ifvg_direction") == direction:
                ifvg_zones.append((f["inverted_index"], f["top"], f["bottom"]))
    elif "FVG" in source:
        archetype = "历史同向 FVG 缺口区间"
        for f in fvgs:
            if f.get("direction") == direction:
                fvg_zones.append((f["created_index"], f["top"], f["bottom"]))
    else:
        archetype = "历史同向 FVG/iFVG 区间（近似）"
        for f in fvgs:
            if f.get("is_inverted") and f.get("inverted_index") is not None and f.get("ifvg_direction") == direction:
                ifvg_zones.append((f["inverted_index"], f["top"], f["bottom"]))
            elif f.get("direction") == direction:
                fvg_zones.append((f["created_index"], f["top"], f["bottom"]))
    zones = fvg_zones + ifvg_zones

    trades = []
    for start_idx, top, bottom in zones:
        if start_idx is None or start_idx < 1:
            continue
        zone_atr = _local_atr(candles, start_idx, window=14)
        res = _simulate_plan_trade(
            candles, start_idx, direction, top, bottom, zone_atr,
            tp1_r=tp1_r, tp2_r=tp2_r, tp3_r=tp3_r,
        )
        if res["entered"] and res["r_res"] is not None:
            trades.append(res)

    samples = len(trades)
    wins1 = sum(1 for t in trades if t["win_tp1"])
    wins2 = sum(1 for t in trades if t["win_tp2"])
    wins3 = sum(1 for t in trades if t["win_tp3"])
    wr1 = round(wins1 / samples * 100.0, 1) if samples > 0 else None
    wr2 = round(wins2 / samples * 100.0, 1) if samples > 0 else None
    wr3 = round(wins3 / samples * 100.0, 1) if samples > 0 else None
    ci_low, ci_high = _wilson_ci(wins1, samples)
    expectancy_r = round(float(np.mean([t["r_res"] for t in trades])), 2) if samples > 0 else None
    wr1_adj = _shrink_win_rate(wins1, samples, prior_wr=50.0, prior_k=6.0)

    if samples == 0:
        confidence_level, confidence_label = "none", "无历史样本"
    elif samples < 10:
        confidence_level, confidence_label = "low", "样本不足"
    elif samples < 30 or (ci_high is not None and ci_low is not None and (ci_high - ci_low) > 25.0):
        confidence_level, confidence_label = "medium", "参考"
    else:
        confidence_level, confidence_label = "high", "较可信"

    return {
        "archetype": archetype,
        "samples": samples,
        "wins_tp1": wins1,
        "win_rate_tp1": wr1,
        "win_rate_tp1_adj": wr1_adj,
        "wins_tp2": wins2,
        "win_rate_tp2": wr2,
        "wins_tp3": wins3,
        "win_rate_tp3": wr3,
        "ci95_low": ci_low,
        "ci95_high": ci_high,
        "expectancy_r": expectancy_r,
        "targets_r": {
            "tp1": round(tp1_r, 2),
            "tp2": round(tp2_r, 2),
            "tp3": round(tp3_r, 2),
        },
        "confidence_level": confidence_level,
        "confidence_label": confidence_label,
        "note": "按本计划自身 TP1/TP2/TP3 与止损风险倍数回测同类型历史结构（50% TP1 推保本，25% TP2，25% TP3，含成本与超时）",
    }


def _plan_validity_seconds(interval: str) -> int:
    bar_minutes = {"15m": 15, "1h": 60, "4h": 240, "1d": 1440, "1wk": 10080}.get(interval, 60)
    valid_bars = {"15m": 16, "1h": 12, "4h": 10, "1d": 10, "1wk": 6}.get(interval, 12)
    return bar_minutes * valid_bars * 60


def _compute_plan_state(plan: dict, price: float, now_ts: float) -> dict:
    """依据最新价与有效期计算计划当前状态：waiting / triggered / invalidated / expired"""
    side = plan.get("side")
    stop = float(plan.get("stop_loss", 0.0))
    entry_low = float(plan.get("entry_low", 0.0))
    entry_high = float(plan.get("entry_high", 0.0))
    is_reversal = plan.get("id") == "plan_c"
    if price > 0:
        # Plan C 属于破位后的反转剧本，触发前价格通常位于止损位的另一侧，不能仅凭现价越过失控位就判失效
        if not is_reversal and side == "LONG" and stop > 0 and price <= stop:
            return {
                "status": "invalidated",
                "label": "计划已失效",
                "reason": f"现价 ${price:.2f} 已跌破失效位 ${stop:.2f}",
            }
        if not is_reversal and side == "SHORT" and stop > 0 and price >= stop:
            return {
                "status": "invalidated",
                "label": "计划已失效",
                "reason": f"现价 ${price:.2f} 已突破失效位 ${stop:.2f}",
            }
        if entry_low <= price <= entry_high:
            return {
                "status": "triggered",
                "label": "已进入入场区",
                "reason": f"现价 ${price:.2f} 位于计划入场区 ${entry_low:.2f}-${entry_high:.2f}",
            }
    expires_at = float(plan.get("expires_at_ts", 0.0))
    if expires_at > 0 and now_ts >= expires_at:
        return {
            "status": "expired",
            "label": "计划已过期",
            "reason": "有效期内价格未进入入场区",
        }
    return {
        "status": "waiting",
        "label": "等待触发",
        "reason": "等待价格进入计划入场区",
    }


def _attach_plan_states(plans: list, latest_close: float, interval: str, now_ts: Optional[float] = None) -> None:
    now_ts = int(time.time() if now_ts is None else now_ts)
    validity_sec = _plan_validity_seconds(interval)
    expires_at = now_ts + validity_sec
    expires_label = time.strftime("%Y-%m-%d %H:%M", time.localtime(expires_at))
    for plan in plans:
        plan["created_at_ts"] = now_ts
        plan["expires_at_ts"] = expires_at
        plan["expires_at"] = expires_label
        plan["valid_minutes"] = int(round(validity_sec / 60.0))
        plan["state"] = _compute_plan_state(plan, latest_close, now_ts)


def fetch_htf_context(symbol: str, interval: str, swing_len: int = 4) -> Optional[dict]:
    """获取高一级周期的 SMC 趋势与区间位置（带 3 分钟缓存，失败时返回 None）"""
    htf = HTF_MAP.get(interval)
    if not htf or htf not in TIMEFRAME_CONFIG:
        return None

    key = (symbol.upper(), htf)
    now = time.time()
    with _HTF_CACHE_LOCK:
        cached = _HTF_CACHE.get(key)
        if cached and (now - cached[0]) < _HTF_CACHE_TTL:
            return dict(cached[1])

    try:
        period, default_fvg = TIMEFRAME_CONFIG[htf]
        df_htf = fetch_us_stock_data(ticker=symbol, period=period, interval=htf)
        if df_htf is None or len(df_htf) < 20:
            return None
        an_htf = SMCAnalyzer(df=df_htf, swing_length=max(3, min(swing_len, 6)), fvg_min_size_pct=default_fvg)
        an_htf.run_analysis()
        ctx = {
            "interval": htf,
            "trend": an_htf.current_trend,
            "zone": an_htf.dealing_range.get("zone") if an_htf.dealing_range else None,
            "price_pct": an_htf.dealing_range.get("price_pct") if an_htf.dealing_range else None,
        }
        with _HTF_CACHE_LOCK:
            _HTF_CACHE[key] = (now, ctx)
        return dict(ctx)
    except Exception:
        return None


def serialize_smc_analysis(analyzer: SMCAnalyzer, interval: str) -> tuple:
    """将 SMCAnalyzer 的分析结果统一序列化为前端/扫描器共用的结构"""
    is_daily = interval in ("1d", "1wk")
    candles = []
    for idx, row in analyzer.df.iterrows():
        item = {
            "index": int(idx),
            "time": format_ts(analyzer.timestamps[idx], is_daily),
            "open": round(float(row["open"]), 4),
            "high": round(float(row["high"]), 4),
            "low": round(float(row["low"]), 4),
            "close": round(float(row["close"]), 4),
        }
        if analyzer.has_volume and "volume" in analyzer.df.columns:
            item["volume"] = int(max(0, round(float(row["volume"]))))
        candles.append(item)

    swings = [
        {
            "index": int(s.index),
            "time": format_ts(s.timestamp, is_daily),
            "price": round(float(s.price), 4),
            "type": s.type,
            "broken": bool(s.broken),
            "swept": bool(s.swept),
            "swept_index": int(s.swept_index) if s.swept_index is not None else None,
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

    last_bar_idx = max(0, len(candles) - 1)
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
            "mitigation_status": f.mitigation_status,
            "fill_ratio": round(float(f.fill_ratio), 2),
            "ce_filled": bool(f.ce_filled),
            "displacement_score": float(f.displacement_score),
            "gap_atr_ratio": float(f.gap_atr_ratio),
            "volume_ratio": float(f.volume_ratio) if f.volume_ratio is not None else None,
            "is_strong": bool(f.is_strong),
            "fvg_end_index": int(fvg_end) if fvg_end is not None else last_bar_idx,
            "is_inverted": bool(f.is_inverted),
            "inverted_index": int(f.inverted_index) if f.inverted_index is not None else None,
            "inverted_time": format_ts(f.inverted_timestamp, is_daily) if f.inverted_timestamp else None,
            "ifvg_direction": f.ifvg_direction,
            "ifvg_mitigated": bool(f.ifvg_mitigated),
            "ifvg_mitigated_index": int(f.ifvg_mitigated_index) if f.ifvg_mitigated_index is not None else None,
            "ifvg_mitigation_status": f.ifvg_mitigation_status,
            "ifvg_fill_ratio": round(float(f.ifvg_fill_ratio), 2),
            "ifvg_invalidated": bool(f.ifvg_invalidated),
            "ifvg_end_index": int(ifvg_end) if ifvg_end is not None else None,
        })

    order_blocks = [
        {
            "id": int(ob.id),
            "created_index": int(ob.created_index),
            "time": format_ts(ob.timestamp, is_daily),
            "direction": ob.direction,
            "top": round(float(ob.top), 4),
            "bottom": round(float(ob.bottom), 4),
            "mid": round(float((ob.top + ob.bottom) / 2.0), 4),
            "mitigated": bool(ob.mitigated),
            "invalidated": bool(ob.invalidated),
            "end_index": int(ob.invalidated_index) if ob.invalidated and ob.invalidated_index is not None else last_bar_idx,
        }
        for ob in analyzer.order_blocks
    ]

    liquidity_levels = [
        {
            "id": int(lv.id),
            "kind": lv.kind,
            "price": round(float(lv.price), 4),
            "first_index": int(lv.first_index),
            "second_index": int(lv.second_index),
            "time": format_ts(lv.timestamp, is_daily),
            "swept": bool(lv.swept),
            "swept_index": int(lv.swept_index) if lv.swept_index is not None else None,
        }
        for lv in analyzer.liquidity_levels
    ]

    sweeps = [
        {
            "index": int(sw.index),
            "time": format_ts(sw.timestamp, is_daily),
            "direction": sw.direction,
            "swept_price": round(float(sw.swept_price), 4),
            "swing_index": int(sw.swing_index),
            "kind": sw.kind,
        }
        for sw in analyzer.sweeps
    ]

    return candles, swings, structures, fvgs, order_blocks, liquidity_levels, sweeps


_BT_HISTORY_LOCK = threading.Lock()
_BT_HISTORY_CACHE: Dict[Tuple[str, str, int, float], Tuple[float, list, list]] = {}
_BT_HISTORY_TTL = 600.0

# 回测窗口与图表展示窗口分离：图上看近段结构，统计用更长历史覆盖不同行情
BACKTEST_PERIODS = {
    "15m": "1mo",   # Yahoo 15m 约 60 天上限
    "1h": "1y",
    "4h": "2y",     # 4H 由 1H 合成，Yahoo 1H 最大约 730 天（2 年），无法拉 10 年
    "1d": "10y",
    "1wk": "10y",
}


def _get_extended_backtest_data(symbol: str, interval: str, swing_len: int, fvg_threshold: float):
    """拉取更长历史并提取 FVG/iFVG 供回测使用（带 10 分钟内存缓存）；失败返回 None 由调用方回退到当前图表数据"""
    cache_key = (symbol.upper(), interval, int(swing_len), round(float(fvg_threshold), 6))
    now = time.time()
    with _BT_HISTORY_LOCK:
        cached = _BT_HISTORY_CACHE.get(cache_key)
        if cached and (now - cached[0]) < _BT_HISTORY_TTL:
            return cached[1], cached[2]

    period = BACKTEST_PERIODS.get(interval)
    if not period:
        return None
    df_bt = fetch_us_stock_data(ticker=symbol, period=period, interval=interval)
    if df_bt is None or len(df_bt) < 40:
        return None
    bt_analyzer = SMCAnalyzer(df=df_bt, swing_length=swing_len, fvg_min_size_pct=fvg_threshold)
    bt_analyzer.run_analysis()
    bt_candles, _, _, bt_fvgs, *_ = serialize_smc_analysis(bt_analyzer, interval)
    if len(bt_candles) < 40:
        return None
    with _BT_HISTORY_LOCK:
        _BT_HISTORY_CACHE[cache_key] = (now, bt_candles, bt_fvgs)
    return bt_candles, bt_fvgs


def generate_trading_plan_and_stats(
    analyzer: SMCAnalyzer,
    candles: list,
    swings: list,
    structures: list,
    fvgs: list,
    order_blocks: Optional[list] = None,
    liquidity_levels: Optional[list] = None,
    sweeps: Optional[list] = None,
    htf_context: Optional[dict] = None,
    interval: str = "4h",
    backtest_candles: Optional[list] = None,
    backtest_fvgs: Optional[list] = None,
) -> dict:
    """结合 SMC 市场结构、OB/FVG/iFVG 共振、流动性池、OTE 区间、MTF 共振与真实回测生成交易计划"""
    if len(candles) < 10:
        return {}

    order_blocks = order_blocks or []
    liquidity_levels = liquidity_levels or []
    sweeps = sweeps or []
    dr = analyzer.dealing_range or {}

    latest_close = candles[-1]["close"]
    atr = _local_atr(candles, len(candles) - 1, window=14)

    if backtest_candles and backtest_fvgs is not None and len(backtest_candles) > len(candles):
        bt_candles_eval, bt_fvgs_eval = backtest_candles, backtest_fvgs
    else:
        bt_candles_eval, bt_fvgs_eval = candles, fvgs
    backtest_extended = bt_candles_eval is not candles

    # 1. 回测历史所有已结束交易的 FVG 与 iFVG 胜率（优先使用更长的独立回测窗口，不含未来函数、含成本与超时退出）
    fvg_trades = []
    ifvg_trades = []
    for f in bt_fvgs_eval:
        fvg_atr = _local_atr(bt_candles_eval, f["created_index"], window=14)
        res_fvg = _simulate_zone_trade(bt_candles_eval, f["created_index"], f["direction"], f["top"], f["bottom"], fvg_atr)
        if res_fvg["entered"] and res_fvg["r_res"] is not None:
            res_fvg["trend_aligned"] = _is_trend_aligned(bt_candles_eval, f["created_index"], f["direction"])
            fvg_trades.append(res_fvg)

        if f["is_inverted"] and f["inverted_index"] is not None and f["ifvg_direction"]:
            ifvg_atr = _local_atr(bt_candles_eval, f["inverted_index"], window=14)
            res_ifvg = _simulate_zone_trade(bt_candles_eval, f["inverted_index"], f["ifvg_direction"], f["top"], f["bottom"], ifvg_atr)
            if res_ifvg["entered"] and res_ifvg["r_res"] is not None:
                res_ifvg["trend_aligned"] = _is_trend_aligned(bt_candles_eval, f["inverted_index"], f["ifvg_direction"])
                ifvg_trades.append(res_ifvg)

    all_trades = fvg_trades + ifvg_trades
    total_samples = len(all_trades)
    has_backtest = total_samples > 0

    all_wins_15 = sum(1 for t in all_trades if t["win_15"])
    all_wins_20 = sum(1 for t in all_trades if t["win_20"])
    fvg_wins_15 = sum(1 for t in fvg_trades if t["win_15"])
    ifvg_wins_15 = sum(1 for t in ifvg_trades if t["win_15"])

    trend_trades = [t for t in all_trades if t.get("trend_aligned")]
    trend_filtered_samples = len(trend_trades)
    trend_filtered_wins_15 = sum(1 for t in trend_trades if t["win_15"])
    trend_filtered_wr_15 = round(trend_filtered_wins_15 / trend_filtered_samples * 100.0, 1) if trend_filtered_samples > 0 else None
    trend_filtered_expectancy_r = round(float(np.mean([t["r_res"] for t in trend_trades])), 2) if trend_filtered_samples > 0 else None

    overall_wr_15 = round(all_wins_15 / total_samples * 100.0, 1) if total_samples > 0 else None
    overall_wr_20 = round(all_wins_20 / total_samples * 100.0, 1) if total_samples > 0 else None
    fvg_wr_15 = round(fvg_wins_15 / len(fvg_trades) * 100.0, 1) if fvg_trades else None
    ifvg_wr_15 = round(ifvg_wins_15 / len(ifvg_trades) * 100.0, 1) if ifvg_trades else None
    expectancy_r = round(float(np.mean([t["r_res"] for t in all_trades])), 2) if total_samples > 0 else None

    # 用于计划预估的贝叶斯收缩胜率（避免小样本过拟合，0 样本时诚实返回 None）
    shrunk_overall_wr = _shrink_win_rate(all_wins_15, total_samples, prior_wr=50.0, prior_k=6.0)
    shrunk_fvg_wr = _shrink_win_rate(fvg_wins_15, len(fvg_trades), prior_wr=50.0, prior_k=6.0) or shrunk_overall_wr
    shrunk_ifvg_wr = _shrink_win_rate(ifvg_wins_15, len(ifvg_trades), prior_wr=50.0, prior_k=6.0) or shrunk_overall_wr

    # 2. 计算多头 / 空头 / 震荡得分（严格无倒置归一化）
    active_fvgs = [f for f in fvgs if not f["is_inverted"] and not f["mitigated"]]
    active_ifvgs = [f for f in fvgs if f["is_inverted"] and not f["ifvg_mitigated"] and not f.get("ifvg_invalidated")]
    active_obs = [ob for ob in order_blocks if not ob.get("invalidated")]

    bull_score = 25.0
    bear_score = 25.0
    range_score = 20.0
    confluence_reasons = []

    if analyzer.current_trend == "BULLISH":
        bull_score += 20.0
        bear_score -= 6.0
        confluence_reasons.append("主趋势结构 (Market Structure) 处于多头排列 (BULLISH)")
    elif analyzer.current_trend == "BEARISH":
        bear_score += 20.0
        bull_score -= 6.0
        confluence_reasons.append("主趋势结构 (Market Structure) 处于空头排列 (BEARISH)")
    else:
        range_score += 24.0
        confluence_reasons.append("当前市场结构处于中性震荡过渡期 (NEUTRAL)")

    if htf_context and htf_context.get("trend"):
        htf_tf = htf_context["interval"].upper()
        htf_tr = htf_context["trend"]
        if htf_tr == "BULLISH":
            bull_score += 14.0
            bear_score -= 4.0
            confluence_reasons.append(f"高周期 {htf_tf} 趋势同处多头 (MTF 共振看涨)")
        elif htf_tr == "BEARISH":
            bear_score += 14.0
            bull_score -= 4.0
            confluence_reasons.append(f"高周期 {htf_tf} 趋势同处空头 (MTF 共振看跌)")
        else:
            range_score += 8.0
            confluence_reasons.append(f"高周期 {htf_tf} 处于震荡中性 (MTF 宜控仓)")

    if structures:
        last_st = structures[-1]
        if last_st["direction"] == "BULLISH":
            bull_score += 12.0 if last_st["type"] == "CHoCH" else 8.0
            confluence_reasons.append(f"最近结构信号为看涨 {last_st['type']} (突破 ${last_st['broken_price']:.2f})")
        else:
            bear_score += 12.0 if last_st["type"] == "CHoCH" else 8.0
            confluence_reasons.append(f"最近结构信号为看跌 {last_st['type']} (跌破 ${last_st['broken_price']:.2f})")

    # 近期流动性扫荡 (Sweep) 确认（近 15 根 K 线内）
    recent_sweeps = [sw for sw in sweeps if sw["index"] >= max(0, len(candles) - 15)]
    if recent_sweeps:
        last_sw = recent_sweeps[-1]
        if last_sw["direction"] == "BULLISH":
            bull_score += 8.0
            confluence_reasons.append(f"近期向下扫荡 {last_sw['kind']} (${last_sw['swept_price']:.2f}) 后收回，形成看涨猎杀确认")
        else:
            bear_score += 8.0
            confluence_reasons.append(f"近期向上扫荡 {last_sw['kind']} (${last_sw['swept_price']:.2f}) 后收回，形成看跌猎杀确认")

    # 溢价/折价区位置提示
    if dr:
        if dr["zone"] == "DISCOUNT":
            confluence_reasons.append(f"现价位于波段折价区 (Discount {dr['price_pct']}%)，低吸赔率占优")
        elif dr["zone"] == "PREMIUM":
            confluence_reasons.append(f"现价位于波段溢价区 (Premium {dr['price_pct']}%)，追多赔率偏低")
        else:
            range_score += 8.0

    bull_fvgs = [f for f in active_fvgs if f["direction"] == "BULLISH"]
    bear_fvgs = [f for f in active_fvgs if f["direction"] == "BEARISH"]
    bull_ifvgs = [f for f in active_ifvgs if f["ifvg_direction"] == "BULLISH"]
    bear_ifvgs = [f for f in active_ifvgs if f["ifvg_direction"] == "BEARISH"]
    bull_obs = [ob for ob in active_obs if ob["direction"] == "BULLISH"]
    bear_obs = [ob for ob in active_obs if ob["direction"] == "BEARISH"]

    # 封顶计分，避免历史遗留的大量未回补缺口淹没当前最新 CHoCH / 趋势信号
    bull_fvg_pts = min(12.0, sum(3.5 if f.get("is_strong") else 2.0 for f in bull_fvgs))
    bear_fvg_pts = min(12.0, sum(3.5 if f.get("is_strong") else 2.0 for f in bear_fvgs))
    bull_ifvg_pts = min(12.0, len(bull_ifvgs) * 3.5)
    bear_ifvg_pts = min(12.0, len(bear_ifvgs) * 3.5)
    bull_ob_pts = min(6.0, len(bull_obs) * 2.0)
    bear_ob_pts = min(6.0, len(bear_obs) * 2.0)
    bull_score += bull_fvg_pts + bull_ifvg_pts + bull_ob_pts
    bear_score += bear_fvg_pts + bear_ifvg_pts + bear_ob_pts

    bull_prob, bear_prob, range_prob = _normalize_probs(bull_score, bear_score, range_score)

    is_range_regime = (
        analyzer.current_trend == "NEUTRAL"
        or range_prob >= max(bull_prob, bear_prob)
        or abs(bull_prob - bear_prob) < 8
    )
    market_bias = "RANGE" if is_range_regime else ("BULLISH" if bull_prob > bear_prob else "BEARISH")
    primary_bias = "LONG" if bull_prob >= bear_prob else "SHORT"

    # 3. 未猎杀流动性池 (Swing High/Low + EQH/EQL)
    unbroken_highs = sorted([s["price"] for s in swings if s["type"] == "HIGH" and not s["broken"] and s["price"] > latest_close])
    unbroken_lows = sorted([s["price"] for s in swings if s["type"] == "LOW" and not s["broken"] and s["price"] < latest_close], reverse=True)
    eqh_above = sorted([lv["price"] for lv in liquidity_levels if lv["kind"] == "EQH" and not lv["swept"] and lv["price"] > latest_close])
    eql_below = sorted([lv["price"] for lv in liquidity_levels if lv["kind"] == "EQL" and not lv["swept"] and lv["price"] < latest_close], reverse=True)

    plans = []

    def _build_plan_card(
        plan_id: str,
        tag: str,
        side: str,
        title: str,
        setup_source: str,
        entry_low: float,
        entry_high: float,
        est_wr: Optional[float],
        prob_weight: int,
        trigger_cond: str,
        reasons: list,
        ob_confluence: bool = False,
        is_strong_zone: bool = False,
    ) -> dict:
        e_low = min(entry_low, entry_high)
        e_high = max(entry_low, entry_high)
        e_opt = (e_low + e_high) / 2.0

        # 结构化止损：至少预留 1.0*ATR 缓冲，并锚定入场区外最近未破 Swing Low/High（过远则回退 1.0*ATR）
        atr_sl_pad = max((e_high - e_low) * 0.55, atr * 1.0)
        if side == "LONG":
            default_sl = e_low - atr_sl_pad
            struct_lows = [p for p in unbroken_lows if p < e_low and (e_low - p) <= atr * 2.2]
            if struct_lows:
                sl = min(default_sl, struct_lows[0] - atr * 0.20)
                if (e_opt - sl) > atr * 2.8:
                    sl = default_sl
            else:
                sl = default_sl
            risk_per_share = max(e_opt - sl, atr * 0.35, 0.05)
            tp1 = e_opt + risk_per_share * 1.5
            liq_highs = sorted(set(unbroken_highs + eqh_above))
            tp2_cand = next((h for h in liq_highs if h > e_opt + risk_per_share * 1.8), None)
            tp2 = tp2_cand if tp2_cand is not None else (e_opt + risk_per_share * 2.5)
            tp3_cand = next((h for h in liq_highs if h > tp2 + risk_per_share * 0.25), None)
            tp3 = tp3_cand if tp3_cand is not None else max(tp2 + risk_per_share, e_opt + risk_per_share * 3.5)
        else:
            default_sl = e_high + atr_sl_pad
            struct_highs = [p for p in unbroken_highs if p > e_high and (p - e_high) <= atr * 2.2]
            if struct_highs:
                sl = max(default_sl, struct_highs[0] + atr * 0.20)
                if (sl - e_opt) > atr * 2.8:
                    sl = default_sl
            else:
                sl = default_sl
            risk_per_share = max(sl - e_opt, atr * 0.35, 0.05)
            tp1 = e_opt - risk_per_share * 1.5
            liq_lows = sorted(set(unbroken_lows + eql_below), reverse=True)
            tp2_cand = next((l for l in liq_lows if l < e_opt - risk_per_share * 1.8), None)
            tp2 = tp2_cand if tp2_cand is not None else (e_opt - risk_per_share * 2.5)
            tp3_cand = next((l for l in liq_lows if l < tp2 - risk_per_share * 0.25), None)
            tp3 = tp3_cand if tp3_cand is not None else min(tp2 - risk_per_share, e_opt - risk_per_share * 3.5)

        rr_ratio = round(abs(tp2 - e_opt) / max(risk_per_share, 1e-4), 1)
        risk_pct = round(risk_per_share / max(e_opt, 1e-4) * 100.0, 2)
        # 固定 1.2% 账户风险测算仓位，震荡市再保守打 7 折，单股上限 25%
        risk_budget_pct = 0.85 if is_range_regime else 1.2
        suggested_pos_pct = min(25, max(3, int(round(risk_budget_pct / max(risk_pct, 0.25) * 100.0))))

        # 温和共振加减分（仅当有真实历史回测基线时生效，绝不凭空造胜率）
        adj_wr = None
        if est_wr is not None:
            bonus = (2.0 if ob_confluence else 0.0) + (1.5 if is_strong_zone else 0.0)
            if htf_context and htf_context.get("trend"):
                if (side == "LONG" and htf_context["trend"] == "BULLISH") or (
                    side == "SHORT" and htf_context["trend"] == "BEARISH"
                ):
                    bonus += 1.5
                elif (side == "LONG" and htf_context["trend"] == "BEARISH") or (
                    side == "SHORT" and htf_context["trend"] == "BULLISH"
                ):
                    bonus -= 2.5
            adj_wr = round(min(78.0, max(35.0, est_wr + bonus)), 1)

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
            "estimated_win_rate": adj_wr,
            "probability_weight": prob_weight,
            "trigger_condition": trigger_cond,
            "reasons": reasons,
            "ob_confluence": ob_confluence,
            "is_strong_zone": is_strong_zone,
        }

    if primary_bias == "LONG":
        # 严格优先选择位于现价附近或下方且未被深度击穿的看涨区间
        candidates = []
        for kind, zlist in (("iFVG", bull_ifvgs), ("FVG", bull_fvgs)):
            for z in zlist:
                if z["mid"] <= latest_close + atr * 0.35:
                    has_ob = any(_zones_overlap(z["bottom"], z["top"], ob["bottom"], ob["top"]) for ob in bull_obs)
                    dist = abs(latest_close - z["mid"])
                    score = dist - (atr * 0.6 if has_ob else 0.0) - (atr * 0.3 if z.get("is_strong") else 0.0)
                    candidates.append(dict(z, _kind=kind, _has_ob=has_ob, _sort_score=score))
        candidates.sort(key=lambda x: x["_sort_score"])

        a_ob = False
        a_strong = False
        if candidates:
            z1 = candidates[0]
            a_low, a_high = z1["bottom"], z1["top"]
            a_ob = bool(z1["_has_ob"])
            a_strong = bool(z1.get("is_strong"))
            ob_tag = " + OB 共振" if a_ob else ""
            strong_tag = " [强位移]" if a_strong else ""
            fill_pct = int(round(z1.get("fill_ratio", 0.0) * 100))
            a_src = f"看涨{'反转 ' if z1['_kind'] == 'iFVG' else ''}{z1['_kind']} #{z1['id']}{ob_tag}{strong_tag}"
            a_wr = shrunk_ifvg_wr if z1["_kind"] == "iFVG" else shrunk_fvg_wr
            a_reasons = list(confluence_reasons) + [
                f"回踩下方 {a_src} (${a_low:.2f} - ${a_high:.2f}，已回补 {fill_pct}%) 形成机构买盘共振"
            ]
        elif bull_obs and any(ob["mid"] <= latest_close + atr * 0.35 for ob in bull_obs):
            ob1 = sorted([ob for ob in bull_obs if ob["mid"] <= latest_close + atr * 0.35], key=lambda x: abs(latest_close - x["mid"]))[0]
            a_low, a_high = ob1["bottom"], ob1["top"]
            a_ob = True
            a_src = f"看涨订单块 OB #{ob1['id']} 需求区"
            a_wr = shrunk_overall_wr
            a_reasons = list(confluence_reasons) + [f"依托结构突破起点 OB #{ob1['id']} (${a_low:.2f} - ${a_high:.2f}) 承接"]
        elif dr:
            a_low, a_high = dr["bull_ote_low"], dr["bull_ote_high"]
            a_src = "波段 0.618-0.786 真实 OTE 折价区"
            a_wr = shrunk_overall_wr
            a_reasons = list(confluence_reasons) + [
                f"当前无未回补下方 FVG，等待回踩波段 [${dr['low']:.2f}-{dr['high']:.2f}] 的 0.618-0.786 OTE 折价区"
            ]
        else:
            a_low = latest_close - atr * 0.85
            a_high = latest_close - atr * 0.35
            a_src = "ATR 回调折价区间"
            a_wr = shrunk_overall_wr
            a_reasons = list(confluence_reasons) + ["等待价格回调至折价区企稳确认"]

        if eqh_above:
            a_reasons.append(f"上方 ${eqh_above[0]:.2f} 存在未扫荡等高点流动性池 (EQH)")
        elif unbroken_highs:
            a_reasons.append(f"上方 ${unbroken_highs[0]:.2f} 存在未猎杀买方流动性池 (BSL)")

        plan_a = _build_plan_card(
            plan_id="plan_a",
            tag="Plan A · 震荡轻仓低吸" if is_range_regime else "Plan A · 主推高胜率",
            side="LONG",
            title="区间折价低吸做多 (Range Long)" if is_range_regime else "顺势回踩低吸做多 (Primary Long)",
            setup_source=a_src,
            entry_low=a_low,
            entry_high=a_high,
            est_wr=a_wr,
            prob_weight=bull_prob,
            trigger_cond=f"价格回落至 ${min(a_low, a_high):.2f}-${max(a_low, a_high):.2f} 出现下影线止跌或小周期 CHoCH 确认后入场。",
            reasons=a_reasons,
            ob_confluence=a_ob,
            is_strong_zone=a_strong,
        )
        plans.append(plan_a)

        deeper_zones = [z for z in candidates[1:] if z["top"] < plan_a["entry_low"]]
        if deeper_zones:
            z2 = deeper_zones[0]
            b_low, b_high = z2["bottom"], z2["top"]
            b_src = f"深层看涨 {z2['_kind']} #{z2['id']}{' + OB' if z2['_has_ob'] else ''} 机构需求区"
            b_wr = shrunk_ifvg_wr if z2["_kind"] == "iFVG" else shrunk_fvg_wr
            b_ob = bool(z2["_has_ob"])
            b_reasons = [
                f"若 Plan A 浅回调未能守住，下方 {b_src} (${b_low:.2f}-${b_high:.2f}) 为第二道强防守",
                "深折价区 (Deep Discount) 入场具备更优盈亏比空间",
            ]
        elif eql_below or unbroken_lows:
            ssl_p = eql_below[0] if eql_below else unbroken_lows[0]
            ssl_name = "EQL 等低点" if eql_below else "SSL 卖方流动性池"
            b_low, b_high = ssl_p - atr * 0.25, ssl_p + atr * 0.20
            b_src = f"{ssl_name} (${ssl_p:.2f}) 假跌破回收"
            b_wr = shrunk_overall_wr
            b_ob = False
            b_reasons = [
                f"机构常先向下扫荡 ${ssl_p:.2f} 处多头止损盘 (Liquidity Sweep) 后再拉升",
                "等待刺穿前低后实体迅速收回至前低上方时右侧切入",
            ]
        else:
            b_low, b_high = plan_a["stop_loss"] - atr * 0.65, plan_a["stop_loss"] - atr * 0.15
            b_src = "极端折价区 (深度需求带)"
            b_wr = shrunk_overall_wr - 3.0 if shrunk_overall_wr is not None else None
            b_ob = False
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
            prob_weight=max(12, range_prob),
            trigger_cond=f"若加速下探扫掉浅层多单止损，关注 ${min(b_low, b_high):.2f}-${max(b_low, b_high):.2f} 缩量止跌承接。",
            reasons=b_reasons,
            ob_confluence=b_ob,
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
            est_wr=max(35.0, shrunk_overall_wr - 3.5) if shrunk_overall_wr is not None else None,
            prob_weight=bear_prob,
            trigger_cond=f"当 K 线实体收盘有效跌破 ${plan_a['stop_loss']:.2f}，原多头计划作废，反抽该破位区转空。",
            reasons=[
                f"实体跌破关键防守位 ${plan_a['stop_loss']:.2f} 意味着多头结构被破坏 (CHoCH)",
                "原支撑区发生角色互换 (S/R Flip) 转化为看跌 iFVG 阻力",
            ],
        )
        plans.append(plan_c)

    else:
        candidates = []
        for kind, zlist in (("iFVG", bear_ifvgs), ("FVG", bear_fvgs)):
            for z in zlist:
                if z["mid"] >= latest_close - atr * 0.35:
                    has_ob = any(_zones_overlap(z["bottom"], z["top"], ob["bottom"], ob["top"]) for ob in bear_obs)
                    dist = abs(z["mid"] - latest_close)
                    score = dist - (atr * 0.6 if has_ob else 0.0) - (atr * 0.3 if z.get("is_strong") else 0.0)
                    candidates.append(dict(z, _kind=kind, _has_ob=has_ob, _sort_score=score))
        candidates.sort(key=lambda x: x["_sort_score"])

        a_ob = False
        a_strong = False
        if candidates:
            z1 = candidates[0]
            a_low, a_high = z1["bottom"], z1["top"]
            a_ob = bool(z1["_has_ob"])
            a_strong = bool(z1.get("is_strong"))
            ob_tag = " + OB 共振" if a_ob else ""
            strong_tag = " [强位移]" if a_strong else ""
            fill_pct = int(round(z1.get("fill_ratio", 0.0) * 100))
            a_src = f"看跌{'反转 ' if z1['_kind'] == 'iFVG' else ''}{z1['_kind']} #{z1['id']}{ob_tag}{strong_tag}"
            a_wr = shrunk_ifvg_wr if z1["_kind"] == "iFVG" else shrunk_fvg_wr
            a_reasons = list(confluence_reasons) + [
                f"反弹测试上方 {a_src} (${a_low:.2f} - ${a_high:.2f}，已回补 {fill_pct}%) 形成机构抛压共振"
            ]
        elif bear_obs and any(ob["mid"] >= latest_close - atr * 0.35 for ob in bear_obs):
            ob1 = sorted([ob for ob in bear_obs if ob["mid"] >= latest_close - atr * 0.35], key=lambda x: abs(x["mid"] - latest_close))[0]
            a_low, a_high = ob1["bottom"], ob1["top"]
            a_ob = True
            a_src = f"看跌订单块 OB #{ob1['id']} 供给区"
            a_wr = shrunk_overall_wr
            a_reasons = list(confluence_reasons) + [f"依托结构跌破起点 OB #{ob1['id']} (${a_low:.2f} - ${a_high:.2f}) 压制"]
        elif dr:
            a_low, a_high = dr["bear_ote_low"], dr["bear_ote_high"]
            a_src = "波段 0.618-0.786 真实 OTE 溢价区"
            a_wr = shrunk_overall_wr
            a_reasons = list(confluence_reasons) + [
                f"当前无未回补上方 FVG，等待反弹至波段 [${dr['low']:.2f}-{dr['high']:.2f}] 的 0.618-0.786 OTE 溢价区"
            ]
        else:
            a_low = latest_close + atr * 0.35
            a_high = latest_close + atr * 0.85
            a_src = "ATR 反弹溢价阻力区"
            a_wr = shrunk_overall_wr
            a_reasons = list(confluence_reasons) + ["等待价格反弹至溢价区受阻确认"]

        if eql_below:
            a_reasons.append(f"下方 ${eql_below[0]:.2f} 存在未扫荡等低点流动性池 (EQL)")
        elif unbroken_lows:
            a_reasons.append(f"下方 ${unbroken_lows[0]:.2f} 存在未猎杀卖方流动性池 (SSL)")

        plan_a = _build_plan_card(
            plan_id="plan_a",
            tag="Plan A · 震荡轻仓高空" if is_range_regime else "Plan A · 主推高胜率",
            side="SHORT",
            title="区间溢价阻击做空 (Range Short)" if is_range_regime else "顺势反弹阻击做空 (Primary Short)",
            setup_source=a_src,
            entry_low=a_low,
            entry_high=a_high,
            est_wr=a_wr,
            prob_weight=bear_prob,
            trigger_cond=f"价格反弹进入 ${min(a_low, a_high):.2f}-${max(a_low, a_high):.2f} 出现长上影线受阻或小周期 CHoCH 确认后做空。",
            reasons=a_reasons,
            ob_confluence=a_ob,
            is_strong_zone=a_strong,
        )
        plans.append(plan_a)

        higher_zones = [z for z in candidates[1:] if z["bottom"] > plan_a["entry_high"]]
        if higher_zones:
            z2 = higher_zones[0]
            b_low, b_high = z2["bottom"], z2["top"]
            b_src = f"深层看跌 {z2['_kind']} #{z2['id']}{' + OB' if z2['_has_ob'] else ''} 机构供给区"
            b_wr = shrunk_ifvg_wr if z2["_kind"] == "iFVG" else shrunk_fvg_wr
            b_ob = bool(z2["_has_ob"])
            b_reasons = [
                f"若短线轧空突破 Plan A 区域，上方 {b_src} (${b_low:.2f}-${b_high:.2f}) 为第二道核心供给带",
                "高溢价区 (Deep Premium) 放空具备更高盈亏比与安全边际",
            ]
        elif eqh_above or unbroken_highs:
            bsl_p = eqh_above[0] if eqh_above else unbroken_highs[0]
            bsl_name = "EQH 等高点" if eqh_above else "BSL 买方流动性池"
            b_low, b_high = bsl_p - atr * 0.20, bsl_p + atr * 0.25
            b_src = f"{bsl_name} (${bsl_p:.2f}) 假突破猎杀"
            b_wr = shrunk_overall_wr
            b_ob = False
            b_reasons = [
                f"机构常先向上扫荡 ${bsl_p:.2f} 处空头止损盘 (BSL Sweep) 获取流动性后再下跌",
                "等待刺破前高后实体迅速跌回前高下方时右侧顺势做空",
            ]
        else:
            b_low, b_high = plan_a["stop_loss"] + atr * 0.15, plan_a["stop_loss"] + atr * 0.65
            b_src = "极端溢价区 (深度供给带)"
            b_wr = shrunk_overall_wr - 3.0 if shrunk_overall_wr is not None else None
            b_ob = False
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
            prob_weight=max(12, range_prob),
            trigger_cond=f"若价格向上扫掉浅层空单止损，关注 ${min(b_low, b_high):.2f}-${max(b_low, b_high):.2f} 滞涨受阻信号。",
            reasons=b_reasons,
            ob_confluence=b_ob,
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
            est_wr=max(35.0, shrunk_overall_wr - 3.5) if shrunk_overall_wr is not None else None,
            prob_weight=bull_prob,
            trigger_cond=f"当 K 线实体收盘强势站稳 ${plan_a['stop_loss']:.2f} 上方，空头结构被破坏，回踩该位置转多。",
            reasons=[
                f"实体突破关键防守位 ${plan_a['stop_loss']:.2f} 触发看涨结构转变 (CHoCH)",
                "原阻力带发生角色互换 (S/R Flip) 转化为看涨 iFVG 支撑",
            ],
        )
        plans.append(plan_c)

    # 每套计划按自身 TP1/TP2/TP3 与止损倍数回测同类历史结构，并附加状态机所需有效期信息
    for plan in plans:
        plan_bt = _evaluate_plan_history(plan, bt_fvgs_eval, bt_candles_eval)
        plan["plan_backtest"] = plan_bt
        plan["estimated_win_rate"] = plan_bt["win_rate_tp1"]
        plan["estimated_win_rate_adj"] = plan_bt["win_rate_tp1_adj"]
    _attach_plan_states(plans, latest_close, interval)

    return {
        "market_bias": market_bias,
        "is_range_regime": is_range_regime,
        "probabilities": {
            "bullish": bull_prob,
            "bearish": bear_prob,
            "range": range_prob,
        },
        "backtest": {
            "has_backtest": has_backtest,
            "total_samples": total_samples,
            "fvg_samples": len(fvg_trades),
            "ifvg_samples": len(ifvg_trades),
            "overall_wr_15": overall_wr_15,
            "overall_wr_20": overall_wr_20,
            "fvg_wr_15": fvg_wr_15,
            "ifvg_wr_15": ifvg_wr_15,
            "expectancy_r": expectancy_r,
            "trend_filtered_samples": trend_filtered_samples,
            "trend_filtered_wr_15": trend_filtered_wr_15,
            "trend_filtered_expectancy_r": trend_filtered_expectancy_r,
            "backtest_extended": backtest_extended,
            "backtest_bars": len(bt_candles_eval),
            "backtest_start": str(bt_candles_eval[0].get("time", ""))[:10] if bt_candles_eval else "",
            "backtest_end": str(bt_candles_eval[-1].get("time", ""))[:10] if bt_candles_eval else "",
            "atr_sl_mult": 0.9,
            "cost_r": 0.05,
            "max_hold_bars": 40,
        },
        "dealing_range": dr,
        "htf_context": htf_context,
        "primary_plan": plans[0],
        "plans": plans,
    }


def compute_direction_indicators(df_ohlc, smc_trend: str = "NEUTRAL", fvgs: Optional[list] = None) -> dict:
    """计算 EMA 均线排列、MACD、RSI(14)、ADX(14)/±DI、ROC(10)、ATR(14) 波动率及量价位置诊断，辅助判断交易方向"""
    import pandas as pd

    if df_ohlc is None or len(df_ohlc) < 20:
        return {}

    closes = df_ohlc["close"].astype(float).reset_index(drop=True)
    opens = df_ohlc["open"].astype(float).reset_index(drop=True) if "open" in df_ohlc.columns else closes
    highs = df_ohlc["high"].astype(float).reset_index(drop=True)
    lows = df_ohlc["low"].astype(float).reset_index(drop=True)
    has_vol = "volume" in df_ohlc.columns
    vols = df_ohlc["volume"].astype(float).reset_index(drop=True) if has_vol else None

    price = float(closes.iloc[-1])

    # 1. EMA 趋势排列
    ema20 = float(closes.ewm(span=20, adjust=False).mean().iloc[-1])
    ema50 = float(closes.ewm(span=50, adjust=False).mean().iloc[-1]) if len(closes) >= 35 else ema20
    slow_span = 200 if len(closes) >= 160 else (100 if len(closes) >= 80 else 50)
    ema_slow = float(closes.ewm(span=slow_span, adjust=False).mean().iloc[-1])
    if price > ema20 > ema50:
        ema_dir, ema_label = "BULL", "多头排列"
    elif price < ema20 < ema50:
        ema_dir, ema_label = "BEAR", "空头排列"
    else:
        ema_dir, ema_label = "NEUTRAL", "均线纠缠"

    # 2. MACD (12, 26, 9)
    ema12 = closes.ewm(span=12, adjust=False).mean()
    ema26 = closes.ewm(span=26, adjust=False).mean()
    macd_line = ema12 - ema26
    signal_line = macd_line.ewm(span=9, adjust=False).mean()
    hist_line = macd_line - signal_line
    macd_val = float(macd_line.iloc[-1])
    sig_val = float(signal_line.iloc[-1])
    hist_val = float(hist_line.iloc[-1])
    prev_hist = float(hist_line.iloc[-2]) if len(hist_line) >= 2 else hist_val
    if hist_val > 0 and prev_hist <= 0:
        macd_dir, macd_label = "BULL", "刚金叉"
    elif hist_val < 0 and prev_hist >= 0:
        macd_dir, macd_label = "BEAR", "刚死叉"
    elif hist_val > 0:
        macd_dir, macd_label = "BULL", "多头扩" if hist_val >= prev_hist else "多头缩"
    else:
        macd_dir, macd_label = "BEAR", "空头扩" if hist_val <= prev_hist else "空头缩"

    # 3. RSI (14)
    delta = closes.diff()
    gain = delta.clip(lower=0.0).ewm(alpha=1.0 / 14.0, adjust=False).mean()
    loss = (-delta.clip(upper=0.0)).ewm(alpha=1.0 / 14.0, adjust=False).mean()
    last_loss = float(loss.iloc[-1])
    rsi_val = 100.0 if last_loss <= 1e-12 else (100.0 - 100.0 / (1.0 + float(gain.iloc[-1]) / last_loss))
    if rsi_val >= 70:
        rsi_dir, rsi_label = "NEUTRAL", "超买警惕"
    elif rsi_val <= 30:
        rsi_dir, rsi_label = "BULL", "超卖反弹"
    elif rsi_val >= 55:
        rsi_dir, rsi_label = "BULL", "偏强"
    elif rsi_val <= 45:
        rsi_dir, rsi_label = "BEAR", "偏弱"
    else:
        rsi_dir, rsi_label = "NEUTRAL", "中性"

    # 4. ADX (14) +DI / -DI & ATR (14)
    up_move = highs.diff()
    down_move = -lows.diff()
    plus_dm = up_move.where((up_move > down_move) & (up_move > 0), 0.0)
    minus_dm = down_move.where((down_move > up_move) & (down_move > 0), 0.0)
    prev_close = closes.shift(1)
    tr = pd.concat([(highs - lows), (highs - prev_close).abs(), (lows - prev_close).abs()], axis=1).max(axis=1)
    atr14_series = tr.ewm(alpha=1.0 / 14.0, adjust=False).mean()
    atr14 = atr14_series.replace(0, np.nan)
    atr_val = float(atr14_series.fillna(0.0).iloc[-1])
    atr_pct = (atr_val / price * 100.0) if price > 0 else 0.0
    if atr_pct >= 3.5:
        atr_label = "高波动"
    elif atr_pct >= 2.0:
        atr_label = "中高波动"
    else:
        atr_label = "常规波动"

    plus_di = 100.0 * (plus_dm.ewm(alpha=1.0 / 14.0, adjust=False).mean() / atr14)
    minus_di = 100.0 * (minus_dm.ewm(alpha=1.0 / 14.0, adjust=False).mean() / atr14)
    dx = (100.0 * (plus_di - minus_di).abs() / (plus_di + minus_di).replace(0, np.nan)).fillna(0.0)
    adx_val = float(dx.ewm(alpha=1.0 / 14.0, adjust=False).mean().iloc[-1])
    pdi_val = float(plus_di.fillna(0.0).iloc[-1])
    mdi_val = float(minus_di.fillna(0.0).iloc[-1])
    if adx_val < 20:
        adx_dir, adx_label = "NEUTRAL", "弱势震荡"
    elif pdi_val > mdi_val:
        adx_dir, adx_label = "BULL", "强多趋势" if adx_val >= 25 else "偏多启动"
    else:
        adx_dir, adx_label = "BEAR", "强空趋势" if adx_val >= 25 else "偏空启动"

    # 5. ROC (10) 动量变化率
    roc_lookback = min(10, len(closes) - 1)
    base_c = float(closes.iloc[-1 - roc_lookback])
    roc_val = ((price - base_c) / base_c * 100.0) if base_c > 0 else 0.0
    if roc_val >= 1.5:
        roc_dir, roc_label = "BULL", "上行动能"
    elif roc_val <= -1.5:
        roc_dir, roc_label = "BEAR", "下行动能"
    else:
        roc_dir, roc_label = "NEUTRAL", "动能平缓"

    # 6. 量比 (最新成交量 / 20 周期均量)
    vol_ratio = 1.0
    vol_label = "暂无量能"
    if vols is not None and len(vols) >= 5 and float(vols.tail(20).mean()) > 0:
        avg_vol = float(vols.iloc[:-1].tail(20).mean()) if len(vols) >= 6 else float(vols.tail(20).mean())
        vol_ratio = float(vols.iloc[-1]) / max(avg_vol, 1.0)
        if vol_ratio >= 1.5:
            vol_label = "放量异动"
        elif vol_ratio >= 1.1:
            vol_label = "温和放量"
        elif vol_ratio <= 0.7:
            vol_label = "缩量观望"
        else:
            vol_label = "量能平稳"

    # 7. 量价位置自动诊断（结合最新 K 线形态 + 量比 + 邻近活跃 FVG/iFVG）
    last_open = float(opens.iloc[-1])
    last_high = float(highs.iloc[-1])
    last_low = float(lows.iloc[-1])
    bar_range = max(last_high - last_low, 1e-6)
    upper_wick_ratio = (last_high - max(last_open, price)) / bar_range
    lower_wick_ratio = (min(last_open, price) - last_low) / bar_range
    is_bull_bar = price >= last_open
    near_tol = max(atr_val * 0.65, price * 0.008)

    near_res_zone = None
    near_sup_zone = None
    for z in (fvgs or []):
        is_inv = bool(z.get("is_inverted"))
        if is_inv:
            if z.get("ifvg_mitigated") or z.get("ifvg_invalidated"):
                continue
            z_dir = z.get("ifvg_direction")
            z_name = f"iFVG #{z.get('id')}"
        else:
            if z.get("mitigated"):
                continue
            z_dir = z.get("direction")
            z_name = f"FVG #{z.get('id')}"
        z_bot = float(z.get("bottom", 0.0))
        z_top = float(z.get("top", 0.0))
        if z_top <= 0 or z_bot <= 0:
            continue
        in_or_near = (z_bot - near_tol) <= price <= (z_top + near_tol)
        if not in_or_near:
            continue
        if z_dir == "BEARISH" and near_res_zone is None:
            near_res_zone = (z_name, z_bot, z_top)
        elif z_dir == "BULLISH" and near_sup_zone is None:
            near_sup_zone = (z_name, z_bot, z_top)

    if near_res_zone is not None:
        zn, zb, zt = near_res_zone
        if vol_ratio >= 1.25 and is_bull_bar and price > zt:
            vp_label, vp_level = "阻力区放量突破 · 动能偏强", "bull"
            vp_detail = f"放量 ({vol_ratio:.2f}x) 站上 {zn} (${zb:.2f}-${zt:.2f})，可留意回踩确认"
        elif vol_ratio >= 1.25 and (upper_wick_ratio >= 0.42 or not is_bull_bar):
            vp_label, vp_level = "阻力区放量滞涨 · 警惕派发", "bear"
            vp_detail = f"测试 {zn} (${zb:.2f}-${zt:.2f}) 放量 ({vol_ratio:.2f}x) 但受阻收阴/留上影"
        elif vol_ratio <= 0.8:
            vp_label, vp_level = "阻力区缩量上冲 · 防假突破", "warning"
            vp_detail = f"顶入 {zn} (${zb:.2f}-${zt:.2f}) 但量比仅 {vol_ratio:.2f}x，追高胜率偏低"
        else:
            vp_label, vp_level = "触及阻力区 · 观察放量方向", "warning"
            vp_detail = f"现价位于 {zn} (${zb:.2f}-${zt:.2f}) 压制带，等待明确表态"
    elif near_sup_zone is not None:
        zn, zb, zt = near_sup_zone
        if vol_ratio >= 1.25 and not is_bull_bar and price < zb:
            vp_label, vp_level = "支撑区放量跌破 · 防真破位", "bear"
            vp_detail = f"放量 ({vol_ratio:.2f}x) 击穿 {zn} (${zb:.2f}-${zt:.2f})，慎接飞刀"
        elif vol_ratio >= 1.25 and (lower_wick_ratio >= 0.38 or is_bull_bar):
            vp_label, vp_level = "支撑区放量承接 · 留意止跌", "bull"
            vp_detail = f"回踩 {zn} (${zb:.2f}-${zt:.2f}) 放量 ({vol_ratio:.2f}x) 有买盘护盘"
        elif vol_ratio <= 0.8:
            vp_label, vp_level = "支撑区缩量回踩 · 等止跌确认", "neutral"
            vp_detail = f"靠近 {zn} (${zb:.2f}-${zt:.2f}) 量能偏弱 ({vol_ratio:.2f}x)，抛压暂缓"
        else:
            vp_label, vp_level = "触及支撑区 · 留意企稳信号", "neutral"
            vp_detail = f"现价位于 {zn} (${zb:.2f}-${zt:.2f}) 支撑带，观察下影或小周期转多"
    elif vol_ratio >= 1.5 and is_bull_bar:
        vp_label, vp_level = "放量上涨 · 关注次日延续", "bull"
        vp_detail = f"当前量比 {vol_ratio:.2f}x 放量阳线，若非交割日则资金态度偏积极"
    elif vol_ratio >= 1.5 and not is_bull_bar:
        vp_label, vp_level = "放量下跌 · 警惕抛压延续", "bear"
        vp_detail = f"当前量比 {vol_ratio:.2f}x 放量阴线，短线空头主导，等待缩量企稳"
    elif vol_ratio <= 0.7:
        vp_label, vp_level = "缩量观望 · 等待资金表态", "neutral"
        vp_detail = f"当前量比仅 {vol_ratio:.2f}x，趋势推进动力不足，宜轻仓或观望"
    else:
        vp_label, vp_level = "量价中性 · 按关键位执行", "neutral"
        vp_detail = f"当前量比 {vol_ratio:.2f}x，无明显异动，耐心等待靠近 FVG/关键结构"

    smc_dir = "BULL" if smc_trend == "BULLISH" else ("BEAR" if smc_trend == "BEARISH" else "NEUTRAL")
    votes = [smc_dir, ema_dir, macd_dir, rsi_dir, adx_dir, roc_dir]
    bull_votes = sum(1 for v in votes if v == "BULL")
    bear_votes = sum(1 for v in votes if v == "BEAR")
    neutral_votes = sum(1 for v in votes if v == "NEUTRAL")
    net_score = int(round((bull_votes - bear_votes) / len(votes) * 100.0))

    if bull_votes >= 5:
        c_label, c_level = "强共振看多", "strong_bull"
    elif bull_votes >= 4 or net_score >= 33:
        c_label, c_level = "偏多共振", "bull"
    elif bear_votes >= 5:
        c_label, c_level = "强共振看空", "strong_bear"
    elif bear_votes >= 4 or net_score <= -33:
        c_label, c_level = "偏空共振", "bear"
    else:
        c_label, c_level = "多空分歧 · 观望", "neutral"

    # 量能闸门：缩量（量比 <= 0.7x）时降级强共振标签为琥珀色提醒，避免缩量虚涨/虚跌误导追单
    if vol_ratio <= 0.7:
        if c_level in ("strong_bull", "bull"):
            c_label = "偏多 · 缺量确认" if c_level == "strong_bull" else "弱多 · 缩量观望"
            c_level = "neutral"
        elif c_level in ("strong_bear", "bear"):
            c_label = "偏空 · 缺量确认" if c_level == "strong_bear" else "弱空 · 缩量观望"
            c_level = "neutral"

    return {
        "consensus": {
            "label": c_label,
            "level": c_level,
            "bull_votes": bull_votes,
            "bear_votes": bear_votes,
            "neutral_votes": neutral_votes,
            "total_votes": len(votes),
            "net_score": net_score,
        },
        "ema": {
            "ema20": round(ema20, 2),
            "ema50": round(ema50, 2),
            "ema_slow": round(ema_slow, 2),
            "slow_span": slow_span,
            "dir": ema_dir,
            "label": ema_label,
        },
        "macd": {
            "macd": round(macd_val, 3),
            "signal": round(sig_val, 3),
            "hist": round(hist_val, 3),
            "dir": macd_dir,
            "label": macd_label,
        },
        "rsi": {
            "value": round(rsi_val, 1),
            "dir": rsi_dir,
            "label": rsi_label,
        },
        "adx": {
            "value": round(adx_val, 1),
            "plus_di": round(pdi_val, 1),
            "minus_di": round(mdi_val, 1),
            "dir": adx_dir,
            "label": adx_label,
        },
        "roc": {
            "value": round(roc_val, 2),
            "dir": roc_dir,
            "label": roc_label,
        },
        "volume": {
            "ratio": round(vol_ratio, 2),
            "label": vol_label,
        },
        "atr": {
            "value": round(atr_val, 2),
            "pct": round(atr_pct, 2),
            "sl_min": round(atr_val * 1.0, 2),
            "sl_max": round(atr_val * 1.5, 2),
            "label": atr_label,
        },
        "vp_diagnosis": {
            "label": vp_label,
            "level": vp_level,
            "detail": vp_detail,
        },
    }


def run_smc_payload(symbol: str, interval: str, swing_length: int, min_fvg_pct: float) -> dict:
    """拉取行情、结合实时报价重算 SMC 分析，并序列化为前端 JSON 结构"""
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

    # 先拉取实时报价并合入最后一根 K 线，再运行 SMCAnalyzer，确保结构/FVG/Sweep 状态与最新价一致
    quote_session = get_us_market_session()
    quote_source = "K线收盘"
    quote_time = "--"
    rt_quote = None if is_mock else fetch_realtime_quote(symbol)
    if rt_quote and rt_quote.get("price", 0) > 0 and len(df_ohlc) > 0:
        rt_price = float(rt_quote["price"])
        col_map = {str(c).lower(): c for c in df_ohlc.columns}
        if "close" in col_map and "high" in col_map and "low" in col_map:
            last_idx = df_ohlc.index[-1]
            df_ohlc = df_ohlc.copy()
            df_ohlc.at[last_idx, col_map["close"]] = rt_price
            df_ohlc.at[last_idx, col_map["high"]] = max(float(df_ohlc.at[last_idx, col_map["high"]]), rt_price)
            df_ohlc.at[last_idx, col_map["low"]] = min(float(df_ohlc.at[last_idx, col_map["low"]]), rt_price)

    analyzer = SMCAnalyzer(df=df_ohlc, swing_length=swing_len, fvg_min_size_pct=fvg_threshold)
    analyzer.run_analysis()

    LAST_ANALYSIS_STATE["analyzer"] = analyzer
    LAST_ANALYSIS_STATE["symbol"] = symbol
    LAST_ANALYSIS_STATE["interval"] = interval
    LAST_ANALYSIS_STATE["data_label"] = data_label

    candles, swings, structures, fvgs, order_blocks, liquidity_levels, sweeps = serialize_smc_analysis(analyzer, interval)

    latest_close = candles[-1]["close"] if candles else 0.0
    prev_close = candles[-2]["close"] if len(candles) >= 2 else latest_close
    change_pct = ((latest_close - prev_close) / prev_close * 100.0) if prev_close else 0.0
    quote_time = candles[-1]["time"] if candles else "--"

    if rt_quote and rt_quote.get("price", 0) > 0:
        latest_close = rt_quote["price"]
        change_pct = rt_quote["change_pct"]
        quote_session = rt_quote["session"]
        quote_source = rt_quote["source"]
        quote_time = rt_quote["updated_at"]

    htf_context = None if is_mock else fetch_htf_context(symbol, interval, swing_len=swing_len)
    direction_indicators = compute_direction_indicators(analyzer.df, analyzer.current_trend, fvgs=fvgs)
    backtest_candles = None
    backtest_fvgs = None
    if not is_mock:
        try:
            extended_ctx = _get_extended_backtest_data(symbol, interval, swing_len, fvg_threshold)
            if extended_ctx:
                backtest_candles, backtest_fvgs = extended_ctx
        except Exception:
            # 拉取长历史失败时回退到当前图表窗口，不影响分析主流程
            backtest_candles, backtest_fvgs = None, None
    trading_plan = generate_trading_plan_and_stats(
        analyzer=analyzer,
        candles=candles,
        swings=swings,
        structures=structures,
        fvgs=fvgs,
        order_blocks=order_blocks,
        liquidity_levels=liquidity_levels,
        sweeps=sweeps,
        htf_context=htf_context,
        interval=interval,
        backtest_candles=backtest_candles,
        backtest_fvgs=backtest_fvgs,
    )

    if candles:
        LAST_ANALYSIS_STATE["latest_close"] = latest_close
        LAST_ANALYSIS_STATE["latest_high"] = candles[-1]["high"]
        LAST_ANALYSIS_STATE["latest_low"] = candles[-1]["low"]
        PAPER_ENGINE.update_market_tick(symbol, latest_close, latest_close, latest_close)

    return {
        "ok": True,
        "symbol": symbol,
        "interval": interval,
        "data_label": data_label,
        "is_mock": is_mock,
        "warning": error_msg,
        "current_trend": analyzer.current_trend,
        "htf_context": htf_context,
        "dealing_range": analyzer.dealing_range,
        "latest_close": latest_close,
        "change_pct": round(change_pct, 2),
        "quote_session": quote_session,
        "quote_source": quote_source,
        "quote_time": quote_time,
        "candles": candles,
        "swings": swings,
        "structures": structures,
        "fvgs": fvgs,
        "order_blocks": order_blocks,
        "liquidity_levels": liquidity_levels,
        "sweeps": sweeps,
        "trading_plan": trading_plan,
        "direction_indicators": direction_indicators,
        "paper_account": PAPER_ENGINE.get_summary(),
    }