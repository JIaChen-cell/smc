import math
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FuturesTimeoutError, as_completed
from datetime import date, datetime
from typing import Dict, List, Optional, Tuple

import numpy as np
import pandas as pd
import yfinance as yf

from app.config import SMCAnalyzer
from app.strategy import serialize_smc_analysis

HORIZONS = {
    "1w": ("未来1周", 5),
    "1m": ("未来1月", 21),
    "3m": ("未来3月", 63),
}

REVIEWS = {
    "1w": ("近1周", 5),
    "1m": ("近1月", 21),
    "3m": ("近1季", 63),
    "6m": ("近半年", 126),
}

SECTOR_ETFS: List[Tuple[str, str, str]] = [
    ("SMH", "半导体/AI", "offensive"),
    ("XLK", "科技", "offensive"),
    ("XLC", "通信服务", "offensive"),
    ("XLY", "可选消费", "offensive"),
    ("XLF", "金融", "cyclical"),
    ("XLE", "能源", "cyclical"),
    ("XLI", "工业", "cyclical"),
    ("XLB", "原材料", "cyclical"),
    ("XLV", "医疗健康", "defensive"),
    ("XLP", "必选消费", "defensive"),
    ("XLU", "公用事业", "defensive"),
    ("XLRE", "房地产", "defensive"),
]

_CACHE_LOCK = threading.Lock()
_CACHE: Dict[Tuple, Tuple[float, dict]] = {}
_CACHE_TTL = 300.0
_MAX_CACHE = 16

_LABELS = {
    "SPY": "标普500大盘基准",
    "SPYM": "标普500核心低费率 ETF",
    "QQQ": "纳指100成长基准",
    "QQQM": "纳指100核心低费率 ETF",
    "GLDM": "黄金 ETF",
    "GLD": "黄金 ETF",
}

_NEWS_NOISE_PATTERNS = (
    "top 3", "top 5", "top 10", "here are", "should you buy", "better buy",
    "retire a millionaire", "wall street analysts say", "prediction:", "motley fool",
    "zacks rank", "dividend stocks to buy", "penny stock", "crypto price",
)


def _safe_float(val, default: float = 0.0) -> float:
    try:
        f = float(val)
        return default if (math.isnan(f) or math.isinf(f)) else f
    except (TypeError, ValueError):
        return default


def _norm_symbol(raw: str) -> str:
    s = str(raw or "SPY").strip().upper()
    if not re.match(r"^[A-Z0-9.\-^=]{1,15}$", s):
        raise ValueError("无效的标的代码")
    return s


def _fetch_history(symbol: str, period: str = "2y", interval: str = "1d") -> pd.DataFrame:
    try:
        df = yf.Ticker(symbol).history(period=period, interval=interval, auto_adjust=True)
    except Exception:
        return pd.DataFrame()
    if df is None or df.empty:
        return pd.DataFrame()
    df = df.copy()
    if isinstance(df.columns, pd.MultiIndex):
        df.columns = df.columns.get_level_values(0)
    df.columns = [str(c).lower() for c in df.columns]
    keep = [c for c in ("open", "high", "low", "close", "volume") if c in df.columns]
    if "close" not in df.columns:
        return pd.DataFrame()
    df = df[keep].dropna(subset=["close"])
    return df


def _fetch_many_daily(specs: List[Tuple[str, str]]) -> Dict[str, pd.DataFrame]:
    """并行拉取多个标的日线，限制并发避免触发限流。"""
    out: Dict[str, pd.DataFrame] = {}
    unique = list(dict.fromkeys(specs))
    with ThreadPoolExecutor(max_workers=min(6, max(1, len(unique)))) as pool:
        futures = {pool.submit(_fetch_history, sym, period, "1d"): sym for sym, period in unique}
        for fut in as_completed(futures):
            sym = futures[fut]
            try:
                df = fut.result()
                if df is not None and not df.empty:
                    out[sym] = df
            except Exception:
                continue
    return out


def _pct_change(closes: pd.Series, bars: int) -> Optional[float]:
    if closes.empty or len(closes) <= bars:
        return None
    base = _safe_float(closes.iloc[-bars - 1])
    latest = _safe_float(closes.iloc[-1])
    return round((latest / base - 1.0) * 100.0, 2) if base > 0 else None


def _rsi(closes: pd.Series, period: int = 14) -> float:
    if len(closes) < period + 2:
        return 50.0
    delta = closes.diff()
    gain = delta.clip(lower=0.0).ewm(alpha=1.0 / period, adjust=False).mean()
    loss = (-delta).clip(lower=0.0).ewm(alpha=1.0 / period, adjust=False).mean()
    last_loss = _safe_float(loss.iloc[-1])
    if last_loss <= 1e-12:
        return 100.0
    rs = _safe_float(gain.iloc[-1]) / last_loss
    return round(100.0 - 100.0 / (1.0 + rs), 1)


def _atr_series(df: pd.DataFrame, period: int = 14) -> pd.Series:
    high = df["high"].astype(float)
    low = df["low"].astype(float)
    prev = df["close"].astype(float).shift(1)
    tr = pd.concat([(high - low), (high - prev).abs(), (low - prev).abs()], axis=1).max(axis=1)
    return tr.ewm(alpha=1.0 / period, adjust=False).mean()


def _macd(closes: pd.Series) -> Tuple[float, float, float, float]:
    ema12 = closes.ewm(span=12, adjust=False).mean()
    ema26 = closes.ewm(span=26, adjust=False).mean()
    macd_line = ema12 - ema26
    signal = macd_line.ewm(span=9, adjust=False).mean()
    hist = macd_line - signal
    return (
        round(_safe_float(macd_line.iloc[-1]), 3),
        round(_safe_float(signal.iloc[-1]), 3),
        round(_safe_float(hist.iloc[-1]), 3),
        round(_safe_float(hist.iloc[-2]), 3) if len(hist) >= 2 else 0.0,
    )


def _technical_snapshot(df: pd.DataFrame) -> dict:
    closes = df["close"].astype(float)
    rets = closes.pct_change().dropna()
    price = _safe_float(closes.iloc[-1])
    prev = _safe_float(closes.iloc[-2]) if len(closes) >= 2 else price
    ma20 = _safe_float(closes.rolling(20).mean().iloc[-1]) if len(closes) >= 20 else price
    ma50 = _safe_float(closes.rolling(50).mean().iloc[-1]) if len(closes) >= 50 else price
    ma200 = _safe_float(closes.rolling(200).mean().iloc[-1]) if len(closes) >= 200 else None
    ma20_prev5 = _safe_float(closes.rolling(20).mean().iloc[-6]) if len(closes) >= 26 else ma20
    ma20_slope5 = round((ma20 / ma20_prev5 - 1.0) * 100.0, 2) if ma20_prev5 > 0 else 0.0
    atr = _safe_float(_atr_series(df).iloc[-1], price * 0.015)
    macd_val, signal_val, hist, prev_hist = _macd(closes)

    win52 = df.tail(252)
    high52 = _safe_float(win52["high"].max(), price)
    low52 = _safe_float(win52["low"].min(), price)
    tail20 = df.tail(20)
    high20 = _safe_float(tail20["high"].max(), price)
    low20 = _safe_float(tail20["low"].min(), price)

    bb_mid = closes.rolling(20).mean().iloc[-1] if len(closes) >= 20 else price
    bb_std = closes.rolling(20).std().iloc[-1] if len(closes) >= 20 else 0.0
    bb_pct_b = 0.5
    if _safe_float(bb_std) > 1e-9:
        bb_pct_b = round((price - (_safe_float(bb_mid) - 2 * _safe_float(bb_std))) / (4 * _safe_float(bb_std)), 2)

    vol_ratio_5_20 = None
    if "volume" in df.columns and len(df) >= 26:
        v = df["volume"].astype(float)
        recent_v = _safe_float(v.tail(5).mean())
        prior_v = _safe_float(v.iloc[-25:-5].mean())
        if prior_v > 0:
            vol_ratio_5_20 = round(recent_v / prior_v, 2)

    hv20_ann = round(_safe_float(rets.tail(20).std()) * math.sqrt(252.0) * 100.0, 2) if len(rets) >= 10 else 0.0
    hv63_ann = round(_safe_float(rets.tail(63).std()) * math.sqrt(252.0) * 100.0, 2) if len(rets) >= 20 else hv20_ann

    return {
        "price": round(price, 2),
        "change_pct": round((price / prev - 1.0) * 100.0, 2) if prev > 0 else 0.0,
        "ret_5d": _pct_change(closes, 5),
        "ret_21d": _pct_change(closes, 21),
        "ret_63d": _pct_change(closes, 63),
        "ma20": round(ma20, 2),
        "ma50": round(ma50, 2),
        "ma200": round(ma200, 2) if ma200 is not None else None,
        "ma20_slope5_pct": ma20_slope5,
        "vs_ma20_pct": round((price / ma20 - 1.0) * 100.0, 2) if ma20 > 0 else 0.0,
        "rsi14": _rsi(closes),
        "macd": macd_val,
        "macd_signal": signal_val,
        "macd_hist": hist,
        "macd_prev_hist": prev_hist,
        "atr14": round(atr, 2),
        "atr_pct": round(atr / price * 100.0, 2) if price > 0 else 0.0,
        "bb_pct_b": bb_pct_b,
        "high_20d": round(high20, 2),
        "low_20d": round(low20, 2),
        "high_52w": round(high52, 2),
        "low_52w": round(low52, 2),
        "drawdown_52w_pct": round((price / high52 - 1.0) * 100.0, 2) if high52 > 0 else 0.0,
        "vol_ratio_5_20": vol_ratio_5_20,
        "ret_std_daily_pct": round(_safe_float(rets.tail(63).std()) * 100.0, 2),
        "hv20_pct": hv20_ann,
        "hv63_pct": hv63_ann,
    }


