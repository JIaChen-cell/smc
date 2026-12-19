import math
import atexit
import socket
import threading
import urllib.request
from datetime import datetime
from typing import Optional
import pytz

try:
    import yfinance as yf
except ImportError:
    yf = None

try:
    import signal
    _orig_sigint = signal.getsignal(signal.SIGINT)
    import futu as ft
    if threading.current_thread() is threading.main_thread():
        signal.signal(signal.SIGINT, _orig_sigint)
    HAS_FUTU = True
except ImportError:
    ft = None
    HAS_FUTU = False


_FUTU_QUOTE_LOCK = threading.Lock()
_FUTU_QUOTE_CTX = None


def _is_valid_price(val) -> bool:
    try:
        f = float(val)
        return math.isfinite(f) and f > 0
    except (TypeError, ValueError):
        return False


def get_us_market_session() -> str:
    """根据美东时间判断当前美股交易时段：盘前 / 盘中 / 盘后 / 夜盘 / 休市"""
    now_et = datetime.now(pytz.timezone("America/New_York"))
    wd = now_et.weekday()
    hm = now_et.hour * 60 + now_et.minute
    if wd == 5:
        return "休市"
    if wd == 6:
        return "夜盘" if hm >= 20 * 60 else "休市"
    if wd == 4 and hm >= 20 * 60:
        return "休市"
    if hm < 4 * 60 or hm >= 20 * 60:
        return "夜盘"
    if hm < 9 * 60 + 30:
        return "盘前"
    if hm < 16 * 60:
        return "盘中"
    return "盘后"


def _get_futu_quote_ctx():
    global _FUTU_QUOTE_CTX
    if _FUTU_QUOTE_CTX is not None:
        return _FUTU_QUOTE_CTX
    try:
        with socket.create_connection(("127.0.0.1", 11111), timeout=0.25):
            pass
    except OSError:
        return None
    _FUTU_QUOTE_CTX = ft.OpenQuoteContext(host="127.0.0.1", port=11111)
    return _FUTU_QUOTE_CTX


def reset_futu_quote_ctx():
    global _FUTU_QUOTE_CTX
    if _FUTU_QUOTE_CTX is not None:
        try:
            _FUTU_QUOTE_CTX.close()
        except Exception:
            pass
        _FUTU_QUOTE_CTX = None


atexit.register(reset_futu_quote_ctx)


def _fetch_futu_quote(symbol: str, session_hint: str) -> Optional[dict]:
    """优先尝试从本地 FutuOpenD (127.0.0.1:11111) 获取全时段实时快照（复用长连接，含夜盘/盘前/盘中/盘后）"""
    if not HAS_FUTU:
        return None

    with _FUTU_QUOTE_LOCK:
        try:
            quote_ctx = _get_futu_quote_ctx()
            if quote_ctx is None:
                return None

            futu_code = symbol if "." in symbol else f"US.{symbol}"
            ret, data = quote_ctx.get_market_snapshot([futu_code])
            if ret != ft.RET_OK:
                reset_futu_quote_ctx()
                quote_ctx = _get_futu_quote_ctx()
                if quote_ctx is None:
                    return None
                ret, data = quote_ctx.get_market_snapshot([futu_code])

            if ret != ft.RET_OK or data is None or data.empty:
                return None

            row = data.iloc[0]
            prev_close = float(row["prev_close_price"]) if _is_valid_price(row.get("prev_close_price")) else None
            reg_price = float(row["last_price"]) if _is_valid_price(row.get("last_price")) else None

            price = None
            chg_pct = None
            session = session_hint

            if session_hint == "夜盘" and _is_valid_price(row.get("overnight_price")):
                price = float(row["overnight_price"])
                raw_chg = row.get("overnight_change_rate")
                if raw_chg is not None and math.isfinite(float(raw_chg)):
                    chg_pct = float(raw_chg)
                session = "夜盘"
            elif session_hint == "盘前" and _is_valid_price(row.get("pre_price")):
                price = float(row["pre_price"])
                raw_chg = row.get("pre_change_rate")
                if raw_chg is not None and math.isfinite(float(raw_chg)):
                    chg_pct = float(raw_chg)
                session = "盘前"
            elif session_hint == "盘后" and _is_valid_price(row.get("after_price")):
                price = float(row["after_price"])
                raw_chg = row.get("after_change_rate")
                if raw_chg is not None and math.isfinite(float(raw_chg)):
                    chg_pct = float(raw_chg)
                session = "盘后"
            elif reg_price is not None:
                price = reg_price
                session = session_hint

            if price is None:
                for col, sess, chg_col in [
                    ("after_price", "盘后", "after_change_rate"),
                    ("pre_price", "盘前", "pre_change_rate"),
                    ("overnight_price", "夜盘", "overnight_change_rate"),
                    ("last_price", session_hint, None),
                ]:
                    if _is_valid_price(row.get(col)):
                        price = float(row[col])
                        session = sess
                        if chg_col and row.get(chg_col) is not None and math.isfinite(float(row[chg_col])):
                            chg_pct = float(row[chg_col])
                        break

            if price is None:
                return None

            base_ref = prev_close or reg_price or price
            if chg_pct is None:
                chg_pct = ((price - base_ref) / base_ref * 100.0) if base_ref else 0.0

            return {
                "price": round(price, 4),
                "prev_close": round(base_ref, 4),
                "change_pct": round(chg_pct, 2),
                "session": session,
                "source": "FutuOpenD",
            }
        except Exception:
            reset_futu_quote_ctx()
            return None


