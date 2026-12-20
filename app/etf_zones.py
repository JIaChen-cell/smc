import math
from datetime import datetime
from typing import Dict, List

import numpy as np
import pandas as pd

from app.config import SMCAnalyzer, fetch_us_stock_data


def _safe_float(val, default: float = 0.0) -> float:
    try:
        f = float(val)
        return f if math.isfinite(f) else default
    except (TypeError, ValueError):
        return default


def _compute_rsi(series: pd.Series, period: int = 14) -> float:
    if len(series) < period + 1:
        return 50.0
    delta = series.diff()
    gain = delta.clip(lower=0.0)
    loss = (-delta).clip(lower=0.0)
    avg_gain = gain.ewm(alpha=1.0 / period, adjust=False).mean()
    avg_loss = loss.ewm(alpha=1.0 / period, adjust=False).mean()
    last_loss = _safe_float(avg_loss.iloc[-1], 0.0)
    if last_loss <= 1e-9:
        return 100.0
    rs = _safe_float(avg_gain.iloc[-1], 0.0) / last_loss
    return round(100.0 - (100.0 / (1.0 + rs)), 1)


def _classify_zone(drawdown_pct: float, rsi: float) -> Dict[str, str]:
    """根据距52周高点回撤与 RSI(14) 给出当前所处的定投/波段买入区判定"""
    if drawdown_pct <= -15.0:
        return {
            "tier": "TIER_4",
            "label": "深度折价重仓区",
            "multiplier": "3.0x",
            "color": "rose",
            "summary": "回撤已超 15%，处于罕见深度折价带，可分批放大定投/波段买入权重。",
        }
    if drawdown_pct <= -10.0:
        return {
            "tier": "TIER_3",
            "label": "中度回调黄金区",
            "multiplier": "2.0x",
            "color": "amber",
            "summary": "回撤 10%–15%，常见于波段级洗盘，适合配合 MA120/MA200 与 FVG 支撑分批加仓。",
        }
    if drawdown_pct <= -5.0 or rsi <= 38.0:
        return {
            "tier": "TIER_2",
            "label": "轻度回调波段区",
            "multiplier": "1.5x",
            "color": "emerald",
            "summary": "进入 5%–10% 健康回撤或短线偏冷区间，适合波段低吸或小幅加倍定投。",
        }
    return {
        "tier": "TIER_1",
        "label": "常态定投区",
        "multiplier": "1.0x",
        "color": "sky",
        "summary": "价格接近 52 周高位，保持常规纪律定投即可，避免一次性追高重仓。",
    }