def _smc_context(df: pd.DataFrame) -> dict:
    work = df.rename(columns={c: str(c).lower() for c in df.columns}).copy()
    cols = [c for c in ("open", "high", "low", "close", "volume") if c in work.columns]
    work = work[cols]
    an = SMCAnalyzer(df=work, swing_length=4, fvg_min_size_pct=0.0015)
    an.run_analysis()
    _, swings, structures, fvgs, order_blocks, liquidity_levels, sweeps = serialize_smc_analysis(an, "1d")
    price = _safe_float(df["close"].iloc[-1])
    unbroken_highs = sorted([s["price"] for s in swings if s["type"] == "HIGH" and not s.get("broken") and s["price"] > price])
    unbroken_lows = sorted([s["price"] for s in swings if s["type"] == "LOW" and not s.get("broken") and s["price"] < price], reverse=True)
    bull_fvgs = [f for f in fvgs if (not f.get("mitigated") and f.get("direction") == "BULLISH") or (
        f.get("is_inverted") and not f.get("ifvg_mitigated") and f.get("ifvg_direction") == "BULLISH"
    )]
    bear_fvgs = [f for f in fvgs if (not f.get("mitigated") and f.get("direction") == "BEARISH") or (
        f.get("is_inverted") and not f.get("ifvg_mitigated") and f.get("ifvg_direction") == "BEARISH"
    )]
    return {
        "trend": an.current_trend,
        "dealing_range": an.dealing_range or {},
        "unbroken_highs": unbroken_highs[:8],
        "unbroken_lows": unbroken_lows[:8],
        "bull_fvgs": [
            {
                "kind": "iFVG" if f.get("is_inverted") else "FVG",
                "low": round(min(float(f["bottom"]), float(f["top"])), 2),
                "high": round(max(float(f["bottom"]), float(f["top"])), 2),
                "mid": round((float(f["bottom"]) + float(f["top"])) / 2.0, 2),
            }
            for f in bull_fvgs
        ][:12],
        "bear_fvgs": [
            {
                "kind": "iFVG" if f.get("is_inverted") else "FVG",
                "low": round(min(float(f["bottom"]), float(f["top"])), 2),
                "high": round(max(float(f["bottom"]), float(f["top"])), 2),
                "mid": round((float(f["bottom"]) + float(f["top"])) / 2.0, 2),
            }
            for f in bear_fvgs
        ][:12],
        "last_structure": structures[-1] if structures else None,
        "swing_count": len(swings),
    }


def _build_levels(df: pd.DataFrame, smc: dict, tech: dict) -> dict:
    price = float(tech["price"])
    atr = max(float(tech["atr14"]), price * 0.005)
    supports: List[Tuple[float, str, str]] = []
    resistances: List[Tuple[float, str, str]] = []

    def add_sup(val: float, label: str, source: str):
        if val > 0 and val <= price * 1.002:
            supports.append((val, label, source))

    def add_res(val: float, label: str, source: str):
        if val > 0 and val >= price * 0.998:
            resistances.append((val, label, source))

    for key, name in (("ma20", "MA20"), ("ma50", "MA50"), ("ma200", "MA200")):
        v = tech.get(key)
        if v:
            add_sup(v, name, "均线支撑")
            add_res(v, name, "均线压力")

    add_sup(tech["low_20d"], "20日低点", "区间低点")
    add_res(tech["high_20d"], "20日高点", "区间高点")
    if tech.get("high_52w"):
        add_res(tech["high_52w"], "52周高点", "年度高点")

    for p in smc.get("unbroken_lows", [])[:5]:
        add_sup(p, f"未破波段低点 ${p:.2f}", "波段低点")
    for p in smc.get("unbroken_highs", [])[:5]:
        add_res(p, f"未破波段高点 ${p:.2f}", "波段高点")

    for z in smc.get("bull_fvgs", []):
        add_sup(z["mid"], f"看涨{z['kind']} 中轴", f"{z['kind']} 缺口")
        add_sup(z["low"], f"看涨{z['kind']} 下沿", f"{z['kind']} 缺口")
    for z in smc.get("bear_fvgs", []):
        add_res(z["mid"], f"看跌{z['kind']} 中轴", f"{z['kind']} 阻力")
        add_res(z["high"], f"看跌{z['kind']} 上沿", f"{z['kind']} 阻力")

    def dedup(items: List[Tuple[float, str, str]], is_support: bool) -> List[dict]:
        items.sort(key=lambda x: abs(price - x[0]))
        out: List[Tuple[float, str, str]] = []
        tol = max(atr * 0.22, price * 0.0025)
        for item in items:
            if all(abs(item[0] - old[0]) > tol for old in out):
                out.append(item)
        if is_support:
            out.sort(key=lambda x: x[0], reverse=True)
        else:
            out.sort(key=lambda x: x[0])
        res = []
        for val, label, source in out[:5]:
            res.append({
                "price": round(val, 2),
                "label": label,
                "source": source,
                "dist_pct": round((val / price - 1.0) * 100.0, 2) if price > 0 else 0.0,
            })
        return res

    return {
        "support": dedup(supports, True),
        "resistance": dedup(resistances, False),
        "equilibrium": round(_safe_float((smc.get("dealing_range") or {}).get("equilibrium"), price), 2),
    }


def _drawdown_stats(closes: pd.Series) -> dict:
    if closes.empty:
        return {"max_dd_pct": 0.0, "max_dd_date": None, "dd_duration_days": 0, "dd_recovered": True, "current_dd_pct": 0.0}
    running = closes.cummax()
    dd = closes / running - 1.0
    trough_idx = dd.idxmin()
    max_dd = round(_safe_float(dd.loc[trough_idx]) * 100.0, 2)
    trough_pos = dd.index.get_loc(trough_idx)
    if isinstance(trough_pos, slice):
        trough_pos = trough_pos.start
    trough_pos = int(trough_pos)
    peak_val = running.iloc[trough_pos]
    peak_slice = closes.iloc[: trough_pos + 1]
    peak_matches = peak_slice[peak_slice >= peak_val * 0.9999]
    if not peak_matches.empty:
        pp = closes.index.get_loc(peak_matches.index[-1])
        peak_pos = int(pp.start if isinstance(pp, slice) else pp)
    else:
        peak_pos = 0
    post = closes.iloc[trough_pos:]
    rec_matches = post[post >= peak_val * 0.9999]
    recovered = not rec_matches.empty
    if recovered:
        rp = closes.index.get_loc(rec_matches.index[0])
        rec_pos = int(rp.start if isinstance(rp, slice) else rp)
        dur = max(0, rec_pos - peak_pos)
    else:
        dur = max(0, len(closes) - 1 - peak_pos)
    return {
        "max_dd_pct": max_dd,
        "max_dd_date": pd.Timestamp(trough_idx).strftime("%Y-%m-%d") if hasattr(trough_idx, "strftime") else str(trough_idx)[:10],
        "dd_duration_days": int(dur),
        "dd_recovered": bool(recovered),
        "current_dd_pct": round(_safe_float(dd.iloc[-1]) * 100.0, 2),
    }


def _compute_quant_kpis(
    rets_asset: pd.Series,
    rets_bench: Optional[pd.Series],
    dd_stats: dict,
    rf_ann: float = 0.045,
) -> dict:
    """机构级风险收益 KPI：Sharpe/Sortino/Calmar/IR/VaR/CVaR/Up-Down Capture。"""
    n = len(rets_asset)
    if n < 5:
        return {
            "sharpe": None, "sortino": None, "calmar": None, "info_ratio": None,
            "var_95_pct": None, "cvar_95_pct": None,
            "up_capture_pct": None, "down_capture_pct": None,
            "ann_return_pct": 0.0, "rf_used_pct": round(rf_ann * 100.0, 2),
        }
    ra = rets_asset.astype(float).values
    mean_d = float(np.mean(ra))
    std_d = float(np.std(ra, ddof=1))
    ann_ret = mean_d * 252.0
    ann_vol = std_d * math.sqrt(252.0)
    rf_d = rf_ann / 252.0

    sharpe = round((ann_ret - rf_ann) / ann_vol, 2) if ann_vol > 1e-6 else None
    downside = np.minimum(0.0, ra - rf_d)
    dd_dev = math.sqrt(float(np.mean(downside ** 2))) * math.sqrt(252.0)
    sortino = round((ann_ret - rf_ann) / dd_dev, 2) if dd_dev > 1e-6 else None

    max_dd_abs = abs(_safe_float(dd_stats.get("max_dd_pct"), 0.0)) / 100.0
    calmar = round(ann_ret / max_dd_abs, 2) if max_dd_abs > 1e-4 else None
    if calmar is not None:
        calmar = max(-20.0, min(20.0, calmar))

    var95 = float(np.percentile(ra, 5))
    tail_losses = ra[ra <= var95]
    cvar95 = float(np.mean(tail_losses)) if len(tail_losses) else var95

    info_ratio = None
    up_cap = None
    down_cap = None
    if rets_bench is not None and len(rets_bench) >= 5:
        common = pd.concat([rets_asset.rename("a"), rets_bench.rename("b")], axis=1).dropna()
        if len(common) >= 5:
            a = common["a"].values
            b = common["b"].values
            ex = a - b
            ex_std = float(np.std(ex, ddof=1)) * math.sqrt(252.0)
            if ex_std > 1e-6:
                info_ratio = round((float(np.mean(ex)) * 252.0) / ex_std, 2)
            up_mask = b > 0
            dn_mask = b < 0
            if np.sum(up_mask) >= 3 and abs(float(np.mean(b[up_mask]))) > 1e-6:
                up_cap = round(float(np.mean(a[up_mask]) / np.mean(b[up_mask])) * 100.0, 1)
            if np.sum(dn_mask) >= 3 and abs(float(np.mean(b[dn_mask]))) > 1e-6:
                down_cap = round(float(np.mean(a[dn_mask]) / np.mean(b[dn_mask])) * 100.0, 1)

    return {
        "sharpe": sharpe,
        "sortino": sortino,
        "calmar": calmar,
        "info_ratio": info_ratio,
        "var_95_pct": round(var95 * 100.0, 2),
        "cvar_95_pct": round(cvar95 * 100.0, 2),
        "up_capture_pct": up_cap,
        "down_capture_pct": down_cap,
        "ann_return_pct": round(ann_ret * 100.0, 2),
        "rf_used_pct": round(rf_ann * 100.0, 2),
    }


