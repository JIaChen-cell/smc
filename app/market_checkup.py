import math
import threading
import time
from datetime import datetime
from typing import Dict, List, Optional, Tuple

import pandas as pd
import yfinance as yf

_CHECKUP_CACHE_LOCK = threading.Lock()
_CHECKUP_CACHE: Optional[dict] = None
_CHECKUP_CACHE_TS: float = 0.0
_CACHE_TTL_SECONDS = 600  # 10 分钟缓存

SECTOR_ETFS: List[Tuple[str, str, str]] = [
    ("SMH", "半导体/AI", "offensive"),
    ("XLK", "科技", "offensive"),
    ("XLC", "通信服务", "offensive"),
    ("XLY", "可选消费", "offensive"),
    ("XLF", "金融/银行", "cyclical"),
    ("XLE", "能源", "cyclical"),
    ("XLI", "工业", "cyclical"),
    ("XLB", "原材料", "cyclical"),
    ("XLV", "医疗健康", "defensive"),
    ("XLP", "必选消费", "defensive"),
    ("XLU", "公用事业", "defensive"),
    ("XLRE", "房地产", "defensive"),
]


def _safe_float(val, default: float = 0.0) -> float:
    try:
        f = float(val)
        return default if (math.isnan(f) or math.isinf(f)) else f
    except (TypeError, ValueError):
        return default


def _fetch_history(symbol: str, period: str = "1y") -> pd.DataFrame:
    try:
        df = yf.Ticker(symbol).history(period=period, interval="1d", auto_adjust=False)
        if df is None or df.empty:
            return pd.DataFrame()
        df = df.dropna(subset=["Close"])
        return df
    except Exception:
        return pd.DataFrame()


def _detect_recent_fvgs(df: pd.DataFrame, max_per_side: int = 2) -> Dict[str, List[dict]]:
    """无未来函数扫描日线未完全回补的看涨/看跌 FVG 区间"""
    if df is None or len(df) < 10:
        return {"bullish": [], "bearish": []}

    highs = df["High"].values
    lows = df["Low"].values
    closes = df["Close"].values
    dates = df.index
    latest_close = _safe_float(closes[-1])

    bull_zones: List[dict] = []
    bear_zones: List[dict] = []
    n = len(df)
    start_idx = max(2, n - 120)

    for i in range(start_idx, n):
        c0_high = _safe_float(highs[i - 2])
        c0_low = _safe_float(lows[i - 2])
        c2_high = _safe_float(highs[i])
        c2_low = _safe_float(lows[i])
        dt_str = str(dates[i])[:10]

        # 看涨 FVG: low[i] > high[i-2]
        if c2_low > c0_high and c0_high > 0:
            gap_pct = (c2_low - c0_high) / c0_high * 100.0
            if gap_pct >= 0.12:
                mitigated = False
                for j in range(i + 1, n):
                    if _safe_float(lows[j]) <= c0_high:
                        mitigated = True
                        break
                if not mitigated and latest_close >= c0_high:
                    bull_zones.append({
                        "low": round(c0_high, 2),
                        "high": round(c2_low, 2),
                        "mid": round((c0_high + c2_low) / 2.0, 2),
                        "gap_pct": round(gap_pct, 2),
                        "date": dt_str,
                        "dist_pct": round((c2_low - latest_close) / latest_close * 100.0, 2),
                    })

        # 看跌 FVG: high[i] < low[i-2]
        if c2_high < c0_low and c0_low > 0:
            gap_pct = (c0_low - c2_high) / c0_low * 100.0
            if gap_pct >= 0.12:
                mitigated = False
                for j in range(i + 1, n):
                    if _safe_float(highs[j]) >= c0_low:
                        mitigated = True
                        break
                if not mitigated and latest_close <= c0_low:
                    bear_zones.append({
                        "low": round(c2_high, 2),
                        "high": round(c0_low, 2),
                        "mid": round((c2_high + c0_low) / 2.0, 2),
                        "gap_pct": round(gap_pct, 2),
                        "date": dt_str,
                        "dist_pct": round((c2_high - latest_close) / latest_close * 100.0, 2),
                    })

    bull_zones.sort(key=lambda z: abs(z["dist_pct"]))
    bear_zones.sort(key=lambda z: abs(z["dist_pct"]))
    return {
        "bullish": bull_zones[:max_per_side],
        "bearish": bear_zones[:max_per_side],
    }