def _fetch_yfinance_quote(symbol: str, session_hint: str) -> Optional[dict]:
    """使用 Yahoo Finance 获取实时报价（支持盘前 / 盘中 / 盘后）"""
    if yf is None:
        return None
    try:
        ticker = yf.Ticker(symbol)
        info = ticker.info or {}
        market_state = str(info.get("marketState") or "").upper()
        prev_close = info.get("regularMarketPreviousClose") or info.get("previousClose")
        reg_price = info.get("regularMarketPrice")
        reg_chg = info.get("regularMarketChangePercent")
        pre_price = info.get("preMarketPrice")
        pre_chg = info.get("preMarketChangePercent")
        post_price = info.get("postMarketPrice")
        post_chg = info.get("postMarketChangePercent")

        price = None
        chg_pct = None
        session = session_hint

        if (market_state == "PRE" or session_hint == "盘前") and _is_valid_price(pre_price):
            price = float(pre_price)
            session = "盘前"
            if pre_chg is not None and math.isfinite(float(pre_chg)):
                chg_pct = float(pre_chg)
        elif (market_state in ("POST", "POSTPOST") or session_hint in ("盘后", "夜盘", "休市")) and _is_valid_price(post_price):
            price = float(post_price)
            session = "盘后" if market_state in ("POST", "POSTPOST") or session_hint == "盘后" else session_hint
            if post_chg is not None and math.isfinite(float(post_chg)):
                chg_pct = float(post_chg)
        elif _is_valid_price(reg_price):
            price = float(reg_price)
            session = "盘中" if market_state == "REGULAR" else session_hint
            if reg_chg is not None and math.isfinite(float(reg_chg)):
                chg_pct = float(reg_chg)

        if price is None:
            if _is_valid_price(reg_price):
                price = float(reg_price)
                if reg_chg is not None and math.isfinite(float(reg_chg)):
                    chg_pct = float(reg_chg)
            else:
                try:
                    fast_last = ticker.fast_info.get("lastPrice")
                    fast_prev = ticker.fast_info.get("previousClose")
                    if _is_valid_price(fast_last):
                        price = float(fast_last)
                        prev_close = prev_close or fast_prev
                except Exception:
                    pass

        if price is None:
            return None

        base_ref = float(prev_close) if _is_valid_price(prev_close) else (float(reg_price) if _is_valid_price(reg_price) else price)
        if chg_pct is None:
            chg_pct = ((price - base_ref) / base_ref * 100.0) if base_ref else 0.0

        return {
            "price": round(price, 4),
            "prev_close": round(base_ref, 4),
            "change_pct": round(chg_pct, 2),
            "session": session,
            "source": "Yahoo Finance",
        }
    except Exception:
        return None


def _fetch_sina_quote(symbol: str, session_hint: str) -> Optional[dict]:
    """使用新浪财经接口获取美股全时段实时报价（支持夜盘 / 盘前 / 盘中 / 盘后）"""
    try:
        clean_sym = symbol.split(".")[-1].strip().lower()
        if not clean_sym:
            return None
        url = f"https://hq.sinajs.cn/list=gb_{clean_sym}"
        req = urllib.request.Request(
            url,
            headers={
                "Referer": "https://finance.sina.com.cn",
                "User-Agent": "Mozilla/5.0",
            },
        )
        with urllib.request.urlopen(req, timeout=3.0) as resp:
            raw = resp.read().decode("gbk", errors="ignore")
        if '="' not in raw:
            return None
        payload = raw.split('="', 1)[1].rsplit('"', 1)[0]
        if not payload:
            return None
        parts = payload.split(",")
        if len(parts) < 27:
            return None

        reg_price = float(parts[1]) if _is_valid_price(parts[1]) else None
        prev_close = float(parts[26]) if _is_valid_price(parts[26]) else None
        ext_price = float(parts[21]) if _is_valid_price(parts[21]) else None

        price = None
        chg_pct = None
        base_ref = None

        if session_hint in ("夜盘", "盘前", "盘后") and ext_price is not None:
            price = ext_price
            base_ref = reg_price or prev_close or price
            try:
                raw_ext_chg = float(parts[22])
                if math.isfinite(raw_ext_chg):
                    chg_pct = raw_ext_chg
            except (TypeError, ValueError):
                pass
        elif reg_price is not None:
            price = reg_price
            base_ref = prev_close or price
            try:
                raw_reg_chg = float(parts[2])
                if math.isfinite(raw_reg_chg):
                    chg_pct = raw_reg_chg
            except (TypeError, ValueError):
                pass

        if price is None:
            return None

        if chg_pct is None:
            chg_pct = ((price - base_ref) / base_ref * 100.0) if base_ref else 0.0

        return {
            "price": round(price, 4),
            "prev_close": round(base_ref, 4),
            "change_pct": round(chg_pct, 2),
            "session": session_hint,
            "source": "Sina Finance",
        }
    except Exception:
        return None


def fetch_realtime_quote(symbol: str) -> Optional[dict]:
    """拉取全时段美股实时报价：优先 FutuOpenD，其次新浪财经（含夜盘实时成交），否则降级 Yahoo Finance"""
    sym = symbol.strip().upper() or "NVDA"
    session_hint = get_us_market_session()
    quote = _fetch_futu_quote(sym, session_hint)
    if quote is None and session_hint in ("夜盘", "盘前", "盘后"):
        quote = _fetch_sina_quote(sym, session_hint)
    if quote is None:
        quote = _fetch_yfinance_quote(sym, session_hint)
    if quote is None:
        return None
    quote["symbol"] = sym
    quote["updated_at"] = datetime.now().strftime("%H:%M:%S")
    return quote