def _compute_attribution(
    symbol: str,
    period_ret: float,
    bench_ret: float,
    beta: float,
    df: pd.DataFrame,
    bench_df: pd.DataFrame,
    qqq_df: Optional[pd.DataFrame],
    bars: int,
) -> dict:
    """三层收益归因：市场 Beta + 成长风格倾斜(QQQ-SPY) + 特质 Alpha。"""
    if symbol == "SPY":
        return {
            "market_beta_pct": round(period_ret, 2),
            "style_tilt_pct": 0.0,
            "idio_alpha_pct": 0.0,
            "note": "标普500本身为市场基准，100% 为市场 Beta。",
        }
    market_part = round(beta * bench_ret, 2)
    style_part = 0.0
    if qqq_df is not None and not qqq_df.empty and len(df) > bars + 2:
        aligned = pd.concat([
            df["close"].rename("a"),
            bench_df["close"].rename("s"),
            qqq_df["close"].rename("q"),
        ], axis=1).dropna().tail(bars + 1)
        if len(aligned) >= 12:
            r = aligned.pct_change().dropna()
            x_mkt = r["s"].values
            x_sty = (r["q"] - r["s"]).values
            y = r["a"].values
            if np.var(x_sty) > 1e-10 and np.var(x_mkt) > 1e-10:
                X = np.column_stack([np.ones(len(y)), x_mkt, x_sty])
                try:
                    coeffs, _, _, _ = np.linalg.lstsq(X, y, rcond=None)
                    b_mkt, b_sty = float(coeffs[1]), float(coeffs[2])
                    q_ret = (_safe_float(aligned["q"].iloc[-1]) / _safe_float(aligned["q"].iloc[0]) - 1.0) * 100.0
                    style_spread = q_ret - bench_ret
                    market_part = round(b_mkt * bench_ret, 2)
                    style_part = round(b_sty * style_spread, 2)
                except Exception:
                    pass
    idio_part = round(period_ret - market_part - style_part, 2)
    return {
        "market_beta_pct": market_part,
        "style_tilt_pct": style_part,
        "idio_alpha_pct": idio_part,
        "note": f"区间收益 {period_ret:+.2f}% = 市场 Beta {market_part:+.2f}% + 成长风格 {style_part:+.2f}% + 特质 Alpha {idio_part:+.2f}%",
    }


def _build_review(
    symbol: str,
    label: str,
    df: pd.DataFrame,
    bench_df: pd.DataFrame,
    qqq_df: Optional[pd.DataFrame],
    review_key: str,
    smc: dict,
    tech: dict,
    levels: dict,
    rf_ann: float = 0.045,
) -> dict:
    review_label, bars = REVIEWS.get(review_key, REVIEWS["1m"])
    tail = df.tail(min(len(df), bars + 1))
    start_price = _safe_float(tail["close"].iloc[0])
    end_price = _safe_float(tail["close"].iloc[-1])
    period_ret = round((end_price / start_price - 1.0) * 100.0, 2) if start_price > 0 else 0.0

    stat_bars = max(bars, 63)
    stat_tail = df.tail(min(len(df), stat_bars + 1))
    rets_stat = stat_tail["close"].astype(float).pct_change().dropna()

    bench_aligned = bench_df.reindex(df.index).dropna()
    common_period = pd.concat([df["close"], bench_aligned["close"]], axis=1).dropna() if not bench_aligned.empty else pd.DataFrame()
    common_stat = common_period.tail(min(len(common_period), stat_bars + 1)) if not common_period.empty else pd.DataFrame()

    bench_ret = 0.0
    beta = 1.0
    corr = None
    alpha_ann = None
    rets_bench_stat = None
    if len(common_period) > bars:
        cp = common_period.tail(bars + 1)
        b0 = _safe_float(cp.iloc[0, 1])
        b1 = _safe_float(cp.iloc[-1, 1])
        bench_ret = round((b1 / b0 - 1.0) * 100.0, 2) if b0 > 0 else 0.0

    if len(common_stat) >= 12:
        rets_s = common_stat.pct_change().dropna()
        rets_bench_stat = rets_s.iloc[:, 1]
        if len(rets_s) >= 10 and _safe_float(rets_s.iloc[:, 1].var()) > 1e-12:
            r_a = rets_s.iloc[:, 0].values
            r_b = rets_s.iloc[:, 1].values
            beta = float(np.cov(r_a, r_b, ddof=1)[0, 1] / np.var(r_b, ddof=1))
            corr = float(np.corrcoef(r_a, r_b)[0, 1])
            alpha_ann = float((np.mean(r_a) - beta * np.mean(r_b)) * 252.0 * 100.0)

    beta = round(beta, 2)
    corr_r = round(corr, 2) if corr is not None else None
    alpha_r = round(alpha_ann, 2) if alpha_ann is not None else None
    excess = round(period_ret - bench_ret, 2)

    dd_stats = _drawdown_stats(tail["close"].astype(float))
    dd_stats_63 = _drawdown_stats(stat_tail["close"].astype(float))
    dd_max = dd_stats["max_dd_pct"]
    dd_date = dd_stats["max_dd_date"]

    rets_tail = tail["close"].astype(float).pct_change().dropna()
    vol_ann = round(_safe_float(rets_tail.std()) * math.sqrt(252.0) * 100.0, 2) if len(rets_tail) > 5 else round(_safe_float(rets_stat.std()) * math.sqrt(252.0) * 100.0, 2)
    up_ratio = round(float((rets_tail > 0).mean()) * 100.0, 1) if len(rets_tail) else 0.0

    kpis = _compute_quant_kpis(rets_stat, rets_bench_stat if symbol != "SPY" else None, dd_stats_63, rf_ann=rf_ann)
    attribution = _compute_attribution(symbol, period_ret, bench_ret, beta, df, bench_df, qqq_df, bars)

    high_close = tail["close"].astype(float).max()
    low_close = tail["close"].astype(float).min()
    high_idx = tail[tail["close"] == high_close].index[0]
    low_idx = tail[tail["close"] == low_close].index[0]
    high_date = pd.Timestamp(high_idx).strftime("%m-%d")
    low_date = pd.Timestamp(low_idx).strftime("%m-%d")

    vr = tech.get("vol_ratio_5_20")
    notes: List[str] = []
    rel_word = "跑赢" if excess > 0 else ("跑输" if excess < 0 else "持平")
    if symbol == "SPY":
        notes.append(f"{review_label} SPY 涨跌 {period_ret:+.2f}%，区间最大回撤 {dd_max:.2f}%（{'已修复' if dd_stats['dd_recovered'] else '未修复'} {dd_stats['dd_duration_days']} 天），距 52 周高点 {tech['drawdown_52w_pct']:+.2f}%。")
    else:
        notes.append(
            f"{review_label} {symbol} 涨跌 {period_ret:+.2f}%，同期标普500 {bench_ret:+.2f}%，相对大盘{rel_word} {abs(excess):.2f} 个百分点；最大回撤 {dd_max:.2f}%。"
        )
    if kpis.get("sharpe") is not None:
        notes.append(
            f"近{stat_bars}D 风控：Sharpe {kpis['sharpe']:.2f}、Sortino {kpis['sortino'] if kpis['sortino'] is not None else '--'}、95% 单日 VaR {kpis['var_95_pct']:.2f}% / CVaR {kpis['cvar_95_pct']:.2f}%。"
        )
    if vr is not None:
        if period_ret > 0 and vr < 0.85:
            notes.append(f"上涨伴随 5 日量能仅为前 20 日的 {vr:.2f} 倍，反弹持续性需补量确认，追涨性价比偏低。")
        elif period_ret < 0 and vr >= 1.15:
            notes.append(f"下跌阶段 5 日量能为前 20 日的 {vr:.2f} 倍，抛压活跃，左侧抄底需等待承接。")
        elif period_ret > 0 and vr >= 1.15:
            notes.append(f"5 日量能为前 20 日的 {vr:.2f} 倍，上涨有资金配合，关注突破位回踩是否缩量。")
        else:
            notes.append(f"量能常规（5日/前20日均量 {vr:.2f} 倍），价格沿既有结构演化。")

    if tech.get("ma200"):
        ma_txt = f"MA20 ${tech['ma20']:.2f} / MA50 ${tech['ma50']:.2f} / MA200 ${tech['ma200']:.2f}"
    else:
        ma_txt = f"MA20 ${tech['ma20']:.2f} / MA50 ${tech['ma50']:.2f}"
    notes.append(
        f"均线结构：{ma_txt}；SMC {smc.get('trend', 'NEUTRAL')}，RSI {tech['rsi14']:.1f}，MACD 柱 {tech['macd_hist']:+.2f}。"
    )
    if beta is not None and corr is not None and symbol != "SPY":
        rel_style = "高弹性跟随大盘" if beta > 1.2 else ("偏防御/低相关" if abs(corr) < 0.4 or beta < 0.7 else "随市场同步波动")
        cap_txt = f"，上/下行捕获 {kpis['up_capture_pct']}%/{kpis['down_capture_pct']}%" if kpis.get("up_capture_pct") is not None and kpis.get("down_capture_pct") is not None else ""
        notes.append(f"相对标普 Beta {beta:.2f}、相关性 {corr:.2f}{cap_txt}，属性偏“{rel_style}”。")

    curve_bars = min(len(df), max(bars + 1, 63), 126)
    curve_df = pd.concat([
        df["close"].rename("a"),
        bench_df["close"].reindex(df.index).ffill().rename("b"),
    ], axis=1).dropna().tail(curve_bars)
    curve = []
    sparkline = []
    if not curve_df.empty:
        a0 = _safe_float(curve_df["a"].iloc[0], 1.0)
        b0 = _safe_float(curve_df["b"].iloc[0], 1.0)
        a_peak = a0
        b_peak = b0
        for idx, row in curve_df.iterrows():
            av = _safe_float(row["a"])
            bv = _safe_float(row["b"])
            a_peak = max(a_peak, av)
            b_peak = max(b_peak, bv)
            d_str = pd.Timestamp(idx).strftime("%m-%d")
            curve.append({
                "date": d_str,
                "asset_idx": round(av / a0 * 100.0, 2) if a0 > 0 else 100.0,
                "bench_idx": round(bv / b0 * 100.0, 2) if b0 > 0 else 100.0,
                "dd_pct": round((av / a_peak - 1.0) * 100.0, 2) if a_peak > 0 else 0.0,
                "bench_dd_pct": round((bv / b_peak - 1.0) * 100.0, 2) if b_peak > 0 else 0.0,
            })
            sparkline.append({"date": d_str, "close": round(av, 2)})

    return {
        "label": review_label,
        "bars": bars,
        "stat_bars": stat_bars,
        "start_date": pd.Timestamp(tail.index[0]).strftime("%Y-%m-%d"),
        "end_date": pd.Timestamp(tail.index[-1]).strftime("%Y-%m-%d"),
        "return_pct": period_ret,
        "benchmark_return_pct": bench_ret,
        "excess_return_pct": excess,
        "max_drawdown_pct": dd_max,
        "max_drawdown_date": dd_date,
        "dd_duration_days": dd_stats["dd_duration_days"],
        "dd_recovered": dd_stats["dd_recovered"],
        "current_dd_pct": dd_stats["current_dd_pct"],
        "vol_ann_pct": vol_ann,
        "up_days_pct": up_ratio,
        "beta": beta,
        "corr": corr_r,
        "alpha_ann_pct": alpha_r,
        "kpis": kpis,
        "attribution": attribution,
        "notes": notes,
        "curve": curve,
        "sparkline": sparkline,
        "high_close": round(_safe_float(high_close), 2),
        "high_date": high_date,
        "low_close": round(_safe_float(low_close), 2),
        "low_date": low_date,
    }


