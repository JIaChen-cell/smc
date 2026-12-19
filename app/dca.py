import math
import threading
import time
from typing import Dict, List, Optional, Tuple

import numpy as np
import pandas as pd

try:
    import yfinance as yf
except ImportError:
    yf = None

from app.config import SMCAnalyzer

_HIST_CACHE_LOCK = threading.Lock()
_HIST_CACHE: Dict[str, Tuple[float, pd.DataFrame]] = {}
_HIST_CACHE_TTL = 180.0  # 3分钟缓存，避免频繁拉取历史日线

ETF_META = {
    "QQQM": {
        "name": "Invesco Nasdaq 100 ETF",
        "index_name": "纳斯达克 100 指数",
        "expense_ratio_pct": 0.15,
    },
    "SPY": {
        "name": "SPDR S&P 500 ETF Trust",
        "index_name": "标普 500 指数",
        "expense_ratio_pct": 0.0945,
    },
}


def _fetch_etf_history(symbol: str, force_refresh: bool = False) -> pd.DataFrame:
    """获取 ETF 过去 5 年复权日线数据，带内存缓存。"""
    sym = symbol.upper()
    now = time.time()
    if not force_refresh:
        with _HIST_CACHE_LOCK:
            cached = _HIST_CACHE.get(sym)
            if cached and (now - cached[0]) < _HIST_CACHE_TTL:
                return cached[1].copy()

    if yf is None:
        raise RuntimeError("未安装 yfinance，无法拉取 QQQM/SPY 历史数据")

    df = yf.Ticker(sym).history(period="5y", interval="1d", auto_adjust=True)
    if df is None or df.empty:
        raise RuntimeError(f"未能获取到 {sym} 的历史日线数据")

    df = df.dropna(subset=["Close"]).copy()
    with _HIST_CACHE_LOCK:
        _HIST_CACHE[sym] = (now, df)
    return df.copy()


def _calc_rsi(closes: pd.Series, period: int = 14) -> float:
    if len(closes) < period + 2:
        return 50.0
    delta = closes.diff()
    gain = delta.clip(lower=0.0)
    loss = (-delta).clip(lower=0.0)
    avg_gain = gain.ewm(alpha=1.0 / period, adjust=False).mean()
    avg_loss = loss.ewm(alpha=1.0 / period, adjust=False).mean()
    last_loss = float(avg_loss.iloc[-1])
    if last_loss <= 1e-12:
        return 100.0
    rs = float(avg_gain.iloc[-1]) / last_loss
    return round(100.0 - (100.0 / (1.0 + rs)), 1)


def _calc_max_drawdown(closes: pd.Series) -> float:
    if closes.empty:
        return 0.0
    running_max = closes.cummax()
    dd = (closes / running_max - 1.0) * 100.0
    return round(float(dd.min()), 2)


def _calc_cagr(closes: pd.Series, years: float) -> Optional[float]:
    bars = int(round(years * 252))
    if len(closes) < max(20, min(bars, len(closes))):
        return None
    if len(closes) <= bars:
        start_price = float(closes.iloc[0])
        actual_years = max(len(closes) / 252.0, 0.25)
    else:
        start_price = float(closes.iloc[-bars - 1])
        actual_years = years
    end_price = float(closes.iloc[-1])
    if start_price <= 0:
        return None
    cagr = ((end_price / start_price) ** (1.0 / actual_years) - 1.0) * 100.0
    return round(float(cagr), 2)


def _calc_atr(df: pd.DataFrame, period: int = 14) -> float:
    if len(df) < 2:
        return 1.0
    high = df["High"].astype(float)
    low = df["Low"].astype(float)
    prev_close = df["Close"].astype(float).shift(1)
    tr = pd.concat([(high - low), (high - prev_close).abs(), (low - prev_close).abs()], axis=1).max(axis=1)
    val = float(tr.tail(period).mean())
    return val if math.isfinite(val) and val > 0 else max(float(df["Close"].iloc[-1]) * 0.012, 0.5)


def _calc_bb_percent_b(closes: pd.Series, window: int = 20) -> float:
    if len(closes) < window:
        return 0.5
    tail = closes.tail(window)
    mid = float(tail.mean())
    std = float(tail.std())
    if std <= 1e-9:
        return 0.5
    upper = mid + 2.0 * std
    lower = mid - 2.0 * std
    return round((float(closes.iloc[-1]) - lower) / (upper - lower), 2)