def _analyze_macro() -> dict:
    df = _fetch_history("^TNX", period="3mo")
    if df.empty:
        return {
            "ok": False,
            "symbol": "^TNX",
            "yield_pct": None,
            "change_bps": None,
            "chg_5d_bps": None,
            "chg_1m_bps": None,
            "label": "数据暂不可用",
            "tone": "neutral",
            "hint": "未能拉取 10Y 美债收益率，可结合本周 CPI/PCE/非农及美联储官员表态手动判断。",
        }

    closes = df["Close"].dropna()
    latest = _safe_float(closes.iloc[-1])
    prev = _safe_float(closes.iloc[-2]) if len(closes) >= 2 else latest
    d5 = _safe_float(closes.iloc[-6]) if len(closes) >= 6 else prev
    d21 = _safe_float(closes.iloc[-22]) if len(closes) >= 22 else _safe_float(closes.iloc[0])

    chg_bps = round((latest - prev) * 100.0, 1)
    chg_5d_bps = round((latest - d5) * 100.0, 1)
    chg_1m_bps = round((latest - d21) * 100.0, 1)

    if latest >= 4.75:
        label = "高利率紧绷"
        tone = "bear"
        hint = "10Y 收益率处于高位压制成长股估值区间，注意对高 PE 科技股的杀估值压力，重业绩确定性。"
    elif latest >= 4.30:
        label = "中性偏紧"
        tone = "warn"
        hint = "估值锚中性偏紧，若通胀/就业数据超预期偏强，留意收益率上冲带来的回撤。"
    elif latest >= 3.80:
        label = "中性舒适"
        tone = "neutral"
        hint = "利率环境相对温和，市场定价更多回归盈利增长与板块景气度。"
    else:
        label = "宽松偏友好"
        tone = "bull"
        hint = "美债收益率处于低位宽松区间，对成长股与久期资产估值形成顺风。"

    return {
        "ok": True,
        "symbol": "^TNX",
        "as_of": str(closes.index[-1])[:10],
        "yield_pct": round(latest, 3),
        "change_bps": chg_bps,
        "chg_5d_bps": chg_5d_bps,
        "chg_1m_bps": chg_1m_bps,
        "label": label,
        "tone": tone,
        "hint": hint,
    }


def _analyze_vix() -> dict:
    df = _fetch_history("^VIX", period="3mo")
    if df.empty:
        return {
            "ok": False,
            "symbol": "^VIX",
            "vix": None,
            "change": None,
            "change_pct": None,
            "ma20": None,
            "label": "数据暂不可用",
            "tone": "neutral",
            "hint": "未能拉取 VIX 恐慌指数。",
        }

    closes = df["Close"].dropna()
    latest = _safe_float(closes.iloc[-1])
    prev = _safe_float(closes.iloc[-2]) if len(closes) >= 2 else latest
    ma20 = _safe_float(closes.tail(20).mean())
    chg = round(latest - prev, 2)
    chg_pct = round((latest - prev) / prev * 100.0, 2) if prev > 0 else 0.0

    if latest < 14.0:
        label = "偏乐观/防追高"
        tone = "warn"
        hint = "市场情绪过于淡定甚至自满，追高盈亏比偏低，注意防突发利空回撤。"
    elif latest < 18.0:
        label = "偏淡定/中性"
        tone = "bull"
        hint = "波动率温和正常，适合按 SMC 结构与关键支撑/缺口耐心等回踩。"
    elif latest < 25.0:
        label = "波动升温/谨慎"
        tone = "warn"
        hint = "避险情绪抬头，控制单笔仓位与杠杆，优先关注强支撑处企稳信号。"
    else:
        label = "恐慌区间/留意错杀"
        tone = "bear"
        hint = "市场进入恐慌释放阶段，不急着接飞刀，等波动率见顶回落与 CHoCH 确认错杀机会。"

    return {
        "ok": True,
        "symbol": "^VIX",
        "as_of": str(closes.index[-1])[:10],
        "vix": round(latest, 2),
        "change": chg,
        "change_pct": chg_pct,
        "ma20": round(ma20, 2),
        "high_3m": round(_safe_float(closes.max()), 2),
        "low_3m": round(_safe_float(closes.min()), 2),
        "label": label,
        "tone": tone,
        "hint": hint,
    }


