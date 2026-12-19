import os
import sys

# 项目根目录 (/Users/chen/Desktop/A/gemini/smc)
BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STATIC_DIR = os.path.join(BASE_DIR, "static")
CHARTS_DIR = os.path.join(BASE_DIR, "smc_charts")
PAPER_DB_PATH = os.path.join(BASE_DIR, "paper_trading_account.json")

if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)

try:
    from smc_fvg_ifvg_analyzer import (
        SMCAnalyzer,
        aggregate_4h_ohlc,
        fetch_us_stock_data,
        generate_mock_ohlc,
        local_atr_from_candles,
    )
except ImportError as e:
    print(f"❌ 导入 smc_fvg_ifvg_analyzer.py 失败: {e}")
    print("请确保 smc_web_dashboard.py 与 smc_fvg_ifvg_analyzer.py 位于同一个文件夹中！")
    sys.exit(1)

# 周期预设映射：(默认回溯跨度, 默认最小FVG比例)
TIMEFRAME_CONFIG = {
    "15m": ("1mo", 0.0005),
    "1h":  ("2mo", 0.0008),
    "4h":  ("3mo", 0.0010),
    "1d":  ("1y",  0.0020),
    "1wk": ("3y",  0.0030),
}

# 全局缓存最近一次分析结果，方便一键导出高清 PNG 到 smc_charts 目录
LAST_ANALYSIS_STATE = {
    "analyzer": None,
    "symbol": "NVDA",
    "interval": "4h",
    "data_label": "NVDA (4h)",
    "latest_close": 0.0,
    "latest_high": 0.0,
    "latest_low": 0.0,
}