def calc_order_fee(amount_usd: float, price: float, fee_mode: str = "usmart_sg") -> Dict[str, float]:
    """计算单笔买入预估费用与股数（默认支持 uSMART SG 标准账户费率规则）。"""
    if amount_usd <= 0 or price <= 0:
        return {
            "amount_usd": 0.0,
            "est_shares": 0.0,
            "platform_fee": 0.0,
            "settlement_fee": 0.0,
            "total_fee": 0.0,
            "net_amount_usd": 0.0,
            "fee_drag_pct": 0.0,
            "under_one_share": True,
        }

    est_shares = amount_usd / price
    if fee_mode == "zero":
        platform_fee = 0.0
        settlement_fee = 0.0
    else:
        if est_shares < 1.0:
            platform_fee = 1.00
        else:
            platform_fee = min(amount_usd * 0.01, max(1.88, est_shares * 0.009))
        settlement_fee = max(0.01, est_shares * 0.003)

    total_fee = round(platform_fee + settlement_fee, 4)
    net_amount = max(0.0, amount_usd - total_fee)
    actual_shares = net_amount / price
    fee_drag_pct = (total_fee / amount_usd) * 100.0 if amount_usd > 0 else 0.0

    return {
        "amount_usd": round(amount_usd, 2),
        "est_shares": round(actual_shares, 4),
        "platform_fee": round(platform_fee, 2),
        "settlement_fee": round(settlement_fee, 2),
        "total_fee": round(total_fee, 2),
        "net_amount_usd": round(net_amount, 2),
        "fee_drag_pct": round(fee_drag_pct, 2),
        "under_one_share": bool(est_shares < 1.0),
    }


