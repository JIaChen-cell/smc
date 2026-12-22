import math
import threading
import time
from typing import Dict, List, Optional, Tuple

import yfinance as yf

_VAL_CACHE_LOCK = threading.Lock()
_VAL_CACHE: Dict[Tuple[str, Optional[float], Optional[float], Optional[float]], Tuple[float, dict]] = {}
_VAL_CACHE_TTL = 600.0

# 行业参考合理 Forward P/E 与 EV/EBITDA 锚点（仅作保守/中性/乐观区间基准，前端透明展示）
SECTOR_MULTIPLES = {
    "Technology": {"pe": (18.0, 26.0, 34.0), "ev_ebitda": (12.0, 18.0, 26.0)},
    "Semiconductors": {"pe": (15.0, 22.0, 30.0), "ev_ebitda": (11.0, 17.0, 24.0)},
    "Communication Services": {"pe": (14.0, 20.0, 26.0), "ev_ebitda": (9.0, 13.0, 18.0)},
    "Consumer Cyclical": {"pe": (14.0, 20.0, 27.0), "ev_ebitda": (9.0, 13.0, 18.0)},
    "Consumer Defensive": {"pe": (16.0, 21.0, 25.0), "ev_ebitda": (10.0, 13.0, 16.0)},
    "Healthcare": {"pe": (14.0, 19.0, 25.0), "ev_ebitda": (10.0, 14.0, 19.0)},
    "Industrials": {"pe": (14.0, 19.0, 24.0), "ev_ebitda": (9.0, 13.0, 17.0)},
    "Financial Services": {"pe": (9.0, 12.5, 16.0), "ev_ebitda": None},
    "Energy": {"pe": (8.0, 11.5, 15.0), "ev_ebitda": (4.5, 6.5, 9.0)},
    "Utilities": {"pe": (14.0, 17.5, 21.0), "ev_ebitda": (8.5, 10.5, 13.0)},
    "Real Estate": {"pe": (16.0, 22.0, 28.0), "ev_ebitda": (13.0, 17.0, 21.0)},
    "Basic Materials": {"pe": (11.0, 15.0, 19.0), "ev_ebitda": (6.5, 9.0, 12.0)},
}
DEFAULT_MULTIPLES = {"pe": (14.0, 20.0, 26.0), "ev_ebitda": (9.0, 13.5, 18.0)}

REC_KEY_ZH = {
    "strong_buy": "强烈买入",
    "buy": "买入",
    "hold": "持有",
    "underperform": "跑输大盘",
    "sell": "卖出",
}


def _safe_float(val) -> Optional[float]:
    if val is None:
        return None
    try:
        f = float(val)
        if math.isnan(f) or math.isinf(f):
            return None
        return f
    except (TypeError, ValueError):
        return None


def _pick_row_series(df, candidates: List[str]):
    if df is None or getattr(df, "empty", True):
        return None
    idx_map = {str(k).strip().lower(): k for k in df.index}
    for name in candidates:
        key = idx_map.get(name.strip().lower())
        if key is not None:
            s = df.loc[key].dropna()
            if len(s) > 0:
                return s
    return None


def _calc_dcf_price(
    fcf: float,
    shares: float,
    net_debt: float,
    stage1_growth: float,
    wacc: float,
    term_g: float,
    years: int = 5,
) -> Optional[float]:
    if fcf <= 0 or shares <= 0 or wacc <= term_g + 0.005:
        return None
    pv_sum = 0.0
    cur_fcf = fcf
    for t in range(1, years + 1):
        # 5 年内从初始增速线性收敛至永续增速，避免高增速外推失真
        weight = (years - t + 1) / years
        g_t = term_g + (stage1_growth - term_g) * weight
        cur_fcf *= (1.0 + g_t)
        pv_sum += cur_fcf / ((1.0 + wacc) ** t)
    terminal_fcf = cur_fcf * (1.0 + term_g)
    terminal_val = terminal_fcf / (wacc - term_g)
    pv_terminal = terminal_val / ((1.0 + wacc) ** years)
    equity_val = pv_sum + pv_terminal - net_debt
    if equity_val <= 0:
        return None
    return equity_val / shares