def analyze_single_etf(symbol: str) -> dict:
    """分析单只 ETF（如 QQQM / SPY）的最佳波段买入区与回撤加仓定投档位"""
    sym = symbol.strip().upper()
    df = fetch_us_stock_data(ticker=sym, period="1y", interval="1d")
    if df is None or df.empty or len(df) < 30:
        raise ValueError(f"{sym} 日线数据不足，无法计算买入区")

    close = df["close"].astype(float)
    high = df["high"].astype(float)
    low = df["low"].astype(float)

    latest_price = round(_safe_float(close.iloc[-1]), 2)
    prev_close = _safe_float(close.iloc[-2], latest_price)
    change_pct = round((latest_price - prev_close) / max(prev_close, 1e-6) * 100.0, 2)

    high_52w = round(_safe_float(high.max(), latest_price), 2)
    low_52w = round(_safe_float(low.min(), latest_price), 2)
    drawdown_pct = round((latest_price - high_52w) / max(high_52w, 1e-6) * 100.0, 2)

    ma20 = round(_safe_float(close.tail(20).mean(), latest_price), 2)
    ma50 = round(_safe_float(close.tail(50).mean(), latest_price), 2)
    ma120 = round(_safe_float(close.tail(120).mean(), latest_price), 2) if len(close) >= 120 else ma50
    ma200 = round(_safe_float(close.tail(200).mean(), latest_price), 2) if len(close) >= 200 else ma120
    rsi14 = _compute_rsi(close, 14)

    # 结合 SMC 引擎提取日线看涨支撑 FVG / iFVG 与 0.5 均衡位
    analyzer = SMCAnalyzer(df=df, swing_length=4, fvg_min_size_pct=0.002)
    analyzer.run_analysis()

    bull_supports = []
    for f in analyzer.fvgs:
        if (not f.is_inverted and not f.mitigated and f.direction == "BULLISH" and f.bottom <= latest_price * 1.01):
            bull_supports.append({
                "kind": "FVG",
                "id": int(f.id),
                "low": round(float(f.bottom), 2),
                "high": round(float(f.top), 2),
                "time": str(f.timestamp)[:10],
            })
        elif (f.is_inverted and not f.ifvg_mitigated and f.ifvg_direction == "BULLISH" and f.bottom <= latest_price * 1.01):
            bull_supports.append({
                "kind": "iFVG",
                "id": int(f.id),
                "low": round(float(f.bottom), 2),
                "high": round(float(f.top), 2),
                "time": str(f.inverted_timestamp)[:10] if f.inverted_timestamp else str(f.timestamp)[:10],
            })
    bull_supports.sort(key=lambda z: abs(latest_price - (z["low"] + z["high"]) / 2.0))

    bear_resistances = []
    for f in analyzer.fvgs:
        if (not f.is_inverted and not f.mitigated and f.direction == "BEARISH" and f.top >= latest_price * 0.99):
            bear_resistances.append({
                "kind": "FVG",
                "id": int(f.id),
                "low": round(float(f.bottom), 2),
                "high": round(float(f.top), 2),
                "time": str(f.timestamp)[:10],
            })
        elif (f.is_inverted and not f.ifvg_mitigated and f.ifvg_direction == "BEARISH" and f.top >= latest_price * 0.99):
            bear_resistances.append({
                "kind": "iFVG",
                "id": int(f.id),
                "low": round(float(f.bottom), 2),
                "high": round(float(f.top), 2),
                "time": str(f.inverted_timestamp)[:10] if f.inverted_timestamp else str(f.timestamp)[:10],
            })
    bear_resistances.sort(key=lambda z: abs(latest_price - (z["low"] + z["high"]) / 2.0))

    eq_price = round((high_52w + low_52w) / 2.0, 2)
    zone_info = _classify_zone(drawdown_pct, rsi14)
    ma50_diff_pct = round((latest_price - ma50) / max(ma50, 1e-6) * 100.0, 2)
    ma200_diff_pct = round((latest_price - ma200) / max(ma200, 1e-6) * 100.0, 2)
    is_overheated = rsi14 >= 68.0 or ma50_diff_pct >= 7.0

    # 波段减仓 / 止盈参考区（仅针对回调加仓的波段筹码，不建议轻易卖掉长线定投底仓）
    first_res = bear_resistances[0] if bear_resistances else None
    t1_low = round(first_res["low"], 2) if (first_res and first_res["low"] > latest_price) else round(max(ma20, ma50, latest_price * 1.02), 2)
    t1_high = round(first_res["high"], 2) if (first_res and first_res["high"] > t1_low) else round(max(t1_low * 1.015, high_52w * 0.95), 2)
    if t1_high > high_52w * 0.97:
        t1_low = round(min(t1_low, high_52w * 0.93), 2)
        t1_high = round(max(t1_low + 0.5, high_52w * 0.96), 2)

    trim_zones = [
        {
            "id": "TRIM_1",
            "name": "减仓档 1 · 均线/缺口阻力",
            "price_low": t1_low,
            "price_high": t1_high,
            "ratio": "减波段仓 25%",
            "note": (
                f"共振看跌 {first_res['kind']} #{first_res['id']}"
                if (first_res and first_res["low"] > latest_price)
                else f"参考 MA20 (${ma20:.2f}) / MA50 (${ma50:.2f}) 反弹阻力"
            ),
            "active": t1_low <= latest_price <= t1_high,
        },
        {
            "id": "TRIM_2",
            "name": "减仓档 2 · 前高供给区",
            "price_low": round(high_52w * 0.96, 2),
            "price_high": high_52w,
            "ratio": "减波段仓 35%",
            "note": "接近 52 周高点 (-4% 至 0%)，兑现回调加仓利润",
            "active": round(high_52w * 0.96, 2) <= latest_price <= high_52w,
        },
        {
            "id": "TRIM_3",
            "name": "减仓档 3 · 过热止盈警戒",
            "price_low": high_52w,
            "price_high": round(high_52w * 1.05, 2),
            "ratio": "波段仓落袋/留底仓",
            "note": "突破新高或 RSI(14) ≥ 68、偏离 MA50 ≥ +7% 时防追高回吐",
            "active": is_overheated or latest_price > high_52w,
        },
    ]

    # 四档定投 / 波段回撤买入区（以 52 周高点为锚）
    tiers = [
        {
            "id": "TIER_1",
            "name": "常态定投区",
            "drawdown_range": "0% 至 -5%",
            "price_low": round(high_52w * 0.95, 2),
            "price_high": high_52w,
            "multiplier": "1.0x",
            "note": "维持日常定投节奏，不额外追高",
            "active": zone_info["tier"] == "TIER_1",
        },
        {
            "id": "TIER_2",
            "name": "轻度回调波段区",
            "drawdown_range": "-5% 至 -10%",
            "price_low": round(high_52w * 0.90, 2),
            "price_high": round(high_52w * 0.95, 2),
            "multiplier": "1.5x",
            "note": f"关注 MA50 (${ma50:.2f}) 与浅层 FVG 承接",
            "active": zone_info["tier"] == "TIER_2",
        },
        {
            "id": "TIER_3",
            "name": "中度回调黄金区",
            "drawdown_range": "-10% 至 -15%",
            "price_low": round(high_52w * 0.85, 2),
            "price_high": round(high_52w * 0.90, 2),
            "multiplier": "2.0x",
            "note": f"关注 MA120 (${ma120:.2f}) / MA200 (${ma200:.2f}) 共振",
            "active": zone_info["tier"] == "TIER_3",
        },
        {
            "id": "TIER_4",
            "name": "深度折价重仓区",
            "drawdown_range": "≤ -15%",
            "price_low": round(high_52w * 0.75, 2),
            "price_high": round(high_52w * 0.85, 2),
            "multiplier": "3.0x",
            "note": "恐慌急杀或大级别回撤，适合分批加大投入",
            "active": zone_info["tier"] == "TIER_4",
        },
    ]

    return {
        "symbol": sym,
        "ok": True,
        "price": latest_price,
        "change_pct": change_pct,
        "high_52w": high_52w,
        "low_52w": low_52w,
        "eq_price": eq_price,
        "drawdown_pct": drawdown_pct,
        "rsi14": rsi14,
        "trend": analyzer.current_trend,
        "is_overheated": is_overheated,
        "ma": {
            "ma20": ma20,
            "ma50": ma50,
            "ma120": ma120,
            "ma200": ma200,
        },
        "ma_diff_pct": {
            "ma50": ma50_diff_pct,
            "ma200": ma200_diff_pct,
        },
        "current_zone": zone_info,
        "tiers": tiers,
        "trim_zones": trim_zones,
        "support_zones": bull_supports[:4],
        "resistance_zones": bear_resistances[:4],
    }


def analyze_etf_zones(symbols: List[str] = None) -> dict:
    """批量分析 QQQM / SPY 等宽基 ETF 的定投和波段买入区域"""
    target_symbols = [s.strip().upper() for s in (symbols or ["QQQM", "SPY"]) if s.strip()]
    if not target_symbols:
        target_symbols = ["QQQM", "SPY"]

    items = []
    for sym in target_symbols[:6]:
        try:
            items.append(analyze_single_etf(sym))
        except Exception as exc:
            items.append({"symbol": sym, "ok": False, "error": str(exc)})

    return {
        "ok": True,
        "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "items": items,
    }