def _compute_empirical_distribution(df: pd.DataFrame, bars: int, em_pct: float, vix_value: Optional[float]) -> dict:
    """用标的过去 2 年相似趋势+波动率状态下的真实前瞻收益分布，校准主观打分概率。"""
    closes = df["close"].astype(float).dropna()
    if len(closes) < bars + 80:
        return {"ok": False, "sample_n": 0}
    ma50 = closes.rolling(50).mean()
    rets = closes.pct_change()
    hv20 = rets.rolling(20).std() * math.sqrt(252.0) * 100.0
    fwd = closes.shift(-bars) / closes - 1.0

    cur_above = bool(closes.iloc[-1] > ma50.iloc[-1]) if pd.notna(ma50.iloc[-1]) else True
    cur_hv = _safe_float(hv20.iloc[-1], 18.0)

    valid = pd.DataFrame({"fwd": fwd, "above": closes > ma50, "hv": hv20}).dropna()
    if valid.empty:
        return {"ok": False, "sample_n": 0}

    mask_regime = (valid["above"] == cur_above) & (valid["hv"] >= cur_hv * 0.65) & (valid["hv"] <= cur_hv * 1.45)
    sub = valid.loc[mask_regime, "fwd"].values
    regime_label = f"{'MA50上方' if cur_above else 'MA50下方'} + 波动接近({cur_hv:.1f}%)"
    if len(sub) < 40:
        sub = valid.loc[valid["above"] == cur_above, "fwd"].values
        regime_label = f"{'MA50上方' if cur_above else 'MA50下方'}历史状态"
    if len(sub) < 25:
        sub = valid["fwd"].values
        regime_label = "全2年历史样本"

    n = int(len(sub))
    thresh = max(0.008, (em_pct / 100.0) * 0.5)
    bull_rate = float(np.mean(sub > thresh)) * 100.0
    bear_rate = float(np.mean(sub < -thresh)) * 100.0
    base_rate = max(0.0, 100.0 - bull_rate - bear_rate)

    p10, p25, p50, p75, p90 = [round(float(x) * 100.0, 2) for x in np.percentile(sub, [10, 25, 50, 75, 90])]
    mean_v = float(np.mean(sub))
    std_v = float(np.std(sub))
    skew = round(float(np.mean(((sub - mean_v) / std_v) ** 3)), 2) if std_v > 1e-8 else 0.0
    win_rate = round(float(np.mean(sub > 0)) * 100.0, 1)

    hv_vs_vix = None
    if vix_value is not None and vix_value > 0:
        hv_vs_vix = round(cur_hv - vix_value, 2)

    return {
        "ok": True,
        "sample_n": n,
        "regime_label": regime_label,
        "bull_p": int(round(bull_rate)),
        "base_p": int(round(base_rate)),
        "bear_p": int(round(bear_rate)),
        "thresh_pct": round(thresh * 100.0, 2),
        "p10_pct": p10,
        "p25_pct": p25,
        "p50_pct": p50,
        "p75_pct": p75,
        "p90_pct": p90,
        "win_rate_pct": win_rate,
        "skew": skew,
        "hv20_pct": round(cur_hv, 2),
        "hv_vs_vix": hv_vs_vix,
    }


def _build_stress_test(symbol: str, df: pd.DataFrame, bench_df: pd.DataFrame, tnx: pd.DataFrame, vix: pd.DataFrame, beta: float) -> List[dict]:
    """三情景敏感性压力测试：10Y +50bps / VIX +10 点 / SPY -10%。"""
    aligned = pd.concat([
        df["close"].pct_change().rename("a"),
        bench_df["close"].pct_change().rename("spy"),
        tnx["close"].diff().rename("d_tnx") if tnx is not None and not tnx.empty else pd.Series(dtype=float, name="d_tnx"),
        vix["close"].diff().rename("d_vix") if vix is not None and not vix.empty else pd.Series(dtype=float, name="d_vix"),
    ], axis=1).dropna().tail(126)

    tnx_shock = -3.0 * max(0.6, min(1.5, beta))
    vix_shock = -4.5 * max(0.6, min(1.6, beta))
    if len(aligned) >= 25:
        if aligned["d_tnx"].var() > 1e-8:
            slope_tnx = float(np.cov(aligned["a"], aligned["d_tnx"])[0, 1] / np.var(aligned["d_tnx"]))
            est = slope_tnx * 0.50 * 100.0
            tnx_shock = max(-18.0, min(8.0, est))
        if aligned["d_vix"].var() > 1e-8:
            slope_vix = float(np.cov(aligned["a"], aligned["d_vix"])[0, 1] / np.var(aligned["d_vix"]))
            est = slope_vix * 10.0 * 100.0
            vix_shock = max(-22.0, min(5.0, est))

    spy_shock = -10.0 * max(0.2, beta)
    return [
        {
            "scenario": "10Y 美债跳升 +50 bps",
            "est_impact_pct": round(tnx_shock, 2),
            "note": "基于近半年利率日变动敏感度线性回归估算",
            "action": "高久期科技股优先减弹性，守住硬失效位",
        },
        {
            "scenario": "VIX 恐慌急升 +10 点",
            "est_impact_pct": round(vix_shock, 2),
            "note": "基于近半年 VIX 日变动敏感度估算，急跌期相关性易抬升",
            "action": "缩减总敞口至防御档位，避免加杠杆抄底",
        },
        {
            "scenario": "大盘 SPY 回调 -10%",
            "est_impact_pct": round(spy_shock, 2),
            "note": f"按当前 Beta {beta:.2f} 线性放大估算（未计入极端跳空）",
            "action": "保留机动现金，待回撤至关键 FVG/MA200 分批承接",
        },
    ]