def _build_swing_assessment(
    symbol: str,
    df: pd.DataFrame,
    price: float,
    dd_52w_pct: float,
    ma20: float,
    ma50: float,
    ma200: float,
    rsi14: float,
    high_52w: float,
) -> dict:
    """结合 SMC 1D 结构、FVG/iFVG、均线位置、RSI 与布林带 %B 评估当前是否适合做波段。"""
    closes = df["Close"].astype(float)
    atr14 = _calc_atr(df, 14)
    bb_pct_b = _calc_bb_percent_b(closes, 20)
    vs_ma20_pct = ((price - ma20) / ma20 * 100.0) if ma20 > 0 else 0.0
    vs_ma50_pct = ((price - ma50) / ma50 * 100.0) if ma50 > 0 else 0.0
    vs_ma200_pct = ((price - ma200) / ma200 * 100.0) if ma200 > 0 else 0.0
    death_cross = bool(ma50 < ma200)

    # 运行 SMCAnalyzer（复用近 252 个交易日，无额外网络请求）
    smc_df = df.tail(252).rename(columns={
        "Open": "open", "High": "high", "Low": "low", "Close": "close", "Volume": "volume"
    })
    smc_df = smc_df[[c for c in ("open", "high", "low", "close", "volume") if c in smc_df.columns]].copy()

    trend = "NEUTRAL"
    bull_supports = []
    bear_resists = []
    unbroken_lows: List[float] = []
    unbroken_highs: List[float] = []

    try:
        an = SMCAnalyzer(df=smc_df, swing_length=4, fvg_min_size_pct=0.002)
        an.run_analysis()
        trend = an.current_trend

        for f in an.fvgs:
            if not f.is_inverted and not f.mitigated:
                zone = {
                    "kind": "FVG",
                    "bottom": round(float(f.bottom), 2),
                    "top": round(float(f.top), 2),
                    "mid": round(float((f.top + f.bottom) / 2.0), 2),
                }
                if f.direction == "BULLISH" and zone["bottom"] <= price + atr14 * 0.6:
                    bull_supports.append(zone)
                elif f.direction == "BEARISH" and zone["top"] >= price - atr14 * 0.4:
                    bear_resists.append(zone)
            elif f.is_inverted and not f.ifvg_mitigated and f.ifvg_direction:
                zone = {
                    "kind": "iFVG",
                    "bottom": round(float(f.bottom), 2),
                    "top": round(float(f.top), 2),
                    "mid": round(float((f.top + f.bottom) / 2.0), 2),
                }
                if f.ifvg_direction == "BULLISH" and zone["bottom"] <= price + atr14 * 0.6:
                    bull_supports.append(zone)
                elif f.ifvg_direction == "BEARISH" and zone["top"] >= price - atr14 * 0.4:
                    bear_resists.append(zone)

        unbroken_highs = sorted([float(s.price) for s in an.swings if s.type == "HIGH" and not s.broken and float(s.price) > price])
        unbroken_lows = sorted([float(s.price) for s in an.swings if s.type == "LOW" and not s.broken and float(s.price) < price], reverse=True)
    except Exception:
        pass

    bull_supports.sort(key=lambda z: abs(price - z["mid"]))
    bear_resists.sort(key=lambda z: abs(z["mid"] - price))
    nearest_sup = bull_supports[0] if bull_supports else None
    nearest_res = bear_resists[0] if bear_resists else None

    # 1. 回撤安全垫分 (0-25)
    dd_abs = abs(min(0.0, dd_52w_pct))
    if dd_abs >= 20:
        s_dd = 25
    elif dd_abs >= 15:
        s_dd = 22
    elif dd_abs >= 10:
        s_dd = 17
    elif dd_abs >= 6:
        s_dd = 11
    else:
        s_dd = 5

    # 2. 均线位置分 (0-25)：回踩/低于 MA200 与 MA50 给更高波段赔率分
    s_ma = 12
    if vs_ma200_pct <= -4:
        s_ma += 8
    elif vs_ma200_pct < 0:
        s_ma += 4
    elif vs_ma200_pct > 8:
        s_ma -= 5

    if vs_ma50_pct <= -3:
        s_ma += 5
    elif vs_ma50_pct < 0:
        s_ma += 2
    elif vs_ma50_pct > 4:
        s_ma -= 4
    # 如果刚好卡在 MA50 与 MA200 下方紧贴压力（反弹未站稳），略扣分提示不追高
    if (-2.0 <= vs_ma200_pct < 0.0) or (-1.5 <= vs_ma50_pct < 0.0):
        s_ma -= 4
    s_ma = max(0, min(25, s_ma))

    # 3. 动能超卖分 (0-25)：RSI(14) + 布林带 %B
    if rsi14 <= 32:
        s_mom = 24
    elif rsi14 <= 42:
        s_mom = 19
    elif rsi14 <= 52:
        s_mom = 13
    elif rsi14 <= 62:
        s_mom = 9
    else:
        s_mom = 4

    if bb_pct_b <= 0.15:
        s_mom += 4
    elif bb_pct_b >= 0.85:
        s_mom -= 4
    s_mom = max(0, min(25, s_mom))

    # 4. SMC 结构支撑分 (0-25)
    s_smc = 10
    if trend == "BULLISH":
        s_smc += 5
    elif trend == "BEARISH":
        s_smc -= 2

    in_support_zone = False
    if nearest_sup:
        if nearest_sup["bottom"] <= price <= nearest_sup["top"]:
            s_smc += 10
            in_support_zone = True
        elif 0 < ((price - nearest_sup["top"]) / price * 100.0) <= 2.0:
            s_smc += 6
    s_smc = max(0, min(25, s_smc))

    total_score = int(round(s_dd + s_ma + s_mom + s_smc))

    if total_score >= 75:
        verdict = "适合波段低吸"
        verdict_level = "buy"
    elif total_score >= 55:
        verdict = "中性偏可试 · 宜轻仓"
        verdict_level = "mild"
    elif total_score >= 40:
        verdict = "不急追高 · 等回踩"
        verdict_level = "wait"
    else:
        verdict = "偏贵/受阻 · 暂缓做多"
        verdict_level = "avoid"

    # 构建波段执行价位：理想低吸区、止损位、TP1/TP2、右侧突破触发价
    if nearest_sup and nearest_sup["top"] <= price + atr14 * 0.35:
        entry_low = nearest_sup["bottom"]
        entry_high = nearest_sup["top"]
        entry_source = f"看涨 {nearest_sup['kind']} 支撑区"
    else:
        # 使用 MA20 或近期未破低点构建回踩低吸带
        anchor = ma20 if ma20 < price else (unbroken_lows[0] if unbroken_lows else price - atr14 * 1.2)
        entry_low = round(anchor - atr14 * 0.35, 2)
        entry_high = round(anchor + atr14 * 0.25, 2)
        entry_source = "MA20 / 均线回踩支撑带" if ma20 < price else "前低 / ATR 折价带"

    entry_mid = round((entry_low + entry_high) / 2.0, 2)
    in_entry_zone = bool(entry_low <= price <= entry_high)
    if in_entry_zone:
        dist_to_entry_pct = 0.0
    elif price > entry_high:
        dist_to_entry_pct = round((entry_high - price) / price * 100.0, 2)  # 负数表示需回调幅度
    else:
        dist_to_entry_pct = round((entry_low - price) / price * 100.0, 2)

    sl_candidate = entry_low - atr14 * 0.65
    if unbroken_lows and unbroken_lows[0] < entry_low and (entry_low - unbroken_lows[0]) <= atr14 * 1.8:
        sl_candidate = unbroken_lows[0] - atr14 * 0.25
    stop_loss = round(sl_candidate, 2)

    # 目标位：优先参考上方 MA200 / MA50 / 看跌 FVG / 未破高点
    res_candidates = sorted([
        p for p in [
            ma200 if ma200 > price * 1.005 else None,
            ma50 if ma50 > price * 1.005 else None,
            nearest_res["bottom"] if nearest_res and nearest_res["bottom"] > price * 1.005 else None,
            unbroken_highs[0] if unbroken_highs else None,
            high_52w if high_52w > price * 1.01 else None,
        ] if p is not None
    ])
    tp1 = round(res_candidates[0], 2) if res_candidates else round(entry_mid + (entry_mid - stop_loss) * 1.5, 2)
    tp2_cands = [p for p in res_candidates if p > tp1 * 1.015]
    tp2 = round(tp2_cands[0], 2) if tp2_cands else round(max(tp1 + atr14 * 1.5, entry_mid + (entry_mid - stop_loss) * 2.5), 2)

    # 右侧突破确认价（若现价低于 MA200 或 MA50 则提示需有效站稳其上方）
    above_mas = [m for m in (ma50, ma200) if m > price]
    breakout_price = round(max(above_mas) if above_mas else (unbroken_highs[0] if unbroken_highs else high_52w), 2)

    risk_cur = max(price - stop_loss, 0.01)
    risk_ent = max(entry_mid - stop_loss, 0.01)
    rr_current = round(max(0.0, tp2 - price) / risk_cur, 2)
    rr_entry = round(max(0.0, tp2 - entry_mid) / risk_ent, 2)

    reasons: List[str] = []
    if vs_ma50_pct < 0 and vs_ma200_pct < 0:
        reasons.append(f"现价仍位于 MA50 (${ma50:.2f}) 与 MA200 (${ma200:.2f}) 下方，上方均线阻力较密")
    elif vs_ma200_pct < 0:
        reasons.append(f"现价位于 MA200 (${ma200:.2f}) 下方 {abs(vs_ma200_pct):.1f}%，关注站稳确认")
    else:
        reasons.append(f"现价站稳 MA200 (${ma200:.2f}) 上方 +{vs_ma200_pct:.1f}%，中期结构偏多")

    if death_cross:
        reasons.append("MA50 已低于 MA200（偏弱均线排列），波段宜严控仓位与止损")

    if in_support_zone and nearest_sup:
        reasons.append(f"当前正处于日线看涨 {nearest_sup['kind']} 支撑区 (${nearest_sup['bottom']:.2f}-${nearest_sup['top']:.2f}) 内")
    elif price > entry_high:
        reasons.append(f"距理想低吸区 (${entry_low:.2f}-${entry_high:.2f}) 还需回调 {abs(dist_to_entry_pct):.1f}%，直接追高赔率偏低")

    if rr_current < 1.5 and rr_entry >= 1.8:
        reasons.append(f"现价直接进场盈亏比仅 1:{rr_current}，等回踩入场可提升至 1:{rr_entry}")
    elif rr_current >= 2.0:
        reasons.append(f"现价盈亏比约 1:{rr_current}（目标 TP2 ${tp2:.2f}），赔率较友好")

    return {
        "score": total_score,
        "verdict": verdict,
        "verdict_level": verdict_level,
        "breakdown": {
            "drawdown": s_dd,
            "ma_pos": s_ma,
            "momentum": s_mom,
            "smc": s_smc,
        },
        "smc_trend_1d": trend,
        "atr14": round(atr14, 2),
        "bb_pct_b": bb_pct_b,
        "death_cross": death_cross,
        "ma20": round(ma20, 2),
        "vs_ma20_pct": round(vs_ma20_pct, 2),
        "vs_ma50_pct": round(vs_ma50_pct, 2),
        "nearest_support": nearest_sup,
        "nearest_resistance": nearest_res,
        "plan": {
            "entry_source": entry_source,
            "entry_low": round(entry_low, 2),
            "entry_high": round(entry_high, 2),
            "entry_mid": entry_mid,
            "in_entry_zone": in_entry_zone,
            "dist_to_entry_pct": dist_to_entry_pct,
            "stop_loss": stop_loss,
            "tp1": tp1,
            "tp2": tp2,
            "breakout_price": breakout_price,
            "rr_current": rr_current,
            "rr_entry": rr_entry,
        },
        "reasons": reasons,
    }