def _estimate_dso_trend(q_bs, q_is) -> dict:
    """用季度资产负债表应收账款与季度利润表营收计算 DSO 趋势（天）"""
    ar_s = _pick_row_series(q_bs, ["Accounts Receivable", "Gross Accounts Receivable", "Receivables"])
    rev_s = _pick_row_series(q_is, ["Total Revenue", "Operating Revenue"])
    if ar_s is None or rev_s is None:
        return {"available": False}

    # 按列日期交集对齐，最新在最前
    common = [c for c in ar_s.index if c in rev_s.index]
    if not common:
        return {"available": False}
    common = sorted(common, reverse=True)[:4]
    points = []
    for col in common:
        ar = _safe_float(ar_s.get(col))
        rev = _safe_float(rev_s.get(col))
        if ar is not None and rev is not None and rev > 0:
            dso = ar / rev * 90.0
            label = str(col)[:10]
            points.append({"date": label, "dso": round(dso, 1), "ar": ar, "rev": rev})
    if not points:
        return {"available": False}

    latest = points[0]["dso"]
    oldest = points[-1]["dso"] if len(points) >= 2 else None
    delta = round(latest - oldest, 1) if oldest is not None else None
    return {
        "available": True,
        "latest_dso": latest,
        "prev_dso": oldest,
        "delta_dso": delta,
        "history": list(reversed(points)),
    }


def _estimate_fcf_and_ni(info: dict, q_cf, q_is, a_cf, a_is) -> Tuple[Optional[float], Optional[float], str]:
    fcf = _safe_float(info.get("freeCashflow"))
    ni = _safe_float(info.get("netIncomeToCommon"))
    source = "Yahoo TTM"

    # 若 info 缺少 FCF，用近 4 季现金流表补算
    if fcf is None and q_cf is not None and not getattr(q_cf, "empty", True):
        ocf_s = _pick_row_series(q_cf, ["Operating Cash Flow", "Total Cash From Operating Activities"])
        capex_s = _pick_row_series(q_cf, ["Capital Expenditure", "Capital Expenditures"])
        if ocf_s is not None and len(ocf_s) >= 2:
            ocf_ttm = float(ocf_s.iloc[:4].sum())
            capex_ttm = float(capex_s.iloc[:4].sum()) if capex_s is not None else 0.0
            fcf = ocf_ttm + capex_ttm if capex_ttm < 0 else (ocf_ttm - capex_ttm)
            source = "季度现金流表 TTM"

    if fcf is None and a_cf is not None and not getattr(a_cf, "empty", True):
        fcf_s = _pick_row_series(a_cf, ["Free Cash Flow"])
        if fcf_s is not None:
            fcf = _safe_float(fcf_s.iloc[0])
            source = "年报现金流表"

    if ni is None and q_is is not None and not getattr(q_is, "empty", True):
        ni_s = _pick_row_series(q_is, ["Net Income", "Net Income Common Stockholders"])
        if ni_s is not None and len(ni_s) >= 2:
            ni = float(ni_s.iloc[:4].sum())
    if ni is None and a_is is not None and not getattr(a_is, "empty", True):
        ni_s = _pick_row_series(a_is, ["Net Income", "Net Income Common Stockholders"])
        if ni_s is not None:
            ni = _safe_float(ni_s.iloc[0])

    return fcf, ni, source