def _build_outlook(
    symbol: str,
    df: pd.DataFrame,
    smc: dict,
    tech: dict,
    levels: dict,
    review: dict,
    horizon_key: str,
    macro_overlay: dict,
) -> dict:
    horizon_label, bars = HORIZONS.get(horizon_key, HORIZONS["1m"])
    price = float(tech["price"])
    atr = max(float(tech["atr14"]), price * 0.004)
    factors: List[dict] = []

    def add_factor(label: str, points: float, detail: str):
        factors.append({"label": label, "points": round(points, 1), "detail": detail})

    trend = smc.get("trend", "NEUTRAL")
    add_factor("日线结构", 20 if trend == "BULLISH" else (-20 if trend == "BEARISH" else 0), f"SMC 趋势 {trend}")

    ma_score = 0.0
    ma_score += 8 if tech["price"] > tech["ma20"] else -8
    ma_score += 6 if tech["price"] > tech["ma50"] else -6
    if tech.get("ma200"):
        ma_score += 6 if tech["price"] > tech["ma200"] else -6
    ma_score += 6 if tech["ma20"] > tech["ma50"] else -6
    add_factor("均线位置", ma_score, f"相对 MA20 {tech['vs_ma20_pct']:+.1f}%，斜率 {tech['ma20_slope5_pct']:+.2f}%")

    rsi = float(tech["rsi14"])
    if 50 <= rsi <= 65:
        rsi_pts = 8
    elif 65 < rsi <= 70:
        rsi_pts = 3
    elif rsi > 70:
        rsi_pts = -5
    elif 40 <= rsi < 50:
        rsi_pts = -4
    elif rsi < 30:
        rsi_pts = 5
    else:
        rsi_pts = -6
    add_factor("动量 RSI", rsi_pts, f"RSI(14) {rsi:.1f}")

    hist, prev_hist = float(tech["macd_hist"]), float(tech["macd_prev_hist"])
    macd_pts = (8 if hist > 0 else -8) + (4 if abs(hist) > abs(prev_hist) and hist > 0 else (4 if hist < 0 and abs(hist) < abs(prev_hist) else 0))
    add_factor("MACD 动能", macd_pts, f"柱值 {hist:+.2f}（前值 {prev_hist:+.2f}）")

    s1 = levels["support"][0]["price"] if levels["support"] else round(tech["low_20d"], 2)
    r1 = levels["resistance"][0]["price"] if levels["resistance"] else round(tech["high_20d"], 2)
    pos_pts = 0.0
    pos_detail = []
    if price <= s1 + atr * 1.1:
        pos_pts += 5
        pos_detail.append("贴近支撑")
    if price >= r1 - atr * 0.8:
        pos_pts -= 5
        pos_detail.append("贴近压力")
    zone = (smc.get("dealing_range") or {}).get("zone")
    if zone == "DISCOUNT":
        pos_pts += 4
        pos_detail.append("区间折价")
    elif zone == "PREMIUM":
        pos_pts -= 4
        pos_detail.append("区间溢价")
    add_factor("位置与结构", pos_pts, "、".join(pos_detail) or "位于区间中部")

    excess = review.get("excess_return_pct", 0.0)
    rs_pts = 6 if excess >= 5 else (3 if excess >= 0 else (-6 if excess <= -5 else -3))
    add_factor("相对大盘强弱", rs_pts, f"{review['label']}相对标普 {excess:+.2f}%")

    macro_pts = float(macro_overlay.get("tilt", 0.0))
    add_factor("跨资产体制", macro_pts, macro_overlay.get("summary", "宏观中性"))

    raw_score = sum(f["points"] for f in factors)
    vr = tech.get("vol_ratio_5_20")
    volume_dampen = 1.0
    if vr is not None and vr < 0.85:
        volume_dampen = 0.85
        add_factor("量能折减", round(-raw_score * 0.15, 1), f"5日均量比 {vr:.2f}x，方向信号打折")
    score = int(max(-90, min(90, round(raw_score * volume_dampen))))

    bull_raw = max(0.1, sum(max(0.0, f["points"]) for f in factors))
    bear_raw = max(0.1, sum(max(0.0, -f["points"]) for f in factors))
    agreement = bull_raw / (bull_raw + bear_raw) if score >= 0 else bear_raw / (bull_raw + bear_raw)
    agreement_pct = round(agreement * 100.0, 0)
    if abs(score) >= 25 and agreement_pct >= 65:
        conf_label = "信号一致性较高"
    elif abs(score) >= 15 or agreement_pct >= 55:
        conf_label = "中等一致性"
    else:
        conf_label = "信号分歧偏大"

    rule_base = max(32, min(52, int(round(48 - abs(score) * 0.16))))
    rem = 100 - rule_base
    bull_share = max(0.15, min(0.85, 0.5 + score / 160.0))
    rule_bull = int(round(rem * bull_share))
    rule_bear = rem - rule_bull

    rets = df["close"].astype(float).pct_change().dropna().tail(max(63, review["bars"]))
    sigma_d = float(rets.std()) if len(rets) >= 10 else float(tech["atr_pct"]) / 100.0
    sigma_d = max(0.0025, min(0.08, sigma_d))
    em_pct = sigma_d * math.sqrt(bars) * 100.0
    em = price * sigma_d * math.sqrt(bars)

    empirical = _compute_empirical_distribution(df, bars, em_pct, macro_overlay.get("vix_value"))
    if empirical.get("ok") and empirical.get("sample_n", 0) >= 25:
        w_emp = 0.60 if empirical["sample_n"] >= 60 else (0.45 if empirical["sample_n"] >= 40 else 0.30)
        w_rule = 1.0 - w_emp
        bull_p = int(round(w_emp * empirical["bull_p"] + w_rule * rule_bull))
        bear_p = int(round(w_emp * empirical["bear_p"] + w_rule * rule_bear))
        base_p = max(10, 100 - bull_p - bear_p)
        if bull_p + base_p + bear_p != 100:
            base_p = 100 - bull_p - bear_p
        prob_method = f"实证校准 ({int(w_emp*100)}% 历史状态 / {int(w_rule*100)}% 规则)"
    else:
        bull_p, base_p, bear_p = rule_bull, rule_base, rule_bear
        prob_method = "规则启发式（样本不足）"

    bull_target = round(price + em * (1.0 + max(score, 0) / 150.0), 2)
    base_target = round(price + (score / 100.0) * em * 0.35, 2)
    bear_target = round(max(price * 0.05, price - em * (1.0 + max(-score, 0) / 150.0)), 2)

    bull_trigger = round(r1 if r1 <= price + em * 1.3 else price + em * 0.45, 2)
    bear_trigger = round(s1 if s1 >= price - em * 1.3 else price - em * 0.45, 2)
    bull_inval = round(min(price * 0.99, max(s1 * 0.995, price - em * 0.85)), 2)
    bear_inval = round(max(price * 1.01, min(price * 1.05, r1 * 1.005 if r1 > 0 else price + em * 0.85)), 2)

    posture, risk_pct, exposure = _position_posture(score, tech, macro_overlay)

    scenarios = [
        {
            "key": "bull",
            "name": "偏多突破情景",
            "probability": bull_p,
            "target": bull_target,
            "range_low": round(bull_target - em * 0.4, 2),
            "range_high": round(bull_target + em * 0.4, 2),
            "trigger": f"收盘有效站上 ${bull_trigger:.2f}，且放量确认",
            "invalidation": f"跌回突破位下方并失守 ${bull_inval:.2f} 防守",
            "positioning": "回踩确认后加进攻仓，避免大阳线末端追满；接近目标分批兑现。",
            "logic": [
                f"日线结构 {trend}，综合评分 {score:+d}；上方第一压力 ${r1:.2f}。",
                f"突破后有望打开至 ${bull_target:.2f} 一带（区间 ${round(bull_target - em*0.4, 2):.2f}–${round(bull_target + em*0.4, 2):.2f}）。",
            ],
        },
        {
            "key": "base",
            "name": "基准震荡 / 结构延续",
            "probability": base_p,
            "target": base_target,
            "range_low": round(max(price * 0.2, s1), 2) if price * 0.2 < s1 < price else round(price - em * 0.55, 2),
            "range_high": round(r1 if price < r1 < price + em * 1.5 else price + em * 0.55, 2),
            "trigger": f"在 ${s1:.2f}–${r1:.2f} 区间运行，未放量突破或破位",
            "invalidation": f"放量脱离 ${s1:.2f}–${r1:.2f} 区间后切换趋势剧本",
            "positioning": "核心仓持有，交易仓在支撑与压力间高抛低吸；均衡位降频。",
            "logic": [
                f"中枢参考 ${levels['equilibrium']:.2f}，均值回归目标 ${base_target:.2f}。",
                "量价或跨资产未形成单边一致，以消化筹码与等催化为主。",
            ],
        },
        {
            "key": "bear",
            "name": "偏空破位情景",
            "probability": bear_p,
            "target": bear_target,
            "range_low": round(max(price * 0.05, bear_target - em * 0.4), 2),
            "range_high": round(bear_target + em * 0.4, 2),
            "trigger": f"日线收盘跌破 ${bear_trigger:.2f}，且反抽无法收回",
            "invalidation": f"重新站回 ${bear_inval:.2f} 上方并收复均线/缺口",
            "positioning": "主动降高 Beta 仓位，保留现金与低相关资产；破位初期不接飞刀。",
            "logic": [
                f"若支撑 ${s1:.2f} 失守，下行参考 ${bear_target:.2f} 附近。",
                f"当前 RSI {rsi:.1f}、ATR 占比 {tech['atr_pct']:.2f}%，破位后波动通常放大。",
            ],
        },
    ]

    if empirical.get("ok") and empirical.get("sample_n", 0) >= 40:
        band_low = round(price * (1.0 + empirical["p10_pct"] / 100.0), 2)
        band_high = round(price * (1.0 + empirical["p90_pct"] / 100.0), 2)
        band_label = "80% 实证分位带"
    else:
        band_low = round(price * (1 - 1.2816 * sigma_d * math.sqrt(bars)), 2)
        band_high = round(price * (1 + 1.2816 * sigma_d * math.sqrt(bars)), 2)
        band_label = "80% 正态波动带"

    return {
        "horizon_label": horizon_label,
        "bars": bars,
        "score": score,
        "probabilities": {"bull": bull_p, "base": base_p, "bear": bear_p},
        "rule_probabilities": {"bull": rule_bull, "base": rule_base, "bear": rule_bear},
        "prob_method": prob_method,
        "empirical": empirical,
        "factors": factors,
        "agreement_pct": agreement_pct,
        "confidence_label": conf_label,
        "scenarios": scenarios,
        "expected_move_pct": round(em_pct, 2),
        "band80_low": band_low,
        "band80_high": band_high,
        "band_label": band_label,
        "posture": posture,
        "risk_per_trade_pct": risk_pct,
        "gross_exposure_range": exposure,
        "watch_levels": {
            "bull_trigger": bull_trigger,
            "bear_trigger": bear_trigger,
            "bull_invalidation": bull_inval,
            "bear_invalidation": bear_inval,
            "support": s1,
            "resistance": r1,
            "bull_target": bull_target,
            "bear_target": bear_target,
        },
    }