def _build_etf_metrics(symbol: str, df: pd.DataFrame, alloc_usd: float, fee_mode: str) -> dict:
    closes = df["Close"].astype(float)
    price = float(closes.iloc[-1])
    prev_close = float(closes.iloc[-2]) if len(closes) >= 2 else price
    change_pct = ((price - prev_close) / prev_close * 100.0) if prev_close > 0 else 0.0
    as_of = df.index[-1].strftime("%Y-%m-%d")

    win_52w = closes.iloc[-252:] if len(closes) >= 252 else closes
    high_52w = float(win_52w.max())
    low_52w = float(win_52w.min())
    dd_52w_pct = ((price - high_52w) / high_52w * 100.0) if high_52w > 0 else 0.0

    high_5y = float(closes.max())
    dd_5y_pct = ((price - high_5y) / high_5y * 100.0) if high_5y > 0 else 0.0

    ma20 = float(closes.rolling(20).mean().iloc[-1]) if len(closes) >= 20 else price
    ma50 = float(closes.rolling(50).mean().iloc[-1]) if len(closes) >= 50 else price
    ma200 = float(closes.rolling(200).mean().iloc[-1]) if len(closes) >= 200 else price
    vs_ma200_pct = ((price - ma200) / ma200 * 100.0) if ma200 > 0 else 0.0
    rsi14 = _calc_rsi(closes, 14)

    rets_1y = win_52w.pct_change().dropna()
    vol_ann_pct = round(float(rets_1y.std() * math.sqrt(252) * 100.0), 2) if len(rets_1y) > 5 else 0.0
    ret_1y_pct = round(((price / float(win_52w.iloc[0])) - 1.0) * 100.0, 2) if len(win_52w) >= 2 else 0.0
    cagr_3y = _calc_cagr(closes, 3.0)
    cagr_5y = _calc_cagr(closes, 5.0)
    max_dd_5y = _calc_max_drawdown(closes)

    # 回撤分档加仓触发价位与建议倍速系数（相对 52 周高点）
    tier_multipliers = {10: 1.2, 15: 1.5, 20: 2.0, 25: 2.5}
    tiers = []
    for drop_pct in (10, 15, 20, 25):
        target = round(high_52w * (1.0 - drop_pct / 100.0), 2)
        dist = ((target - price) / price * 100.0) if price > 0 else 0.0
        mult = tier_multipliers[drop_pct]
        tiers.append({
            "label": f"-{drop_pct}%",
            "drop_pct": drop_pct,
            "multiplier": mult,
            "target_price": target,
            "dist_pct": round(dist, 2),
            "triggered": bool(price <= target),
            "suggested_amount_usd": round(alloc_usd * mult, 2),
        })

    if dd_52w_pct <= -25.0:
        current_multiplier = 2.5
    elif dd_52w_pct <= -20.0:
        current_multiplier = 2.0
    elif dd_52w_pct <= -15.0:
        current_multiplier = 1.5
    elif dd_52w_pct <= -10.0:
        current_multiplier = 1.2
    else:
        current_multiplier = 1.0
    suggested_buy_usd = round(alloc_usd * current_multiplier, 2)

    swing = _build_swing_assessment(
        symbol=symbol,
        df=df,
        price=price,
        dd_52w_pct=dd_52w_pct,
        ma20=ma20,
        ma50=ma50,
        ma200=ma200,
        rsi14=rsi14,
        high_52w=high_52w,
    )

    fee_info = calc_order_fee(alloc_usd, price, fee_mode=fee_mode)
    suggested_fee_info = calc_order_fee(suggested_buy_usd, price, fee_mode=fee_mode)
    sweet_spot_hint = None
    if fee_mode == "usmart_sg" and alloc_usd > 0:
        if suggested_buy_usd >= 400.0 and (suggested_buy_usd / price) >= 1.0:
            one_shot_fee = suggested_fee_info["total_fee"]
            two_split_fee = round(calc_order_fee(suggested_buy_usd / 2.0, price, fee_mode)["total_fee"] * 2.0, 2)
            if one_shot_fee <= two_split_fee:
                sweet_spot_hint = (
                    f"按当前 {current_multiplier:g}x 倍速单笔约 ${suggested_buy_usd:.0f}，"
                    f"直接一单买完费率 ${one_shot_fee:.2f} ({suggested_fee_info['fee_drag_pct']:.2f}%)，"
                    f"比拆两单 (${two_split_fee:.2f}) 更划算，无需拆单。"
                )
        if sweet_spot_hint is None and 1.0 <= (alloc_usd / price) <= 1.35:
            cap_usd = round(price * 0.99, 2)
            sweet_spot_hint = (
                f"当前单笔预计 {alloc_usd / price:.2f} 股（≥1股触发 $1.88 最低平台费）；"
                f"若控制在 ${cap_usd:.2f}（<1股）内，可锁定 $1.00 固定费率，省 $0.88/单。"
            )
        elif sweet_spot_hint is None and fee_info["fee_drag_pct"] > 0.8:
            sweet_spot_hint = (
                f"当前单笔费率损耗 {fee_info['fee_drag_pct']:.2f}% 偏高，"
                f"可考虑合并为更大单笔（<1股上限约 ${price * 0.95:.0f}）以压低损耗。"
            )

    meta = ETF_META.get(symbol, {"name": symbol, "index_name": symbol, "expense_ratio_pct": 0.0})
    return {
        "symbol": symbol,
        "name": meta["name"],
        "index_name": meta["index_name"],
        "expense_ratio_pct": meta["expense_ratio_pct"],
        "as_of": as_of,
        "price": round(price, 2),
        "change_pct": round(change_pct, 2),
        "high_52w": round(high_52w, 2),
        "low_52w": round(low_52w, 2),
        "dd_52w_pct": round(dd_52w_pct, 2),
        "high_5y": round(high_5y, 2),
        "dd_5y_pct": round(dd_5y_pct, 2),
        "ma20": round(ma20, 2),
        "ma50": round(ma50, 2),
        "ma200": round(ma200, 2),
        "vs_ma200_pct": round(vs_ma200_pct, 2),
        "rsi14": rsi14,
        "vol_ann_pct": vol_ann_pct,
        "ret_1y_pct": ret_1y_pct,
        "cagr_3y_pct": cagr_3y,
        "cagr_5y_pct": cagr_5y,
        "max_dd_5y_pct": max_dd_5y,
        "signal": swing["verdict"],
        "signal_level": swing["verdict_level"],
        "reasons": swing["reasons"],
        "swing": swing,
        "current_multiplier": current_multiplier,
        "suggested_buy_usd": suggested_buy_usd,
        "suggested_order_fee": suggested_fee_info,
        "drawdown_tiers": tiers,
        "order_fee": fee_info,
        "sweet_spot_hint": sweet_spot_hint,
    }


