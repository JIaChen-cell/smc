"""SMC / FVG / iFVG 量化结构分析工作台启动入口"""

import sys

for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        try:
            _stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass

from smc_fvg_ifvg_analyzer import _ensure_ascii_ca_bundle

_ensure_ascii_ca_bundle()

from app.paper_trading import PAPER_ENGINE, PaperTradingEngine, send_order_to_futu_simulate
from app.quotes import fetch_realtime_quote, reset_futu_quote_ctx as _reset_futu_quote_ctx
from app.server import SMCRequestHandler, start_server
from app.strategy import generate_trading_plan_and_stats, run_smc_payload

__all__ = [
    "PAPER_ENGINE",
    "PaperTradingEngine",
    "SMCRequestHandler",
    "fetch_realtime_quote",
    "generate_trading_plan_and_stats",
    "run_smc_payload",
    "send_order_to_futu_simulate",
    "start_server",
    "_reset_futu_quote_ctx",
]

if __name__ == "__main__":
    start_server(8765)