def _position_posture(score: int, tech: dict, macro_overlay: dict) -> Tuple[str, float, str]:
    vix = _safe_float(macro_overlay.get("vix_value"), 18.0)
    if score >= 30 and vix < 25:
        return "顺势进取（分批确认）", 1.0, "70%–85%"
    if score >= 10:
        return "中性偏多（回踩优先）", 0.8, "55%–70%"
    if score > -15:
        return "中性均衡（控制交易频率）", 0.6, "45%–60%"
    if score > -30:
        return "谨慎偏防御（压缩 Beta）", 0.45, "30%–45%"
    return "严格防守（优先控制回撤）", 0.35, "15%–30%"


def _build_ratio_signal(num_df: pd.DataFrame, den_df: pd.DataFrame, pair_label: str, bull_desc: str, bear_desc: str) -> dict:
    if num_df is None or num_df.empty or den_df is None or den_df.empty:
        return {"ok": False, "pair": pair_label}
    aligned = pd.concat([num_df["close"].rename("n"), den_df["close"].rename("d")], axis=1).dropna()
    if len(aligned) < 22:
        return {"ok": False, "pair": pair_label}
    ratio = aligned["n"].astype(float) / aligned["d"].astype(float)
    last = _safe_float(ratio.iloc[-1])
    d5 = _safe_float(ratio.iloc[-6]) if len(ratio) >= 6 else _safe_float(ratio.iloc[0])
    d21 = _safe_float(ratio.iloc[-22]) if len(ratio) >= 22 else _safe_float(ratio.iloc[0])
    ma20 = _safe_float(ratio.tail(20).mean())
    chg5 = round((last / d5 - 1.0) * 100.0, 2) if d5 > 0 else 0.0
    chg21 = round((last / d21 - 1.0) * 100.0, 2) if d21 > 0 else 0.0
    vs_ma20 = round((last / ma20 - 1.0) * 100.0, 2) if ma20 > 0 else 0.0
    if vs_ma20 > 0.35 and chg5 >= 0:
        status, tone = bull_desc, "bull"
    elif vs_ma20 < -0.35 and chg5 <= 0:
        status, tone = bear_desc, "bear"
    else:
        status, tone = "中性拉锯", "neutral"
    return {
        "ok": True,
        "pair": pair_label,
        "ratio": round(last, 4),
        "chg_5d_pct": chg5,
        "chg_21d_pct": chg21,
        "vs_ma20_pct": vs_ma20,
        "status": status,
        "tone": tone,
    }


def _build_macro_overlay(
    tnx: pd.DataFrame,
    vix: pd.DataFrame,
    vix3m: pd.DataFrame,
    hyg: pd.DataFrame,
    ief: pd.DataFrame,
    rsp: pd.DataFrame,
    spy: pd.DataFrame,
) -> Tuple[dict, dict, dict, dict]:
    macro: dict = {"ok": False}
    vix_info: dict = {"ok": False}
    tilt = 0.0
    summary_parts = []

    if tnx is not None and len(tnx) >= 22:
        c = tnx["close"].astype(float).dropna()
        last = _safe_float(c.iloc[-1])
        prev = _safe_float(c.iloc[-2])
        d5 = _safe_float(c.iloc[-6])
        d21 = _safe_float(c.iloc[-22])
        chg_bps = round((last - prev) * 100.0, 1)
        chg5_bps = round((last - d5) * 100.0, 1)
        chg1m_bps = round((last - d21) * 100.0, 1)
        label = "高利率压制" if last >= 4.75 else ("中性偏紧" if last >= 4.3 else ("中性舒适" if last >= 3.8 else "相对宽松"))
        mom = "快速上行" if chg5_bps >= 12 else ("明显回落" if chg5_bps <= -12 else "高位震荡" if last >= 4.5 else "温和波动")
        if last >= 4.75 or (last >= 4.3 and chg5_bps >= 12):
            tilt -= 5
        elif last < 4.3 and chg5_bps <= 5:
            tilt += 4
        macro = {
            "ok": True,
            "yield_pct": round(last, 3),
            "change_bps": chg_bps,
            "chg_5d_bps": chg5_bps,
            "chg_1m_bps": chg1m_bps,
            "label": label,
            "momentum": mom,
            "as_of": str(c.index[-1])[:10],
        }
        summary_parts.append(f"10Y {last:.2f}%（{label}·{mom}）")

    term_ratio = None
    term_label = None
    if vix is not None and len(vix) >= 20:
        c = vix["close"].astype(float).dropna()
        last = _safe_float(c.iloc[-1])
        prev = _safe_float(c.iloc[-2])
        ma20 = _safe_float(c.tail(20).mean())
        percentile = round(float((c <= last).mean()) * 100.0, 0)
        label = "恐慌偏高" if last >= 25 else ("波动升温" if last >= 18 else ("温和" if last >= 14 else "自满区"))
        if vix3m is not None and len(vix3m) >= 5:
            v3m = _safe_float(vix3m["close"].astype(float).dropna().iloc[-1])
            if v3m > 0:
                term_ratio = round(last / v3m, 3)
                if term_ratio >= 1.0:
                    term_label = "倒挂/贴水（短期恐慌）"
                    tilt -= 4
                elif term_ratio <= 0.90:
                    term_label = "升水/陡峭（恐慌退潮）"
                    tilt += 2
                else:
                    term_label = "结构平稳"
        if last >= 25:
            tilt -= 8
        elif last >= 20:
            tilt -= 4
        elif last >= 14:
            tilt += 4
        vix_info = {
            "ok": True,
            "value": round(last, 2),
            "change": round(last - prev, 2),
            "ma20": round(ma20, 2),
            "percentile_1y": percentile,
            "label": label,
            "term_ratio": term_ratio,
            "term_label": term_label,
            "as_of": str(c.index[-1])[:10],
        }
        term_str = f" · VIX/VIX3M {term_ratio:.2f}" if term_ratio is not None else ""
        summary_parts.append(f"VIX {last:.2f}（{label}{term_str}）")

    credit = _build_ratio_signal(hyg, ief, "HYG/IEF", "信用扩张（偏好↑）", "信用收紧（警惕利差）")
    breadth = _build_ratio_signal(rsp, spy, "RSP/SPY", "广度扩散（健康）", "巨头抱团（分化）")
    if credit.get("ok"):
        if credit["tone"] == "bull":
            tilt += 2
        elif credit["tone"] == "bear":
            tilt -= 3
    if breadth.get("ok"):
        if breadth["tone"] == "bull":
            tilt += 1.5
        elif breadth["tone"] == "bear":
            tilt -= 1.5

    regime = {"credit": credit, "breadth": breadth}
    overlay = {
        "tilt": max(-14.0, min(10.0, round(tilt, 1))),
        "summary": "；".join(summary_parts) or "跨资产数据部分缺失",
        "vix_value": vix_info.get("value"),
        "rf_ann": (_safe_float(macro.get("yield_pct"), 4.5) / 100.0) if macro.get("ok") else 0.045,
    }
    return macro, vix_info, overlay, regime


def _build_corr_matrix(hist_map: Dict[str, pd.DataFrame], symbol: str) -> dict:
    """计算近 60 个交易日跨资产收益相关性矩阵 + 自动标注宏观状态。"""
    assets = list(dict.fromkeys(([symbol] if symbol not in ("SPY", "QQQ", "TLT", "GLD", "DX-Y.NYB") else []) + ["SPY", "QQQ", "TLT", "GLD", "DX-Y.NYB"]))
    series = {}
    for sym in assets:
        df = hist_map.get(sym)
        if df is not None and len(df) >= 30:
            series[sym] = df["close"].astype(float).pct_change()
    if len(series) < 3:
        return {"ok": False, "symbols": [], "matrix": [], "regime_note": "样本不足"}
    rets_df = pd.DataFrame(series).dropna().tail(60)
    if len(rets_df) < 20:
        return {"ok": False, "symbols": [], "matrix": [], "regime_note": "样本不足"}
    corr_df = rets_df.corr().round(2)
    syms = list(corr_df.columns)
    matrix = [[round(_safe_float(corr_df.loc[r, c]), 2) for c in syms] for r in syms]

    notes = []
    if "SPY" in syms and "TLT" in syms:
        st = _safe_float(corr_df.loc["SPY", "TLT"])
        if st >= 0.35:
            notes.append("股债正相关（利率主导·防股债双杀）")
        elif st <= -0.25:
            notes.append("股债负相关（国债对冲有效）")
    if "SPY" in syms and "DX-Y.NYB" in syms:
        sd = _safe_float(corr_df.loc["SPY", "DX-Y.NYB"])
        if sd <= -0.35:
            notes.append("强美元抽水效应明显")
    if "SPY" in syms and "GLD" in syms:
        sg = _safe_float(corr_df.loc["SPY", "GLD"])
        if sg <= -0.25:
            notes.append("黄金体现避险属性")
    return {
        "ok": True,
        "window_days": int(len(rets_df)),
        "symbols": syms,
        "labels": {"DX-Y.NYB": "DXY", **{s: s for s in syms if s != "DX-Y.NYB"}},
        "matrix": matrix,
        "regime_note": "；".join(notes) or "跨资产相关性处于中性轮动状态",
    }