def run_valuation_analysis(
    symbol: str,
    wacc_override: Optional[float] = None,
    growth_override: Optional[float] = None,
    term_g_override: Optional[float] = None,
    force_refresh: bool = False,
) -> dict:
    """运行华尔街多模型估值（DCF + 相对估值 + 分析师一致预期 + 财务质量排雷）"""
    sym = symbol.strip().upper() or "NVDA"
    cache_key = (
        sym,
        round(wacc_override, 4) if wacc_override is not None else None,
        round(growth_override, 4) if growth_override is not None else None,
        round(term_g_override, 4) if term_g_override is not None else None,
    )
    now = time.time()
    if not force_refresh:
        with _VAL_CACHE_LOCK:
            cached = _VAL_CACHE.get(cache_key)
            if cached and (now - cached[0]) < _VAL_CACHE_TTL:
                return dict(cached[1])

    ticker = yf.Ticker(sym)
    info = {}
    try:
        info = ticker.info or {}
    except Exception:
        info = {}

    if not info:
        return {"ok": False, "error": f"未能获取到 {sym} 的基本面数据，请稍后重试。"}

    price = _safe_float(info.get("currentPrice")) or _safe_float(info.get("regularMarketPrice")) or _safe_float(info.get("previousClose"))
    if price is None or price <= 0:
        try:
            hist = ticker.history(period="5d")
            if hist is not None and len(hist) > 0:
                price = float(hist["Close"].iloc[-1])
        except Exception:
            pass
    if price is None or price <= 0:
        return {"ok": False, "error": f"未能获取到 {sym} 的有效报价。"}

    name = info.get("shortName") or info.get("longName") or sym
    sector = info.get("sector") or "Unknown"
    industry = info.get("industry") or "Unknown"
    currency = info.get("currency") or "USD"

    shares = _safe_float(info.get("sharesOutstanding"))
    market_cap = _safe_float(info.get("marketCap")) or (price * shares if shares else None)
    if shares is None and market_cap and price > 0:
        shares = market_cap / price

    total_debt = _safe_float(info.get("totalDebt")) or 0.0
    total_cash = _safe_float(info.get("totalCash")) or 0.0
    net_debt = total_debt - total_cash

    # 拉取季度/年度报表用于 DSO 与现金流补充（失败不阻断）
    q_bs = q_is = q_cf = a_cf = a_is = None
    try:
        q_bs = ticker.quarterly_balance_sheet
    except Exception:
        pass
    try:
        q_is = ticker.quarterly_income_stmt
    except Exception:
        pass
    try:
        q_cf = ticker.quarterly_cashflow
    except Exception:
        pass
    try:
        a_cf = ticker.cashflow
    except Exception:
        pass
    try:
        a_is = ticker.income_stmt
    except Exception:
        pass

    fcf, net_income, fcf_source = _estimate_fcf_and_ni(info, q_cf, q_is, a_cf, a_is)
    ebitda = _safe_float(info.get("ebitda"))
    revenue = _safe_float(info.get("totalRevenue"))
    fwd_eps = _safe_float(info.get("forwardEps"))
    trail_eps = _safe_float(info.get("trailingEps"))
    fwd_pe = _safe_float(info.get("forwardPE"))
    trail_pe = _safe_float(info.get("trailingPE"))
    ev_ebitda = _safe_float(info.get("enterpriseToEbitda"))
    ps_ratio = _safe_float(info.get("priceToSalesTrailing12Months"))
    rev_growth = _safe_float(info.get("revenueGrowth"))
    eps_growth = _safe_float(info.get("earningsGrowth"))
    beta = _safe_float(info.get("beta")) or 1.15
    gross_margin = _safe_float(info.get("grossMargins"))
    op_margin = _safe_float(info.get("operatingMargins"))
    roe = _safe_float(info.get("returnOnEquity"))
    roa = _safe_float(info.get("returnOnAssets"))
    div_rate = _safe_float(info.get("dividendRate"))
    raw_div_y = _safe_float(info.get("dividendYield"))
    if div_rate is not None and price > 0:
        div_yield = div_rate / price
    elif raw_div_y is not None:
        div_yield = raw_div_y / 100.0 if raw_div_y > 0.15 else raw_div_y
    else:
        div_yield = None

    # 行业基准选择（半导体细分优先）
    if "semiconductor" in industry.lower():
        mult_ref = SECTOR_MULTIPLES["Semiconductors"]
        mult_sector_label = "半导体 (Semiconductors)"
    else:
        mult_ref = SECTOR_MULTIPLES.get(sector, DEFAULT_MULTIPLES)
        mult_sector_label = sector if sector in SECTOR_MULTIPLES else "美股通用基准"

    # ---------------- 1. DCF 两阶段折现模型 ----------------
    rf = 0.042
    erp = 0.050
    auto_wacc = max(0.075, min(0.14, rf + max(0.6, min(2.0, beta)) * erp))
    base_wacc = max(0.06, min(0.18, wacc_override)) if wacc_override is not None else round(auto_wacc, 4)

    # 初始增速默认保守取营收/盈利增速的折中并封顶 30%，防止疯狂外推
    g_candidates = [g for g in (rev_growth, eps_growth) if g is not None and g > -0.3]
    raw_g = (sum(g_candidates) / len(g_candidates)) if g_candidates else 0.10
    auto_g = max(0.03, min(0.30, raw_g * 0.65))
    base_g = max(-0.10, min(0.45, growth_override)) if growth_override is not None else round(auto_g, 4)
    base_term_g = max(0.01, min(0.045, term_g_override)) if term_g_override is not None else 0.03

    dcf_model = {"id": "dcf", "name": "DCF 现金流折现", "available": False}
    sensitivity = None
    if fcf is not None and fcf > 0 and shares and shares > 0:
        dcf_base = _calc_dcf_price(fcf, shares, net_debt, base_g, base_wacc, base_term_g)
        dcf_low = _calc_dcf_price(fcf, shares, net_debt, max(base_term_g, base_g - 0.03), base_wacc + 0.01, max(0.015, base_term_g - 0.005))
        dcf_high = _calc_dcf_price(fcf, shares, net_debt, base_g + 0.03, max(0.06, base_wacc - 0.01), min(0.04, base_term_g + 0.005))
        if dcf_base is not None:
            dcf_model = {
                "id": "dcf",
                "name": "DCF 现金流折现",
                "available": True,
                "low": round(dcf_low or dcf_base * 0.85, 2),
                "mid": round(dcf_base, 2),
                "high": round(dcf_high or dcf_base * 1.15, 2),
                "note": f"5年增速 {base_g*100:.1f}% 收敛至永续 {base_term_g*100:.1f}%，WACC {base_wacc*100:.1f}%（来源：{fcf_source}）",
            }
            wacc_axis = [round(max(0.055, base_wacc + d), 4) for d in (-0.015, -0.0075, 0.0, 0.0075, 0.015)]
            tg_axis = [round(max(0.01, min(0.045, base_term_g + d)), 4) for d in (-0.01, -0.005, 0.0, 0.005, 0.01)]
            grid = []
            for w_val in wacc_axis:
                row = []
                for tg_val in tg_axis:
                    p_val = _calc_dcf_price(fcf, shares, net_debt, base_g, w_val, tg_val)
                    row.append(round(p_val, 2) if p_val is not None else None)
                grid.append(row)
            sensitivity = {
                "wacc_axis": [round(w * 100, 2) for w in wacc_axis],
                "tg_axis": [round(tg * 100, 2) for tg in tg_axis],
                "grid": grid,
            }
    else:
        dcf_model["reason"] = "自由现金流 (FCF) 为负或缺失，DCF 不适用"

    # ---------------- 2. Forward P/E 估值 ----------------
    pe_model = {"id": "forward_pe", "name": "Forward P/E 倍数法", "available": False}
    if fwd_eps is not None and fwd_eps > 0:
        pe_low_m, pe_mid_m, pe_high_m = mult_ref["pe"]
        pe_model = {
            "id": "forward_pe",
            "name": "Forward P/E 倍数法",
            "available": True,
            "low": round(fwd_eps * pe_low_m, 2),
            "mid": round(fwd_eps * pe_mid_m, 2),
            "high": round(fwd_eps * pe_high_m, 2),
            "note": f"远期 EPS ${fwd_eps:.2f} × {pe_low_m:.0f}x / {pe_mid_m:.0f}x / {pe_high_m:.0f}x（{mult_sector_label}）",
        }
    else:
        pe_model["reason"] = "缺乏正向 Forward EPS 预期"

    # ---------------- 3. EV/EBITDA 估值 ----------------
    ev_model = {"id": "ev_ebitda", "name": "EV/EBITDA 倍数法", "available": False}
    if mult_ref["ev_ebitda"] is not None and ebitda is not None and ebitda > 0 and shares and shares > 0:
        m_low, m_mid, m_high = mult_ref["ev_ebitda"]
        val_low = (ebitda * m_low - net_debt) / shares
        val_mid = (ebitda * m_mid - net_debt) / shares
        val_high = (ebitda * m_high - net_debt) / shares
        if val_mid > 0:
            ev_model = {
                "id": "ev_ebitda",
                "name": "EV/EBITDA 倍数法",
                "available": True,
                "low": round(max(0.01, val_low), 2),
                "mid": round(val_mid, 2),
                "high": round(val_high, 2),
                "note": f"EBITDA ${ebitda/1e9:.1f}B × {m_low:.1f}x / {m_mid:.1f}x / {m_high:.1f}x（扣除净负债）",
            }
        else:
            ev_model["reason"] = "净负债过高导致隐含股权价值为负"
    else:
        ev_model["reason"] = "金融行业不适用 EV/EBITDA" if mult_ref["ev_ebitda"] is None else "EBITDA 数据缺失或为负"

    # ---------------- 4. 华尔街分析师一致目标价 ----------------
    t_low = _safe_float(info.get("targetLowPrice"))
    t_mid = _safe_float(info.get("targetMeanPrice")) or _safe_float(info.get("targetMedianPrice"))
    t_high = _safe_float(info.get("targetHighPrice"))
    analysts = int(info.get("numberOfAnalystOpinions") or 0)
    rec_key = str(info.get("recommendationKey") or "").lower()
    analyst_model = {"id": "analyst", "name": "华尔街一致目标价", "available": False}
    if t_mid is not None and t_mid > 0:
        analyst_model = {
            "id": "analyst",
            "name": "华尔街一致目标价",
            "available": True,
            "low": round(t_low or t_mid * 0.85, 2),
            "mid": round(t_mid, 2),
            "high": round(t_high or t_mid * 1.15, 2),
            "note": f"{analysts} 位分析师 · 综合评级：{REC_KEY_ZH.get(rec_key, rec_key or '未知')}",
        }
    else:
        analyst_model["reason"] = "暂无华尔街分析师一致目标价"

    models = [dcf_model, pe_model, ev_model, analyst_model]
    avail_mids = [m["mid"] for m in models if m.get("available") and m.get("mid")]
    fair_mid = round(sum(avail_mids) / len(avail_mids), 2) if avail_mids else None
    fair_low = round(min(m["low"] for m in models if m.get("available")), 2) if avail_mids else None
    fair_high = round(max(m["high"] for m in models if m.get("available")), 2) if avail_mids else None
    upside_pct = round((fair_mid - price) / price * 100.0, 1) if fair_mid else None

    if upside_pct is None:
        verdict, verdict_level = "数据不足", "neutral"
    elif upside_pct >= 20:
        verdict, verdict_level = "显著低估", "undervalued"
    elif upside_pct >= 7:
        verdict, verdict_level = "温和低估", "undervalued_mild"
    elif upside_pct > -7:
        verdict, verdict_level = "合理区间", "fair"
    elif upside_pct > -20:
        verdict, verdict_level = "温和偏贵", "overvalued_mild"
    else:
        verdict, verdict_level = "显著偏贵", "overvalued"

    # ---------------- 5. 财务质量与估值陷阱排雷 ----------------
    fcf_conversion = round(fcf / net_income, 2) if (fcf is not None and net_income is not None and net_income > 0) else None
    net_debt_ebitda = round(net_debt / ebitda, 2) if (ebitda is not None and ebitda > 0) else None

    peg_calc = None
    if fwd_pe is not None and fwd_pe > 0 and eps_growth is not None and eps_growth > 0.01:
        peg_calc = round(fwd_pe / (eps_growth * 100.0), 2)
    elif _safe_float(info.get("pegRatio")) is not None:
        peg_calc = round(float(info["pegRatio"]), 2)

    dso_info = _estimate_dso_trend(q_bs, q_is)

    red_flags = []
    if fcf_conversion is not None:
        if fcf_conversion < 0.7:
            red_flags.append({
                "level": "warn",
                "title": "现金流含金量偏低",
                "detail": f"FCF/净利润 = {fcf_conversion:.2f}（低于 0.70），注意利润是否滞留在应收账款或存货里。",
            })
        elif fcf_conversion >= 0.9:
            red_flags.append({
                "level": "good",
                "title": "盈利兑现扎实",
                "detail": f"FCF/净利润 = {fcf_conversion:.2f}，账面利润基本能转化为真实现金流。",
            })

    if dso_info.get("available") and dso_info.get("delta_dso") is not None:
        delta = dso_info["delta_dso"]
        if delta >= 8.0:
            red_flags.append({
                "level": "warn",
                "title": "应收账期明显拉长 (DSO)",
                "detail": f"最新 DSO {dso_info['latest_dso']:.1f} 天，较前期增加 +{delta:.1f} 天，需留意放宽账期风险。",
            })
        elif delta <= -5.0:
            red_flags.append({
                "level": "good",
                "title": "回款速度改善",
                "detail": f"最新 DSO {dso_info['latest_dso']:.1f} 天，较前期缩短 {abs(delta):.1f} 天。",
            })

    if net_debt_ebitda is not None and net_debt_ebitda > 3.0:
        red_flags.append({
            "level": "warn",
            "title": "杠杆偏高",
            "detail": f"净负债/EBITDA = {net_debt_ebitda:.2f}x（高于 3.0x），高利率环境下利息压力更大。",
        })
    elif net_debt_ebitda is not None and net_debt_ebitda < 0:
        red_flags.append({
            "level": "good",
            "title": "净现金状态",
            "detail": f"账上现金大于总债务（净负债/EBITDA = {net_debt_ebitda:.2f}x），财务安全垫较厚。",
        })

    if peg_calc is not None:
        if 0 < peg_calc < 1.0:
            red_flags.append({
                "level": "good",
                "title": "PEG 显性价比",
                "detail": f"PEG = {peg_calc:.2f}（< 1.0），当前估值低于预期盈利增速（注意核查增速是否可持续）。",
            })
        elif peg_calc > 2.2:
            red_flags.append({
                "level": "warn",
                "title": "成长溢价较高",
                "detail": f"PEG = {peg_calc:.2f}（> 2.2），已透支较多未来增长，容错率较低。",
            })

    result = {
        "ok": True,
        "symbol": sym,
        "name": name,
        "sector": sector,
        "industry": industry,
        "currency": currency,
        "price": round(price, 2),
        "market_cap_b": round(market_cap / 1e9, 1) if market_cap else None,
        "updated_at": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(now)),
        "summary": {
            "fair_low": fair_low,
            "fair_mid": fair_mid,
            "fair_high": fair_high,
            "upside_pct": upside_pct,
            "verdict": verdict,
            "verdict_level": verdict_level,
            "models_used": len(avail_mids),
        },
        "models": models,
        "assumptions": {
            "wacc_pct": round(base_wacc * 100.0, 2),
            "growth_pct": round(base_g * 100.0, 2),
            "term_g_pct": round(base_term_g * 100.0, 2),
            "beta": round(beta, 2),
            "rf_pct": round(rf * 100.0, 2),
            "erp_pct": round(erp * 100.0, 2),
        },
        "sensitivity": sensitivity,
        "metrics": {
            "forward_pe": round(fwd_pe, 2) if fwd_pe else None,
            "trailing_pe": round(trail_pe, 2) if trail_pe else None,
            "ev_ebitda": round(ev_ebitda, 2) if ev_ebitda else None,
            "ps_ratio": round(ps_ratio, 2) if ps_ratio else None,
            "peg": peg_calc,
            "fcf_b": round(fcf / 1e9, 2) if fcf is not None else None,
            "fcf_conversion": fcf_conversion,
            "net_debt_b": round(net_debt / 1e9, 2),
            "net_debt_ebitda": net_debt_ebitda,
            "gross_margin_pct": round(gross_margin * 100.0, 1) if gross_margin is not None else None,
            "op_margin_pct": round(op_margin * 100.0, 1) if op_margin is not None else None,
            "roe_pct": round(roe * 100.0, 1) if roe is not None else None,
            "roa_pct": round(roa * 100.0, 1) if roa is not None else None,
            "rev_growth_pct": round(rev_growth * 100.0, 1) if rev_growth is not None else None,
            "eps_growth_pct": round(eps_growth * 100.0, 1) if eps_growth is not None else None,
            "div_yield_pct": round(div_yield * 100.0, 2) if div_yield is not None else None,
        },
        "dso": dso_info,
        "red_flags": red_flags,
        "disclaimer": "数据来自 Yahoo Finance，可能存在财报延迟或一致预期滞后；模型估值仅作参考，不构成投资建议。",
    }

    with _VAL_CACHE_LOCK:
        _VAL_CACHE[cache_key] = (now, result)
    return dict(result)