def _analyze_index(symbol: str) -> dict:
    df = _fetch_history(symbol, period="1y")
    if df.empty or len(df) < 20:
        return {"ok": False, "symbol": symbol}

    closes = df["Close"]
    highs = df["High"]
    lows = df["Low"]

    latest = _safe_float(closes.iloc[-1])
    prev = _safe_float(closes.iloc[-2]) if len(closes) >= 2 else latest
    chg_pct = round((latest - prev) / prev * 100.0, 2) if prev > 0 else 0.0

    high_52w = _safe_float(highs.max())
    low_52w = _safe_float(lows.min())
    drawdown_pct = round((latest - high_52w) / high_52w * 100.0, 2) if high_52w > 0 else 0.0

    ma20 = _safe_float(closes.rolling(20).mean().iloc[-1]) if len(closes) >= 20 else latest
    ma50 = _safe_float(closes.rolling(50).mean().iloc[-1]) if len(closes) >= 50 else latest
    ma200 = _safe_float(closes.rolling(200).mean().iloc[-1]) if len(closes) >= 200 else None

    recent_20 = df.tail(20)
    swing_high_20d = _safe_float(recent_20["High"].max())
    swing_low_20d = _safe_float(recent_20["Low"].min())

    fvgs = _detect_recent_fvgs(df)

    if ma200 is not None:
        if latest > ma20 > ma50 > ma200:
            trend = "多头排列"
        elif latest < ma20 and latest < ma50:
            trend = "短期回调/偏弱"
        elif latest > ma200:
            trend = "震荡偏多"
        else:
            trend = "弱势/压制"
    else:
        trend = "震荡偏多" if latest >= ma50 else "短期回调"

    return {
        "ok": True,
        "symbol": symbol,
        "as_of": str(df.index[-1])[:10],
        "price": round(latest, 2),
        "change_pct": chg_pct,
        "high_52w": round(high_52w, 2),
        "low_52w": round(low_52w, 2),
        "drawdown_pct": drawdown_pct,
        "ma20": round(ma20, 2),
        "ma50": round(ma50, 2),
        "ma200": round(ma200, 2) if ma200 is not None else None,
        "swing_high_20d": round(swing_high_20d, 2),
        "swing_low_20d": round(swing_low_20d, 2),
        "trend": trend,
        "fvg_bullish": fvgs["bullish"],
        "fvg_bearish": fvgs["bearish"],
    }