def _analyze_sectors_batch(spy_df: pd.DataFrame) -> dict:
    symbols = [s[0] for s in SECTOR_ETFS]
    spy_c = spy_df["close"].astype(float).dropna()
    spy_d5 = _safe_float(spy_c.iloc[-6]) if len(spy_c) >= 6 else _safe_float(spy_c.iloc[0])
    spy_d21 = _safe_float(spy_c.iloc[-22]) if len(spy_c) >= 22 else _safe_float(spy_c.iloc[0])
    spy_last = _safe_float(spy_c.iloc[-1])
    spy_ret_5d = (spy_last / spy_d5 - 1.0) * 100.0 if spy_d5 > 0 else 0.0
    spy_ret_21d = (spy_last / spy_d21 - 1.0) * 100.0 if spy_d21 > 0 else 0.0

    data = None
    try:
        data = yf.download(
            tickers=" ".join(symbols),
            period="3mo",
            interval="1d",
            auto_adjust=True,
            group_by="ticker",
            threads=True,
            progress=False,
        )
    except Exception:
        data = None

    rows = []
    for sym, name, style in SECTOR_ETFS:
        df = None
        if data is not None and not data.empty:
            try:
                if isinstance(data.columns, pd.MultiIndex) and sym in data.columns.get_level_values(0):
                    df = data[sym].dropna(subset=["Close"])
                elif not isinstance(data.columns, pd.MultiIndex):
                    df = data.dropna(subset=["Close"])
            except Exception:
                df = None
        if df is None or len(df) < 6:
            df = _fetch_history(sym, "3mo", "1d")
        close_col = "Close" if (df is not None and "Close" in df.columns) else "close"
        if df is None or len(df) < 2 or close_col not in df.columns:
            continue
        c = df[close_col].dropna().astype(float)
        last = _safe_float(c.iloc[-1])
        prev = _safe_float(c.iloc[-2])
        d5 = _safe_float(c.iloc[-6]) if len(c) >= 6 else _safe_float(c.iloc[0])
        d21 = _safe_float(c.iloc[-22]) if len(c) >= 22 else _safe_float(c.iloc[0])
        chg1 = round((last / prev - 1) * 100.0, 2) if prev > 0 else 0.0
        chg5 = round((last / d5 - 1) * 100.0, 2) if d5 > 0 else 0.0
        chg21 = round((last / d21 - 1) * 100.0, 2) if d21 > 0 else 0.0
        rs5 = round(chg5 - spy_ret_5d, 2)
        rs21 = round(chg21 - spy_ret_21d, 2)
        rs_mom = round(rs5 - rs21 * (5.0 / 21.0), 2)
        if rs21 >= 0 and rs_mom >= 0:
            quad = "leading"
        elif rs21 >= 0 and rs_mom < 0:
            quad = "weakening"
        elif rs21 < 0 and rs_mom < 0:
            quad = "lagging"
        else:
            quad = "improving"
        rows.append({
            "symbol": sym,
            "name": name,
            "style": style,
            "chg_1d": chg1,
            "chg_5d": chg5,
            "chg_21d": chg21,
            "rs_5d": rs5,
            "rs_21d": rs21,
            "rs_mom": rs_mom,
            "quadrant": quad,
            "composite": round(chg5 * 0.6 + chg21 * 0.4, 2),
        })

    rows.sort(key=lambda r: r["composite"], reverse=True)
    leaders = rows[:3]
    laggards = list(reversed(rows[-3:])) if len(rows) >= 3 else []
    off = sum(1 for r in leaders if r["style"] == "offensive")
    cyc = sum(1 for r in leaders if r["style"] == "cyclical")
    dfn = sum(1 for r in leaders if r["style"] == "defensive")
    if off >= 2:
        style = "进攻/科技成长主导"
    elif cyc >= 2:
        style = "顺周期扩散"
    elif dfn >= 2:
        style = "防御板块占优"
    else:
        style = "板块轮动/风格分化"
    return {
        "rows": rows,
        "leaders": leaders,
        "laggards": laggards,
        "style_summary": style,
        "as_of": datetime.now().strftime("%Y-%m-%d"),
    }


def _classify_news(title: str) -> Tuple[str, str]:
    """中文主题与情绪标签清洗。"""
    tl = title.lower()
    if any(k in tl for k in ("fed", "fomc", "powell", "rate hike", "rate cut", "interest rate", "central bank", "monetary")):
        topic = "美联储/利率"
    elif any(k in tl for k in ("treasury", "yield", "bond", "10-year", "auction", "deficit")):
        topic = "美债/收益率"
    elif any(k in tl for k in ("tariff", "trade war", "cpi", "ppi", "inflation", "payroll", "jobs", "gdp", "recession", "economy")):
        topic = "经济/关税"
    elif any(k in tl for k in ("earnings", "revenue", "guidance", "eps", "quarterly")):
        topic = "财报/业绩"
    elif any(k in tl for k in ("ai", "nvidia", "chip", "semiconductor", "nasdaq", "tech", "apple", "microsoft", "meta", "google")):
        topic = "AI/科技"
    else:
        topic = "市场/动态"

    tight = any(k in tl for k in ("hike", "hawkish", "tighten", "surge", "jump", "hot inflation", "higher for longer", "selloff", "plunge", "tumble", "recession", "risk", "concern", "cut forecast", "miss"))
    loose = any(k in tl for k in ("cut", "dovish", "ease", "cool", "rally", "soar", "beat", "upgrade", "record high", "rebound", "bullish", "strong demand"))
    if tight and not loose:
        tone = "偏紧/利空"
    elif loose and not tight:
        tone = "偏松/利多"
    else:
        tone = "中性"
    return topic, tone


def _extract_news(entry: dict, fallback_sym: str) -> Optional[dict]:
    if not isinstance(entry, dict):
        return None
    content = entry.get("content") if isinstance(entry.get("content"), dict) else entry
    title = str(content.get("title") or "").strip()
    if not title:
        return None
    tl = title.lower()
    if any(p in tl for p in _NEWS_NOISE_PATTERNS):
        return None
    provider = content.get("provider")
    publisher = provider.get("displayName") if isinstance(provider, dict) else (content.get("publisher") or "Market News")
    canonical = content.get("canonicalUrl")
    link = canonical.get("url") if isinstance(canonical, dict) else (content.get("link") or "")
    raw_time = content.get("pubDate") or content.get("providerPublishTime")
    pub_str = ""
    ts_num = 0
    if isinstance(raw_time, (int, float)) and raw_time > 0:
        ts_num = int(raw_time)
        pub_str = datetime.fromtimestamp(raw_time).strftime("%m-%d %H:%M")
    elif isinstance(raw_time, str) and len(raw_time) >= 10:
        pub_str = raw_time[:16].replace("T", " ")
    topic, tone = _classify_news(title)
    return {
        "symbol": fallback_sym,
        "title": title,
        "topic": topic,
        "tone": tone,
        "publisher": str(publisher or "Market News"),
        "link": str(link or ""),
        "published_at": pub_str,
        "_ts": ts_num,
    }


def _fetch_context_news(symbols: List[str]) -> List[dict]:
    out = []
    seen = set()
    with ThreadPoolExecutor(max_workers=4) as pool:
        futs = {pool.submit(lambda s: list(yf.Ticker(s).news or []), s): s for s in symbols[:4]}
        for fut in as_completed(futs):
            sym = futs[fut]
            try:
                for entry in fut.result(timeout=2):
                    item = _extract_news(entry, sym)
                    if item and item["title"].lower() not in seen:
                        seen.add(item["title"].lower())
                        out.append(item)
            except Exception:
                continue
    out.sort(key=lambda x: x.get("_ts", 0), reverse=True)
    cleaned = []
    for item in out[:8]:
        item.pop("_ts", None)
        cleaned.append(item)
    return cleaned


def _fetch_target_earnings(symbol: str) -> List[dict]:
    etf_like = {"SPY", "QQQ", "QQQM", "SPYM", "GLDM", "GLD", "TLT", "IWM", "DIA", "VOO", "VTI"}
    base = [] if symbol in etf_like else [symbol]
    candidates = list(dict.fromkeys(base + ["NVDA", "AAPL", "MSFT"]))
    pool = ThreadPoolExecutor(max_workers=4)
    futures = {}

    def worker(sym: str) -> Optional[dict]:
        cal = yf.Ticker(sym).calendar
        if not cal:
            return None
        raw_dates = None
        if isinstance(cal, dict):
            raw_dates = cal.get("Earnings Date")
        elif hasattr(cal, "loc") and "Earnings Date" in getattr(cal, "index", []):
            raw_dates = cal.loc["Earnings Date"].tolist()
        if not raw_dates:
            return None
        if not isinstance(raw_dates, (list, tuple)):
            raw_dates = [raw_dates]
        today = date.today()
        for d in raw_dates:
            try:
                dd = d.date() if isinstance(d, datetime) else (d if isinstance(d, date) else datetime.strptime(str(d)[:10], "%Y-%m-%d").date())
            except Exception:
                continue
            days = (dd - today).days
            if 0 <= days <= 90:
                return {"symbol": sym, "date": dd.isoformat(), "days_away": days}
        return None

    out = []
    try:
        futures = {pool.submit(worker, s): s for s in candidates}
        for fut in as_completed(futures, timeout=6):
            try:
                r = fut.result(timeout=0.2)
                if r:
                    out.append(r)
            except Exception:
                continue
    except FuturesTimeoutError:
        pass
    finally:
        pool.shutdown(wait=False, cancel_futures=True)
    out.sort(key=lambda x: x["days_away"])
    return out