def _select_contribution_indices(dates: pd.DatetimeIndex, freq: str) -> set:
    indices = set()
    if len(dates) == 0:
        return indices
    if freq == "weekly":
        for i in range(0, len(dates), 5):
            indices.add(i)
    elif freq == "biweekly":
        for i in range(0, len(dates), 10):
            indices.add(i)
    else:
        last_ym = None
        for i, dt in enumerate(dates):
            ym = (dt.year, dt.month)
            if ym != last_ym:
                indices.add(i)
                last_ym = ym
    return indices


def _simulate_single_stream(
    dates: pd.DatetimeIndex,
    prices: np.ndarray,
    contrib_indices: set,
    per_order_usd: float,
    fee_mode: str,
) -> dict:
    shares = 0.0
    contributed = 0.0
    total_fees = 0.0
    orders = 0
    curve = np.zeros(len(dates), dtype=float)
    contrib_curve = np.zeros(len(dates), dtype=float)

    for i in range(len(dates)):
        p = float(prices[i])
        if i in contrib_indices and per_order_usd > 0 and p > 0:
            fee_res = calc_order_fee(per_order_usd, p, fee_mode=fee_mode)
            shares += fee_res["net_amount_usd"] / p
            contributed += per_order_usd
            total_fees += fee_res["total_fee"]
            orders += 1
        curve[i] = shares * p
        contrib_curve[i] = contributed

    final_value = float(curve[-1]) if len(curve) > 0 else 0.0
    profit = final_value - contributed
    return_pct = (profit / contributed * 100.0) if contributed > 0 else 0.0
    fee_drag_pct = (total_fees / contributed * 100.0) if contributed > 0 else 0.0
    avg_cost = (contributed / shares) if shares > 0 else 0.0

    span_years = max((dates[-1] - dates[0]).days / 365.25, 0.25) if len(dates) >= 2 else 1.0
    ann_return_pct = None
    if contributed > 0 and final_value > 0:
        eff_years = max(span_years * 0.5, 0.25)
        ann_return_pct = ((final_value / contributed) ** (1.0 / eff_years) - 1.0) * 100.0

    return {
        "contributed": round(contributed, 2),
        "final_value": round(final_value, 2),
        "profit": round(profit, 2),
        "return_pct": round(return_pct, 2),
        "ann_return_pct": round(ann_return_pct, 2) if ann_return_pct is not None else None,
        "total_fees": round(total_fees, 2),
        "fee_drag_pct": round(fee_drag_pct, 2),
        "orders": orders,
        "shares": round(shares, 4),
        "avg_cost": round(avg_cost, 2),
        "curve": curve,
        "contrib_curve": contrib_curve,
    }


