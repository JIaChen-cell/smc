import threading
import time
from datetime import datetime

import pandas as pd
import yfinance as yf

from app.config import SMCAnalyzer, TIMEFRAME_CONFIG
from app.strategy import format_ts, generate_trading_plan_and_stats

# 标普 500 前 100 大高流动性核心权重股池
SP500_POOL = [
    "AAPL", "MSFT", "NVDA", "AMZN", "META", "AVGO", "GOOGL", "TSLA", "BRK-B", "LLY",
    "WMT", "MU", "AMD", "JPM", "V", "JNJ", "XOM", "MA", "ABBV", "COST",
    "CSCO", "PG", "CVX", "KO", "PLTR", "PANW", "ORCL", "MRK", "GE", "HD",
    "UNH", "BAC", "PM", "RTX", "TMO", "INTC", "IBM", "AMGN", "MS", "TXN",
    "CAT", "NFLX", "CRWD", "AMAT", "LRCX", "GS", "LIN", "WFC", "DIS", "GEV",
    "DELL", "VZ", "MCD", "AXP", "GILD", "PEP", "KLAC", "APH", "ABT", "C",
    "QCOM", "NEE", "BLK", "UNP", "ADI", "DE", "WELL", "LOW", "SPGI", "ISRG",
    "SYK", "HON", "T", "BA", "NOW", "INTU", "BKNG", "PFE", "SCHW", "ADP",
    "MDLZ", "TJX", "VRTX", "SO", "DUK", "CME", "CB", "ZTS", "LMT", "MMC",
    "CI", "BMY", "BDX", "CL", "EOG", "SLB", "FCX", "NEM", "NSC", "PYPL",
]

_CACHE_LOCK = threading.Lock()
_LAST_SCAN_CACHE = None
_YF_LOCK = threading.Lock()


def get_cached_scan():
    """返回最近一次缓存的标普500扫描结果"""
    with _CACHE_LOCK:
        return _LAST_SCAN_CACHE


def _normalize_single_df(raw_df: pd.DataFrame, interval: str):
    """清洗单个标的 OHLC DataFrame 并按需合成为 4H K线"""
    if raw_df is None or raw_df.empty:
        return None

    df = raw_df.copy()
    if isinstance(df.columns, pd.MultiIndex):
        df.columns = df.columns.get_level_values(0)
    df.columns = [str(c).lower() for c in df.columns]

    needed = ["open", "high", "low", "close"]
    if not all(col in df.columns for col in needed):
        return None

    df = df[needed].dropna()
    if len(df) < 25:
        return None

    if interval.lower() == "4h":
        df["trade_date"] = df.index.date
        df["bar_group"] = df.groupby("trade_date").cumcount() // 4
        df_4h = df.groupby(["trade_date", "bar_group"]).agg(
            timestamp=("open", lambda x: x.index[0]),
            open=("open", "first"),
            high=("high", "max"),
            low=("low", "min"),
            close=("close", "last"),
        )
        df = df_4h.set_index("timestamp")[needed]

    return df if len(df) >= 20 else None


def _fetch_batch_ohlc(symbols: list, period: str, interval: str, chunk_size: int = 25) -> tuple:
    """使用 yfinance 单线程批量拉取多只美股 K 线，避免并发串台和 429 限流"""
    fetch_interval = "1h" if interval.lower() == "4h" else interval
    data_map = {}
    errors = []

    for i in range(0, len(symbols), chunk_size):
        chunk = symbols[i: i + chunk_size]
        try:
            with _YF_LOCK:
                raw = yf.download(
                    chunk,
                    period=period,
                    interval=fetch_interval,
                    group_by="ticker",
                    threads=False,
                    progress=False,
                    auto_adjust=True,
                )
        except Exception as exc:
            for sym in chunk:
                errors.append({"symbol": sym, "error": str(exc)})
            continue

        if raw is None or raw.empty:
            for sym in chunk:
                errors.append({"symbol": sym, "error": "返回空数据"})
            continue

        if len(chunk) == 1:
            sym = chunk[0]
            df_clean = _normalize_single_df(raw, interval)
            if df_clean is not None:
                data_map[sym] = df_clean
            else:
                errors.append({"symbol": sym, "error": "有效K线不足"})
            continue

        top_level = set(raw.columns.get_level_values(0)) if isinstance(raw.columns, pd.MultiIndex) else set()
        for sym in chunk:
            if sym not in top_level:
                errors.append({"symbol": sym, "error": "未返回该标的"})
                continue
            try:
                sub = raw[sym]
                df_clean = _normalize_single_df(sub, interval)
                if df_clean is not None:
                    data_map[sym] = df_clean
                else:
                    errors.append({"symbol": sym, "error": "有效K线不足"})
            except Exception as exc:
                errors.append({"symbol": sym, "error": str(exc)})

        if i + chunk_size < len(symbols):
            time.sleep(0.25)

    return data_map, errors