def _build_brief(scope: str, symbol: str, market_pack: Optional[dict], asset_pack: Optional[dict], cross: dict, horizon_key: str) -> dict:
    horizon_label = HORIZONS[horizon_key][0]
    paragraphs = []
    cross_parts = []
    m = cross.get("macro") or {}
    v = cross.get("vix") or {}
    reg = cross.get("regime") or {}
    sec = cross.get("sectors") or {}
    if m.get("ok"):
        cross_parts.append(f"10Y 美债 {m['yield_pct']:.2f}%（{m['label']}，5D {m['chg_5d_bps']:+.1f}bp）")
    if v.get("ok"):
        term = f"，VIX/VIX3M {v['term_ratio']:.2f}" if v.get("term_ratio") is not None else ""
        cross_parts.append(f"VIX {v['value']:.2f}（{v['label']}·1年分位 {v['percentile_1y']:.0f}%{term}）")
    if (reg.get("credit") or {}).get("ok"):
        cr = reg["credit"]
        cross_parts.append(f"信用 HYG/IEF {cr['status']}（5D {cr['chg_5d_pct']:+.2f}%）")
    if (reg.get("breadth") or {}).get("ok"):
        br = reg["breadth"]
        cross_parts.append(f"广度 RSP/SPY {br['status']}（5D {br['chg_5d_pct']:+.2f}%）")
    if sec.get("style_summary"):
        lead = "、".join(f"{r['name']}" for r in (sec.get("leaders") or [])[:2]) or "--"
        cross_parts.append(f"主线【{sec['style_summary']}·{lead}】")
    paragraphs.append(f"【宏观体制与广度】{'；'.join(cross_parts) if cross_parts else '跨资产数据部分暂缺。'}")

    main_pack = asset_pack or market_pack
    if main_pack:
        r = main_pack["review"]
        o = main_pack["outlook"]
        kp = r.get("kpis") or {}
        probs = o["probabilities"]
        sc_bull = next(s for s in o["scenarios"] if s["key"] == "bull")
        sc_bear = next(s for s in o["scenarios"] if s["key"] == "bear")
        emp = o.get("empirical") or {}
        emp_note = f"（已结合近 2 年 {emp['sample_n']} 个相似状态样本校准）" if emp.get("ok") else ""
        sh_txt = f"Sharpe {kp['sharpe']:.2f} / " if kp.get("sharpe") is not None else ""
        paragraphs.append(
            f"【{main_pack['symbol']} 核心结论】{r['label']} {r['return_pct']:+.2f}%（{sh_txt}95% VaR {kp.get('var_95_pct', '--')}%），"
            f"{horizon_label}偏多 {probs['bull']}% / 基准 {probs['base']}% / 偏空 {probs['bear']}%{emp_note}，"
            f"仓位姿态【{o['posture']}】（参考敞口 {o['gross_exposure_range']}）。"
        )
        paragraphs.append(
            f"【触发与认错位】向上突破看 ${o['watch_levels']['bull_trigger']:.2f}（目标 ${sc_bull['target']:.2f}），"
            f"向下失守警戒 ${o['watch_levels']['bear_trigger']:.2f}（目标 ${sc_bear['target']:.2f}）；"
            f"{o.get('band_label', '80%区间')} ${o['band80_low']:.2f}–${o['band80_high']:.2f}。"
        )

    if market_pack and asset_pack:
        headline = f"{horizon_label} PM 决策：大盘【{market_pack['outlook']['posture']}】 / {asset_pack['symbol']}【{asset_pack['outlook']['posture']}】"
    elif main_pack:
        headline = f"{horizon_label} PM 决策：{main_pack['outlook']['posture']}"
    else:
        headline = "等待数据完整后生成观点"
    return {"headline": headline, "paragraphs": paragraphs}


def run_outlook_analysis(symbol: str = "QQQ", scope: str = "both", review: str = "1m", horizon: str = "1m", force_refresh: bool = False) -> dict:
    """生成机构级（华尔街投委会标准）区间复盘与多情景前瞻预判。"""
    symbol = _norm_symbol(symbol)
    scope = scope if scope in ("market", "symbol", "both") else "both"
    review = review if review in REVIEWS else "1m"
    horizon = horizon if horizon in HORIZONS else "1m"

    cache_key = (symbol, scope, review, horizon)
    now = time.time()
    with _CACHE_LOCK:
        cached = _CACHE.get(cache_key)
        if cached and not force_refresh and (now - cached[0]) < _CACHE_TTL:
            payload = dict(cached[1])
            payload["cached"] = True
            return payload

    symbols_periods = [
        ("SPY", "2y"),
        ("QQQ", "2y"),
        ("^TNX", "1y"),
        ("^VIX", "1y"),
        ("^VIX3M", "6mo"),
        ("HYG", "6mo"),
        ("IEF", "6mo"),
        ("RSP", "6mo"),
        ("DX-Y.NYB", "6mo"),
        ("TLT", "6mo"),
        ("GLD", "6mo"),
    ]
    if symbol not in ("SPY", "QQQ"):
        symbols_periods.append((symbol, "2y"))

    hist_map = _fetch_many_daily(symbols_periods)
    bench_df = hist_map.get("SPY", pd.DataFrame())
    if bench_df.empty or len(bench_df) < 60:
        raise RuntimeError("未能获取标普500基准历史数据，请稍后重试")

    qqq_df = hist_map.get("QQQ", pd.DataFrame())
    tnx_df = hist_map.get("^TNX", pd.DataFrame())
    vix_df = hist_map.get("^VIX", pd.DataFrame())
    vix3m_df = hist_map.get("^VIX3M", pd.DataFrame())

    macro, vix_info, macro_overlay, regime = _build_macro_overlay(
        tnx_df, vix_df, vix3m_df,
        hist_map.get("HYG", pd.DataFrame()),
        hist_map.get("IEF", pd.DataFrame()),
        hist_map.get("RSP", pd.DataFrame()),
        bench_df,
    )
    spy_tech = _technical_snapshot(bench_df)
    sectors = _analyze_sectors_batch(bench_df)
    corr_matrix = _build_corr_matrix(hist_map, symbol)

    aux_assets = {}
    for sym in ("DX-Y.NYB", "GLD", "TLT"):
        df_aux = hist_map.get(sym, pd.DataFrame())
        if df_aux is not None and not df_aux.empty:
            c = df_aux["close"].astype(float)
            last = _safe_float(c.iloc[-1])
            prev = _safe_float(c.iloc[-2]) if len(c) >= 2 else last
            d5 = _safe_float(c.iloc[-6]) if len(c) >= 6 else _safe_float(c.iloc[0])
            aux_assets[sym] = {
                "price": round(last, 2),
                "chg_1d_pct": round((last / prev - 1) * 100.0, 2) if prev > 0 else 0.0,
                "chg_5d_pct": round((last / d5 - 1) * 100.0, 2) if d5 > 0 else 0.0,
            }

    cross = {
        "macro": macro,
        "vix": vix_info,
        "regime": regime,
        "macro_overlay": macro_overlay,
        "corr_matrix": corr_matrix,
        "sectors": sectors,
        "aux_assets": aux_assets,
        "catalysts": _fetch_context_news(list(dict.fromkeys(["SPY", "QQQ", symbol]))),
        "upcoming_earnings": _fetch_target_earnings(symbol),
    }

    rf_ann = _safe_float(macro_overlay.get("rf_ann"), 0.045)

    def make_pack(sym: str, label: str, df: pd.DataFrame, tech: dict) -> dict:
        smc = _smc_context(df)
        levels = _build_levels(df, smc, tech)
        review_pack = _build_review(sym, label, df, bench_df, qqq_df, review, smc, tech, levels, rf_ann=rf_ann)
        outlook_pack = _build_outlook(sym, df, smc, tech, levels, review_pack, horizon, macro_overlay)
        stress_tests = _build_stress_test(sym, df, bench_df, tnx_df, vix_df, review_pack.get("beta", 1.0))
        return {
            "symbol": sym,
            "label": label,
            "as_of": pd.Timestamp(df.index[-1]).strftime("%Y-%m-%d"),
            "smc": {"trend": smc["trend"], "dealing_range": smc["dealing_range"]},
            "tech": tech,
            "levels": levels,
            "review": review_pack,
            "outlook": outlook_pack,
            "stress_tests": stress_tests,
        }

    market_pack = None
    asset_pack = None
    if scope in ("market", "both"):
        market_pack = make_pack("SPY", "大盘市场 · 标普500（SPY）", bench_df, spy_tech)

    if scope == "symbol":
        if symbol == "SPY":
            asset_pack = make_pack("SPY", "大盘市场 · 标普500（SPY）", bench_df, spy_tech)
        else:
            df_a = hist_map.get(symbol, pd.DataFrame())
            if df_a is None or len(df_a) < 60:
                raise RuntimeError(f"未能获取 {symbol} 足够历史数据，请检查代码")
            asset_pack = make_pack(symbol, f"{symbol}（{_LABELS.get(symbol, '标的资产')}）", df_a, _technical_snapshot(df_a))
    elif scope == "both" and symbol != "SPY":
        df_a = hist_map.get(symbol, pd.DataFrame())
        if df_a is None or len(df_a) < 60:
            raise RuntimeError(f"未能获取 {symbol} 足够历史数据，请检查代码")
        asset_pack = make_pack(symbol, f"{symbol}（{_LABELS.get(symbol, '标的资产')}）", df_a, _technical_snapshot(df_a))

    brief = _build_brief(scope, symbol, market_pack, asset_pack, cross, horizon)
    payload = {
        "ok": True,
        "cached": False,
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "symbol": symbol,
        "scope": scope,
        "review_key": review,
        "horizon_key": horizon,
        "horizon_label": HORIZONS[horizon][0],
        "brief": brief,
        "cross": cross,
        "market": market_pack,
        "asset": asset_pack,
        "disclaimer": "本报告基于历史价格、宏观、广度、信用与波动率期限结构的量化情景模型，非确定性预测，不构成投资建议。",
    }
    with _CACHE_LOCK:
        if len(_CACHE) >= _MAX_CACHE:
            oldest_key = min(_CACHE.keys(), key=lambda k: _CACHE[k][0])
            _CACHE.pop(oldest_key, None)
        _CACHE[cache_key] = (now, payload)
    return dict(payload)