def _downsample_indices(n: int, max_points: int = 120) -> List[int]:
    if n <= max_points:
        return list(range(n))
    idxs = np.linspace(0, n - 1, max_points, dtype=int).tolist()
    if idxs[-1] != n - 1:
        idxs.append(n - 1)
    return sorted(set(idxs))


def run_dca_analysis(
    budget_usd: float = 225.0,
    qqqm_pct: float = 70.0,
    freq: str = "monthly",
    years: int = 3,
    fee_mode: str = "usmart_sg",
    force_refresh: bool = False,
) -> dict:
    """运行 QQQM 与 SPY 波段时机评估 + 定投回测分析。"""
    budget_usd = max(10.0, min(float(budget_usd), 1_000_000.0))
    qqqm_pct = max(0.0, min(float(qqqm_pct), 100.0))
    spy_pct = round(100.0 - qqqm_pct, 2)
    freq = freq if freq in ("monthly", "biweekly", "weekly") else "monthly"
    years = years if years in (1, 3, 5) else 3
    fee_mode = fee_mode if fee_mode in ("usmart_sg", "zero") else "usmart_sg"

    df_qqqm = _fetch_etf_history("QQQM", force_refresh=force_refresh)
    df_spy = _fetch_etf_history("SPY", force_refresh=force_refresh)

    alloc_qqqm = round(budget_usd * (qqqm_pct / 100.0), 2)
    alloc_spy = round(budget_usd - alloc_qqqm, 2)

    etf_qqqm = _build_etf_metrics("QQQM", df_qqqm, alloc_qqqm, fee_mode)
    etf_spy = _build_etf_metrics("SPY", df_spy, alloc_spy, fee_mode)

    common_df = pd.DataFrame({
        "QQQM": df_qqqm["Close"].astype(float),
        "SPY": df_spy["Close"].astype(float),
    }).dropna()

    if len(common_df) < 30:
        raise RuntimeError("QQQM 与 SPY 对齐后的历史数据不足")

    end_dt = common_df.index[-1]
    start_cutoff = end_dt - pd.DateOffset(years=years)
    bt_df = common_df.loc[common_df.index >= start_cutoff]
    if len(bt_df) < 20:
        bt_df = common_df

    dates = bt_df.index
    q_prices = bt_df["QQQM"].to_numpy(dtype=float)
    s_prices = bt_df["SPY"].to_numpy(dtype=float)
    contrib_indices = _select_contribution_indices(dates, freq)

    sim_qqqm_only = _simulate_single_stream(dates, q_prices, contrib_indices, budget_usd, fee_mode)
    sim_spy_only = _simulate_single_stream(dates, s_prices, contrib_indices, budget_usd, fee_mode)
    sim_combo_q = _simulate_single_stream(dates, q_prices, contrib_indices, alloc_qqqm, fee_mode)
    sim_combo_s = _simulate_single_stream(dates, s_prices, contrib_indices, alloc_spy, fee_mode)

    combo_curve = sim_combo_q["curve"] + sim_combo_s["curve"]
    combo_contrib_curve = sim_combo_q["contrib_curve"] + sim_combo_s["contrib_curve"]
    combo_contributed = round(sim_combo_q["contributed"] + sim_combo_s["contributed"], 2)
    combo_value = round(sim_combo_q["final_value"] + sim_combo_s["final_value"], 2)
    combo_profit = round(combo_value - combo_contributed, 2)
    combo_return_pct = round((combo_profit / combo_contributed * 100.0) if combo_contributed > 0 else 0.0, 2)
    combo_fees = round(sim_combo_q["total_fees"] + sim_combo_s["total_fees"], 2)
    combo_fee_drag = round((combo_fees / combo_contributed * 100.0) if combo_contributed > 0 else 0.0, 2)
    span_years = max((dates[-1] - dates[0]).days / 365.25, 0.25)
    combo_ann = round((((combo_value / combo_contributed) ** (1.0 / max(span_years * 0.5, 0.25))) - 1.0) * 100.0, 2) if combo_contributed > 0 and combo_value > 0 else None

    keep = _downsample_indices(len(dates), max_points=120)
    series = [
        {
            "date": dates[i].strftime("%Y-%m-%d"),
            "contributed": round(float(combo_contrib_curve[i]), 2),
            "combo": round(float(combo_curve[i]), 2),
            "qqqm_only": round(float(sim_qqqm_only["curve"][i]), 2),
            "spy_only": round(float(sim_spy_only["curve"][i]), 2),
        }
        for i in keep
    ]

    def _strip(sim: dict) -> dict:
        return {k: v for k, v in sim.items() if k not in ("curve", "contrib_curve")}

    corr_1y = None
    if len(common_df) >= 30:
        r_tail = common_df.iloc[-252:].pct_change().dropna()
        if len(r_tail) >= 20:
            corr_1y = round(float(r_tail["QQQM"].corr(r_tail["SPY"])), 2)

    return {
        "ok": True,
        "params": {
            "budget_usd": round(budget_usd, 2),
            "qqqm_pct": round(qqqm_pct, 1),
            "spy_pct": round(spy_pct, 1),
            "alloc_qqqm_usd": alloc_qqqm,
            "alloc_spy_usd": alloc_spy,
            "freq": freq,
            "years": years,
            "fee_mode": fee_mode,
        },
        "as_of": dates[-1].strftime("%Y-%m-%d"),
        "start_date": dates[0].strftime("%Y-%m-%d"),
        "corr_1y": corr_1y,
        "etfs": {
            "QQQM": etf_qqqm,
            "SPY": etf_spy,
        },
        "backtest": {
            "combo": {
                "contributed": combo_contributed,
                "final_value": combo_value,
                "profit": combo_profit,
                "return_pct": combo_return_pct,
                "ann_return_pct": combo_ann,
                "total_fees": combo_fees,
                "fee_drag_pct": combo_fee_drag,
                "orders": max(sim_combo_q["orders"], sim_combo_s["orders"]),
                "qqqm_shares": sim_combo_q["shares"],
                "qqqm_avg_cost": sim_combo_q["avg_cost"],
                "spy_shares": sim_combo_s["shares"],
                "spy_avg_cost": sim_combo_s["avg_cost"],
            },
            "qqqm_only": _strip(sim_qqqm_only),
            "spy_only": _strip(sim_spy_only),
            "series": series,
        },
    }