def _analyze_sectors() -> dict:
    symbols = [s[0] for s in SECTOR_ETFS]
    rows: List[dict] = []
    try:
        data = yf.download(
            tickers=" ".join(symbols),
            period="1mo",
            interval="1d",
            auto_adjust=False,
            group_by="ticker",
            threads=True,
            progress=False,
        )
    except Exception:
        data = None

    for sym, name, style in SECTOR_ETFS:
        df = None
        if data is not None and not data.empty:
            try:
                if isinstance(data.columns, pd.MultiIndex):
                    if sym in data.columns.get_level_values(0):
                        df = data[sym].dropna(subset=["Close"])
                else:
                    df = data.dropna(subset=["Close"])
            except Exception:
                df = None

        if df is None or df.empty:
            df = _fetch_history(sym, period="1mo")

        if df is None or len(df) < 2:
            continue

        closes = df["Close"].dropna()
        if len(closes) < 2:
            continue
        latest = _safe_float(closes.iloc[-1])
        prev = _safe_float(closes.iloc[-2])
        d5 = _safe_float(closes.iloc[-6]) if len(closes) >= 6 else _safe_float(closes.iloc[0])

        chg_1d = round((latest - prev) / prev * 100.0, 2) if prev > 0 else 0.0
        chg_5d = round((latest - d5) / d5 * 100.0, 2) if d5 > 0 else 0.0
        rows.append({
            "symbol": sym,
            "name": name,
            "style": style,
            "price": round(latest, 2),
            "chg_1d": chg_1d,
            "chg_5d": chg_5d,
        })

    rows.sort(key=lambda r: r["chg_1d"], reverse=True)

    leaders = rows[:3]
    laggards = list(reversed(rows[-3:])) if len(rows) >= 3 else []

    style_summary = "暂无法判断板块风格"
    if leaders:
        off_cnt = sum(1 for r in leaders if r["style"] == "offensive")
        cyc_cnt = sum(1 for r in leaders if r["style"] == "cyclical")
        def_cnt = sum(1 for r in leaders if r["style"] == "defensive")
        if off_cnt >= 2:
            style_summary = "进攻/AI科技成长带队"
        elif cyc_cnt >= 2:
            style_summary = "周期/能源金融接力补涨"
        elif def_cnt >= 2:
            style_summary = "防御板块占优/避险情绪升温"
        else:
            style_summary = "板块轮动均衡/高低切换"

    return {
        "rows": rows,
        "leaders": leaders,
        "laggards": laggards,
        "style_summary": style_summary,
    }


def _extract_news_item(entry: dict, default_sym: str, keywords: List[str], seen_titles: set) -> Optional[dict]:
    if not isinstance(entry, dict):
        return None
    content = entry.get("content") if isinstance(entry.get("content"), dict) else entry
    title = str(content.get("title") or "").strip()
    if not title or title.lower() in seen_titles:
        return None
    if isinstance(content.get("provider"), dict):
        publisher = str(content["provider"].get("displayName") or "")
    else:
        publisher = str(content.get("publisher") or "")
    if isinstance(content.get("canonicalUrl"), dict):
        link = str(content["canonicalUrl"].get("url") or "")
    elif isinstance(content.get("clickThroughUrl"), dict):
        link = str(content["clickThroughUrl"].get("url") or "")
    else:
        link = str(content.get("link") or "")
    pub_raw = content.get("pubDate") or content.get("providerPublishTime") or ""
    pub_str = ""
    if isinstance(pub_raw, (int, float)) and pub_raw > 0:
        pub_str = datetime.fromtimestamp(pub_raw).strftime("%m-%d %H:%M")
    elif isinstance(pub_raw, str) and len(pub_raw) >= 10:
        pub_str = pub_raw[:16].replace("T", " ")

    is_key = any(k in title.lower() for k in keywords)
    seen_titles.add(title.lower())
    return {
        "symbol": default_sym,
        "title": title,
        "publisher": publisher or "Market News",
        "link": link,
        "published_at": pub_str,
        "is_key": is_key,
    }