def _analyze_df(symbol: str, df_ohlc: pd.DataFrame, interval: str, swing_len: int, fvg_threshold: float):
    """对单只标的 DataFrame 执行 SMC 分析并提取主推计划指标"""
    analyzer = SMCAnalyzer(df=df_ohlc, swing_length=swing_len, fvg_min_size_pct=fvg_threshold)
    analyzer.run_analysis()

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

    if len(candles) < 20:
        return None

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

    plan_pack = generate_trading_plan_and_stats(analyzer, candles, swings, structures, fvgs)
    primary = plan_pack.get("primary_plan")
    bt = plan_pack.get("backtest", {})
    if not primary:
        return None

    latest_close = candles[-1]["close"]
    prev_close = candles[-2]["close"] if len(candles) >= 2 else latest_close
    change_pct = ((latest_close - prev_close) / prev_close * 100.0) if prev_close else 0.0

    entry_low = float(primary["entry_low"])
    entry_high = float(primary["entry_high"])
    entry_opt = float(primary["entry_optimal"])

    in_zone = entry_low <= latest_close <= entry_high
    if in_zone:
        dist_pct = 0.0
    elif latest_close < entry_low:
        dist_pct = (entry_low - latest_close) / max(latest_close, 1e-4) * 100.0
    else:
        dist_pct = (latest_close - entry_high) / max(latest_close, 1e-4) * 100.0

    return {
        "symbol": symbol,
        "price": round(latest_close, 2),
        "change_pct": round(change_pct, 2),
        "trend": analyzer.current_trend,
        "side": primary["side"],
        "setup_source": primary["setup_source"],
        "entry_low": round(entry_low, 2),
        "entry_high": round(entry_high, 2),
        "entry_opt": round(entry_opt, 2),
        "sl": round(float(primary["stop_loss"]), 2),
        "tp1": round(float(primary["tp1"]), 2),
        "tp2": round(float(primary["tp2"]), 2),
        "rr_ratio": primary["rr_ratio"],
        "risk_pct": primary["risk_pct"],
        "estimated_win_rate": primary["estimated_win_rate"],
        "overall_wr_15": bt.get("overall_wr_15", 0.0),
        "fvg_wr_15": bt.get("fvg_wr_15", 0.0),
        "ifvg_wr_15": bt.get("ifvg_wr_15", 0.0),
        "expectancy_r": bt.get("expectancy_r", 0.0),
        "total_samples": bt.get("total_samples", 0),
        "dist_pct": round(dist_pct, 2),
        "in_zone": in_zone,
        "trigger_condition": primary["trigger_condition"],
    }


def scan_sp500(
    interval: str = "4h",
    pool_size: int = 30,
    max_dist: float = 3.0,
    min_wr: float = 50.0,
    swing_length: int = 4,
    min_fvg: float = -1.0,
) -> dict:
    """批量拉取标普500高流动性权重股，筛选靠近入场区且胜率较高的 SMC 交易机会"""
    t0 = time.time()
    interval = interval.strip().lower() if interval in TIMEFRAME_CONFIG else "4h"
    period, default_fvg = TIMEFRAME_CONFIG[interval]
    fvg_threshold = min_fvg if min_fvg >= 0 else default_fvg
    swing_len = max(2, min(15, int(swing_length)))
    pool_n = max(5, min(len(SP500_POOL), int(pool_size)))
    symbols = SP500_POOL[:pool_n]

    data_map, errors = _fetch_batch_ohlc(symbols, period, interval, chunk_size=25)

    all_items = []
    for sym in symbols:
        df_ohlc = data_map.get(sym)
        if df_ohlc is None:
            continue
        try:
            item = _analyze_df(sym, df_ohlc, interval, swing_len, fvg_threshold)
            if item:
                all_items.append(item)
        except Exception as exc:
            errors.append({"symbol": sym, "error": str(exc)})

    filtered = []
    for item in all_items:
        if item["estimated_win_rate"] < min_wr:
            continue
        if max_dist > 0 and item["dist_pct"] > max_dist:
            continue
        filtered.append(item)

    filtered.sort(
        key=lambda x: (
            0 if x["in_zone"] else 1,
            -x["estimated_win_rate"],
            -x["expectancy_r"],
            x["dist_pct"],
        )
    )

    elapsed = round(time.time() - t0, 2)
    payload = {
        "ok": True,
        "interval": interval,
        "pool_size": pool_n,
        "max_dist": max_dist,
        "min_wr": min_wr,
        "swing_length": swing_len,
        "scanned_count": len(all_items),
        "failed_count": len(errors),
        "matched_count": len(filtered),
        "in_zone_count": sum(1 for x in filtered if x["in_zone"]),
        "elapsed_sec": elapsed,
        "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "results": filtered,
        "errors": errors[:10],
    }

    with _CACHE_LOCK:
        global _LAST_SCAN_CACHE
        _LAST_SCAN_CACHE = payload

    return payload
