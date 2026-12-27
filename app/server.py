import os
import json
import mimetypes
import threading
import webbrowser
import traceback
from urllib.parse import urlparse, parse_qs
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
import pandas as pd

from app.config import CHARTS_DIR, LAST_ANALYSIS_STATE, STATIC_DIR
from app.etf_zones import analyze_etf_zones
from app.paper_trading import PAPER_ENGINE, send_order_to_futu_simulate
from app.quotes import fetch_realtime_quote, reset_futu_quote_ctx
from app.scanner import get_cached_scan, scan_sp500
from app.dca import run_dca_analysis
from app.strategy import run_smc_payload
from app.valuation import run_valuation_analysis
from app.market_checkup import run_market_checkup
from app.outlook import run_outlook_analysis

_STATE_LOCK = threading.Lock()


class SMCRequestHandler(BaseHTTPRequestHandler):
    """处理前端静态资源与分析 API 请求的 HTTP 处理器"""

    def log_message(self, format, *args):
        pass

    def _send_bytes(self, content: bytes, content_type: str, status: int = 200):
        try:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(content)))
            self.end_headers()
            self.wfile.write(content)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _send_json(self, payload: dict, status: int = 200):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self._send_bytes(body, "application/json; charset=utf-8", status)

    def _serve_static(self, rel_path: str):
        safe_rel = os.path.normpath(rel_path).lstrip(os.sep)
        target = os.path.abspath(os.path.join(STATIC_DIR, safe_rel))
        if not target.startswith(os.path.abspath(STATIC_DIR)) or not os.path.isfile(target):
            self._send_json({"ok": False, "error": "Not Found"}, 404)
            return

        mime_type, _ = mimetypes.guess_type(target)
        if not mime_type:
            mime_type = "application/octet-stream"
        if mime_type.startswith("text/") or mime_type in ("application/javascript", "text/javascript"):
            mime_type = f"{mime_type}; charset=utf-8"

        with open(target, "rb") as f:
            self._send_bytes(f.read(), mime_type, 200)

    def do_GET(self):
        parsed = urlparse(self.path)
        path = parsed.path

        if path == "/" or path == "/index.html":
            self._serve_static("index.html")
            return

        if path.startswith("/static/"):
            self._serve_static(path[len("/static/"):])
            return

        if path == "/api/analyze":
            qs = parse_qs(parsed.query)
            symbol = qs.get("symbol", ["NVDA"])[0].strip().upper() or "NVDA"
            interval = qs.get("interval", ["4h"])[0].strip() or "4h"
            try:
                swing_len = int(qs.get("swing_length", ["4"])[0])
                min_fvg = float(qs.get("min_fvg", ["0.001"])[0])
            except (TypeError, ValueError):
                self._send_json({"ok": False, "error": "无效的查询参数：swing_length 需为整数，min_fvg 需为数字"}, 400)
                return
            try:
                with _STATE_LOCK:
                    result = run_smc_payload(symbol, interval, swing_len, min_fvg)
                self._send_json(result, 200)
            except Exception as exc:
                traceback.print_exc()
                self._send_json({"ok": False, "error": str(exc)}, 500)
            return

        if path == "/api/save_png":
            with _STATE_LOCK:
                analyzer = LAST_ANALYSIS_STATE.get("analyzer")
                if analyzer is None:
                    self._send_json({"ok": False, "error": "尚无已分析的数据可供导出"}, 400)
                    return
                symbol = LAST_ANALYSIS_STATE["symbol"]
                interval = LAST_ANALYSIS_STATE["interval"]
                data_label = LAST_ANALYSIS_STATE["data_label"]
            try:
                ts_str = pd.Timestamp.now().strftime("%Y%m%d_%H%M%S")
                out_path = os.path.join(CHARTS_DIR, f"SMC_{symbol}_{interval}_{ts_str}.png")

                analyzer.plot_chart(
                    title=f"{data_label} - SMC (BOS/CHoCH), FVG & iFVG Analysis",
                    max_bars=120,
                    save_path=out_path,
                    show_chart=False,
                )
                self._send_json({"ok": True, "path": out_path}, 200)
            except Exception as exc:
                self._send_json({"ok": False, "error": str(exc)}, 500)
            return

        if path == "/api/paper/state":
            self._send_json({"ok": True, "account": PAPER_ENGINE.get_summary()}, 200)
            return

        if path == "/api/scan_sp500":
            qs = parse_qs(parsed.query)
            if qs.get("cached", ["0"])[0] == "1":
                cached = get_cached_scan()
                if cached is not None:
                    self._send_json(cached, 200)
                    return
                self._send_json({"ok": True, "cached": False, "results": [], "matched_count": 0, "scanned_count": 0}, 200)
                return
            try:
                interval = qs.get("interval", ["4h"])[0].strip() or "4h"
                pool_size = int(qs.get("pool_size", ["30"])[0])
                max_dist = float(qs.get("max_dist", ["3.0"])[0])
                min_wr = float(qs.get("min_wr", ["50.0"])[0])
                swing_len = int(qs.get("swing_length", ["4"])[0])
                min_fvg = float(qs.get("min_fvg", ["-1"])[0])
            except (TypeError, ValueError):
                self._send_json({"ok": False, "error": "无效的扫描参数，请检查数值类型"}, 400)
                return
            try:
                result = scan_sp500(
                    interval=interval,
                    pool_size=pool_size,
                    max_dist=max_dist,
                    min_wr=min_wr,
                    swing_length=swing_len,
                    min_fvg=min_fvg,
                )
                self._send_json(result, 200)
            except Exception as exc:
                traceback.print_exc()
                self._send_json({"ok": False, "error": str(exc)}, 500)
            return

        if path == "/api/quote":
            qs = parse_qs(parsed.query)
            with _STATE_LOCK:
                default_symbol = LAST_ANALYSIS_STATE.get("symbol", "NVDA")
            symbol = qs.get("symbol", [default_symbol])[0].strip().upper() or "NVDA"
            quote = fetch_realtime_quote(symbol)
            if not quote:
                self._send_json({"ok": False, "error": "暂未获取到实时报价"}, 503)
                return
            price = quote["price"]
            with _STATE_LOCK:
                if LAST_ANALYSIS_STATE.get("symbol") == symbol:
                    LAST_ANALYSIS_STATE["latest_close"] = price
                    LAST_ANALYSIS_STATE["latest_high"] = max(LAST_ANALYSIS_STATE.get("latest_high", price), price)
                    if LAST_ANALYSIS_STATE.get("latest_low", 0.0) > 0:
                        LAST_ANALYSIS_STATE["latest_low"] = min(LAST_ANALYSIS_STATE["latest_low"], price)
                    else:
                        LAST_ANALYSIS_STATE["latest_low"] = price
            PAPER_ENGINE.update_market_tick(symbol, price, price, price)
            self._send_json({
                "ok": True,
                **quote,
                "paper_account": PAPER_ENGINE.get_summary(),
            }, 200)
            return

        if path == "/api/dca/analyze":
            qs = parse_qs(parsed.query)
            try:
                budget = float(qs.get("budget", ["225"])[0])
                qqqm_pct = float(qs.get("qqqm_pct", ["70"])[0])
                years = int(qs.get("years", ["3"])[0])
            except (TypeError, ValueError):
                self._send_json({"ok": False, "error": "无效的定投参数，请检查数值格式"}, 400)
                return
            freq = qs.get("freq", ["monthly"])[0].strip() or "monthly"
            fee_mode = qs.get("fee_mode", ["usmart_sg"])[0].strip() or "usmart_sg"
            force_refresh = qs.get("refresh", ["0"])[0] == "1"
            try:
                result = run_dca_analysis(
                    budget_usd=budget,
                    qqqm_pct=qqqm_pct,
                    freq=freq,
                    years=years,
                    fee_mode=fee_mode,
                    force_refresh=force_refresh,
                )
                self._send_json(result, 200)
            except Exception as exc:
                traceback.print_exc()
                self._send_json({"ok": False, "error": str(exc)}, 500)
            return

        if path == "/api/etf_zones":
            qs = parse_qs(parsed.query)
            raw_syms = qs.get("symbols", ["QQQM,SPY"])[0]
            symbols = [s.strip().upper() for s in raw_syms.split(",") if s.strip()]
            try:
                result = analyze_etf_zones(symbols)
                self._send_json(result, 200)
            except Exception as exc:
                traceback.print_exc()
                self._send_json({"ok": False, "error": str(exc)}, 500)
            return


        if path == "/api/valuation":
            qs = parse_qs(parsed.query)
            with _STATE_LOCK:
                default_symbol = LAST_ANALYSIS_STATE.get("symbol", "NVDA")
            symbol = qs.get("symbol", [default_symbol])[0].strip().upper() or default_symbol
            def _opt_float(key):
                raw = qs.get(key, [""])[0].strip()
                if not raw:
                    return None
                v = float(raw)
                return v / 100.0 if abs(v) > 1.0 else v
            try:
                wacc = _opt_float("wacc")
                growth = _opt_float("growth")
                term_g = _opt_float("term_g")
            except (TypeError, ValueError):
                self._send_json({"ok": False, "error": "无效的估值参数，请检查数字格式"}, 400)
                return
            force_refresh = qs.get("refresh", ["0"])[0] == "1"
            try:
                result = run_valuation_analysis(
                    symbol=symbol,
                    wacc_override=wacc,
                    growth_override=growth,
                    term_g_override=term_g,
                    force_refresh=force_refresh,
                )
                self._send_json(result, 200 if result.get("ok") else 400)
            except Exception as exc:
                traceback.print_exc()
                self._send_json({"ok": False, "error": str(exc)}, 500)
            return

        if path == "/api/market_checkup":
            qs = parse_qs(parsed.query)
            force_refresh = qs.get("refresh", ["0"])[0] == "1"
            try:
                result = run_market_checkup(force_refresh=force_refresh)
                self._send_json(result, 200 if result.get("ok") else 500)
            except Exception as exc:
                traceback.print_exc()
                self._send_json({"ok": False, "error": str(exc)}, 500)
            return

        if path == "/api/outlook":
            qs = parse_qs(parsed.query)
            symbol = qs.get("symbol", ["SPY"])[0].strip().upper() or "SPY"
            scope = qs.get("scope", ["both"])[0].strip() or "both"
            review = qs.get("review", ["1m"])[0].strip() or "1m"
            horizon = qs.get("horizon", ["1m"])[0].strip() or "1m"
            force_refresh = qs.get("refresh", ["0"])[0] == "1"
            try:
                result = run_outlook_analysis(
                    symbol=symbol,
                    scope=scope,
                    review=review,
                    horizon=horizon,
                    force_refresh=force_refresh,
                )
                self._send_json(result, 200 if result.get("ok") else 500)
            except ValueError as exc:
                self._send_json({"ok": False, "error": str(exc)}, 400)
            except Exception as exc:
                traceback.print_exc()
                self._send_json({"ok": False, "error": str(exc)}, 500)
            return

        self._send_json({"ok": False, "error": "Not Found"}, 404)

    def do_POST(self):
        parsed = urlparse(self.path)
        path = parsed.path
        content_len = int(self.headers.get("Content-Length", "0"))
        raw_body = self.rfile.read(content_len) if content_len > 0 else b"{}"
        try:
            data = json.loads(raw_body.decode("utf-8"))
        except Exception:
            data = {}

        if path == "/api/paper/order":
            try:
                acc = PAPER_ENGINE.place_order(data)
                self._send_json({"ok": True, "account": acc}, 200)
            except Exception as exc:
                self._send_json({"ok": False, "error": str(exc)}, 400)
            return

        if path == "/api/paper/close":
            try:
                acc = PAPER_ENGINE.close_position(
                    pos_id=str(data.get("id", "")),
                    exit_price=float(data.get("current_price", 0.0)),
                    reason="手动平仓/撤单",
                )
                self._send_json({"ok": True, "account": acc}, 200)
            except Exception as exc:
                self._send_json({"ok": False, "error": str(exc)}, 400)
            return

        if path == "/api/paper/reset":
            acc = PAPER_ENGINE.reset_account(100000.0)
            self._send_json({"ok": True, "account": acc}, 200)
            return

        if path == "/api/futu/order":
            try:
                res = send_order_to_futu_simulate(data)
                self._send_json({"ok": True, **res}, 200)
            except Exception as exc:
                self._send_json({"ok": False, "error": str(exc)}, 400)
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
    finally:
        reset_futu_quote_ctx()