def _fetch_catalysts() -> List[dict]:
    items: List[dict] = []
    seen_titles = set()
    keywords = [
        "fed", "fomc", "cpi", "pce", "tariff", "export", "chip", "china",
        "earnings", "nvidia", "apple", "microsoft", "treasury", "yield",
        "powell", "payroll", "jobs", "inflation", "ai", "semiconductor",
        "stock", "market", "rate", "cut", "economy",
    ]
    for sym in ("SPY", "QQQ", "NVDA", "AAPL", "MSFT"):
        try:
            raw_news = yf.Ticker(sym).news or []
        except Exception as exc:
            print(f"[market_checkup] Ticker({sym}).news error: {exc}")
            raw_news = []
        for entry in raw_news:
            parsed = _extract_news_item(entry, sym, keywords, seen_titles)
            if parsed:
                items.append(parsed)
        if len(items) >= 12:
            break

    if len(items) < 4:
        for q, tag in (("stock market", "MKT"), ("Federal Reserve", "MACRO"), ("NVIDIA", "NVDA")):
            try:
                res = yf.Search(q, news_count=6)
                for entry in (getattr(res, "news", None) or []):
                    parsed = _extract_news_item(entry, tag, keywords, seen_titles)
                    if parsed:
                        items.append(parsed)
            except Exception as exc:
                print(f"[market_checkup] Search({q}).news error: {exc}")

    items.sort(key=lambda x: (0 if x["is_key"] else 1))
    return items[:8]


_TOPIC_RULES: List[Tuple[str, List[str]]] = [
    ("美联储/利率", ["fed", "fomc", "powell", "rate", "cut", "hike", "yield", "treasury"]),
    ("通胀/宏观", ["cpi", "pce", "inflation", "payroll", "jobs", "gdp", "economy", "economic"]),
    ("关税/出口", ["tariff", "export", "ban", "sanction", "china", "trade", "restriction", "bill"]),
    ("AI/芯片", ["ai", "chip", "semiconductor", "nvidia", "nvda", "amd", "micron", "mu", "tsmc", "gpu"]),
    ("财报/业绩", ["earnings", "revenue", "guidance", "forecast", "quarter", "profit", "miss", "beat"]),
    ("科技巨头", ["apple", "aapl", "microsoft", "msft", "meta", "google", "googl", "amazon", "amzn", "tesla", "tsla"]),
    ("大盘/指数", ["spy", "qqq", "s&p", "nasdaq", "dow", "stock", "market", "rally", "selloff"]),
]

_BULL_CUES = [
    "surge", "rally", "jump", "soar", "beat", "upgrade", "bull", "gain",
    "rise", "record", "boom", "grow", "strong", "optimis", "buy",
]
_BEAR_CUES = [
    "drop", "fall", "plunge", "slump", "downgrade", "bear", "fear", "risk",
    "ban", "tariff", "cut", "miss", "loss", "crash", "selloff", "warn", "concern",
]


def _annotate_and_summarize_catalysts(items: List[dict]) -> dict:
    if not items:
        return {
            "tone": "neutral",
            "tone_label": "暂无新闻",
            "top_topics": [],
            "headline_summary": "暂未抓取到近期新闻，可直接点击「刷新体检」重试，或在下方手动记录下周关键事件。",
            "total_count": 0,
            "bull_count": 0,
            "bear_count": 0,
        }

    topic_counts: Dict[str, int] = {}
    bull_count = 0
    bear_count = 0

    for item in items:
        t_low = str(item.get("title") or "").lower()
        tags: List[str] = []
        for zh_name, kws in _TOPIC_RULES:
            if any(kw in t_low for kw in kws):
                tags.append(zh_name)
                topic_counts[zh_name] = topic_counts.get(zh_name, 0) + 1
        item["zh_tags"] = tags[:2] if tags else ["市场动态"]

        b_hit = sum(1 for w in _BULL_CUES if w in t_low)
        s_hit = sum(1 for w in _BEAR_CUES if w in t_low)
        if b_hit > s_hit:
            item["sentiment"] = "bull"
            bull_count += 1
        elif s_hit > b_hit:
            item["sentiment"] = "bear"
            bear_count += 1
        else:
            item["sentiment"] = "neutral"

    top_topics = [
        {"name": name, "count": cnt}
        for name, cnt in sorted(topic_counts.items(), key=lambda x: x[1], reverse=True)[:4]
    ]

    if bull_count >= bear_count + 2:
        tone, tone_label = "bull", "情绪偏多"
    elif bear_count >= bull_count + 2:
        tone, tone_label = "bear", "情绪偏空"
    else:
        tone, tone_label = "neutral", "多空交织/中性"

    if top_topics:
        topic_txt = "、".join(f"{t['name']}({t['count']}条)" for t in top_topics[:3])
        summary_text = f"共抓到 {len(items)} 条近期新闻，焦点集中在【{topic_txt}】；"
    else:
        summary_text = f"共抓到 {len(items)} 条近期市场新闻；"

    summary_text += f"标题情绪偏多 {bull_count} 条 / 偏空 {bear_count} 条，整体【{tone_label}】。"

    syms = []
    for it in items:
        s = it.get("symbol")
        if s and s not in syms:
            syms.append(s)
    if syms:
        summary_text += f" 涉及标的：{', '.join(syms[:4])}。"

    return {
        "tone": tone,
        "tone_label": tone_label,
        "top_topics": top_topics,
        "headline_summary": summary_text,
        "total_count": len(items),
        "bull_count": bull_count,
        "bear_count": bear_count,
    }


def _build_conclusion_draft(macro: dict, vix: dict, qqq: dict, spy: dict, sectors: dict) -> str:
    m_lbl = macro.get("label", "中性")
    v_lbl = vix.get("label", "中性")
    if macro.get("yield_pct") is not None:
        m_part = f"10Y {macro['yield_pct']:.2f}%（{m_lbl}）"
    else:
        m_part = f"宏观{m_lbl}"

    if vix.get("vix") is not None:
        v_part = f"VIX {vix['vix']:.2f}（{v_lbl}）"
    else:
        v_part = f"情绪{v_lbl}"

    leaders = sectors.get("leaders") or []
    if leaders:
        top_txt = " + ".join(f"{r['name']}({r['symbol']})" for r in leaders[:2])
        theme = f"{sectors.get('style_summary', '结构轮动')} · {top_txt}"
    else:
        theme = "待开盘确认主线板块"

    wait_txt = "QQQ/SPY 关键支撑位企稳"
    if qqq.get("ok"):
        bulls = qqq.get("fvg_bullish") or []
        if bulls:
            b0 = bulls[0]
            wait_txt = f"QQQ 回踩支撑 FVG ${b0['low']:.2f}–${b0['high']:.2f} 或站稳 20D 高点 ${qqq['swing_high_20d']:.2f}"
        else:
            wait_txt = f"QQQ 守住 20D 低点 ${qqq['swing_low_20d']:.2f} 或突破 ${qqq['swing_high_20d']:.2f}"

    return f"现在处于【{m_part}，{v_part}】环境，主线是【{theme}】，我只等【{wait_txt}】出手。"


def run_market_checkup(force_refresh: bool = False) -> dict:
    """生成 5 格市场体检表数据 + 一句话结论草稿（带 10 分钟线程安全缓存）"""
    global _CHECKUP_CACHE, _CHECKUP_CACHE_TS

    now = time.time()
    with _CHECKUP_CACHE_LOCK:
        if (
            not force_refresh
            and _CHECKUP_CACHE is not None
            and (now - _CHECKUP_CACHE_TS) < _CACHE_TTL_SECONDS
        ):
            return {**_CHECKUP_CACHE, "cached": True}

    macro = _analyze_macro()
    vix = _analyze_vix()
    qqq = _analyze_index("QQQ")
    spy = _analyze_index("SPY")
    sectors = _analyze_sectors()
    catalysts = _fetch_catalysts()
    catalysts_summary = _annotate_and_summarize_catalysts(catalysts)
    conclusion_draft = _build_conclusion_draft(macro, vix, qqq, spy, sectors)

    payload = {
        "ok": True,
        "cached": False,
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "macro": macro,
        "vix": vix,
        "indices": {
            "QQQ": qqq,
            "SPY": spy,
        },
        "sectors": sectors,
        "catalysts": catalysts,
        "catalysts_summary": catalysts_summary,
        "conclusion_draft": conclusion_draft,
    }

    with _CHECKUP_CACHE_LOCK:
        _CHECKUP_CACHE = payload
        _CHECKUP_CACHE_TS = now

    return payload
