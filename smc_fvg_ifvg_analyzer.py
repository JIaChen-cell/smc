import os
import pandas as pd
import numpy as np
from dataclasses import dataclass
from typing import List, Optional, Dict, Any
import matplotlib.pyplot as plt
import matplotlib.patches as patches


def _ensure_ascii_ca_bundle():
    """Windows 下 libcurl 无法加载含非 ASCII 字符路径的 CA 证书，自动复制到纯英文路径。"""
    if os.name != "nt":
        return
    try:
        import certifi
        import shutil
        import tempfile

        src = certifi.where()
        if src.isascii():
            return

        candidates = [
            os.path.join(tempfile.gettempdir(), "smc_cacert.pem"),
            os.path.join(os.environ.get("PUBLIC", r"C:\Users\Public"), "smc_cacert.pem"),
        ]
        dst = next((p for p in candidates if p.isascii()), candidates[0])
        if not os.path.exists(dst) or os.path.getsize(dst) != os.path.getsize(src) or os.path.getmtime(dst) < os.path.getmtime(src):
            shutil.copyfile(src, dst)
        os.environ["CURL_CA_BUNDLE"] = dst
        os.environ["SSL_CERT_FILE"] = dst
    except Exception:
        pass


_ensure_ascii_ca_bundle()

try:
    import yfinance as yf
    HAS_YF = True
except ImportError:
    HAS_YF = False


@dataclass
class SwingPoint:
    """波段高低点数据结构"""
    index: int
    timestamp: Any
    price: float
    type: str  # 'HIGH' 或 'LOW'
    broken: bool = False


@dataclass
class StructureBreak:
    """市场结构突破数据结构 (BOS / CHoCH)"""
    index: int
    timestamp: Any
    type: str        # 'BOS' (顺势突破) 或 'CHoCH' (趋势转变)
    direction: str   # 'BULLISH' 或 'BEARISH'
    broken_price: float
    swing_index: int


@dataclass
class FVGZone:
    """公允价值缺口 (FVG) 及 反转缺口 (iFVG) 数据结构"""
    id: int
    created_index: int
    timestamp: Any
    direction: str   # 初始方向: 'BULLISH' 或 'BEARISH'
    top: float
    bottom: float
    mitigated: bool = False
    mitigated_index: Optional[int] = None
    # iFVG (Inversion FVG) 状态属性
    is_inverted: bool = False
    inverted_index: Optional[int] = None
    inverted_timestamp: Any = None
    ifvg_direction: Optional[str] = None  # 反转后的方向: 'BULLISH' 或 'BEARISH'
    ifvg_mitigated: bool = False
    ifvg_mitigated_index: Optional[int] = None


class SMCAnalyzer:
    """
    Smart Money Concepts (SMC) 核心分析引擎
    支持: Swing High/Low, BOS, CHoCH, FVG, 以及 iFVG 状态追踪
    """

    def __init__(self, df: pd.DataFrame, swing_length: int = 4, fvg_min_size_pct: float = 0.001):
        """
        :param df: 包含 ['open', 'high', 'low', 'close'] 列的 DataFrame
        :param swing_length: 确认波段高低点所需的左右 K 线数量 (无未来函数延迟确认)
        :param fvg_min_size_pct: 过滤微小缺口的最小价格百分比阈值 (例如 0.001 代表 0.1%)
        """
        required_cols = {'open', 'high', 'low', 'close'}
        df_copy = df.copy()
        df_copy.columns = [str(c).lower() for c in df_copy.columns]

        if not required_cols.issubset(set(df_copy.columns)):
            raise ValueError(f"输入数据必须包含列: {required_cols}")

        self.df = df_copy[['open', 'high', 'low', 'close']].dropna().copy()
        self.timestamps = self.df.index.tolist()
        self.df.reset_index(drop=True, inplace=True)

        self.swing_length = swing_length
        self.fvg_min_size_pct = fvg_min_size_pct

        self.swings: List[SwingPoint] = []
        self.structures: List[StructureBreak] = []
        self.fvgs: List[FVGZone] = []
        self.current_trend: str = "NEUTRAL"  # 'BULLISH', 'BEARISH', 'NEUTRAL'

    def run_analysis(self) -> Dict[str, Any]:
        """执行完整 SMC、FVG 与 iFVG 分析流程"""
        self._detect_swings_and_structure()
        self._detect_and_track_fvg_ifvg()

        active_fvgs = [f for f in self.fvgs if not f.is_inverted and not f.mitigated]
        active_ifvgs = [f for f in self.fvgs if f.is_inverted and not f.ifvg_mitigated]

        return {
            "current_trend": self.current_trend,
            "swings": self.swings,
            "structures": self.structures,
            "all_fvgs": self.fvgs,
            "active_fvgs": active_fvgs,
            "active_ifvgs": active_ifvgs,
        }

    def _detect_swings_and_structure(self):
        """无未来函数识别波段高低点 (Swing High/Low) 与结构突破 (BOS/CHoCH)"""
        n = len(self.df)
        highs = self.df['high'].values
        lows = self.df['low'].values
        closes = self.df['close'].values

        last_unbroken_high: Optional[SwingPoint] = None
        last_unbroken_low: Optional[SwingPoint] = None

        for i in range(n):
            # 1. 延迟 swing_length 根 K 线确认左侧 candidate 位置的波段极值 (杜绝未来函数)
            c = i - self.swing_length
            if c >= self.swing_length:
                window_highs = highs[c - self.swing_length: c + self.swing_length + 1]
                window_lows = lows[c - self.swing_length: c + self.swing_length + 1]

                # 判定 Swing High
                if highs[c] == np.max(window_highs) and np.sum(window_highs == highs[c]) == 1:
                    sp_high = SwingPoint(
                        index=c,
                        timestamp=self.timestamps[c],
                        price=float(highs[c]),
                        type='HIGH'
                    )
                    self.swings.append(sp_high)
                    last_unbroken_high = sp_high

                # 判定 Swing Low
                if lows[c] == np.min(window_lows) and np.sum(window_lows == lows[c]) == 1:
                    sp_low = SwingPoint(
                        index=c,
                        timestamp=self.timestamps[c],
                        price=float(lows[c]),
                        type='LOW'
                    )
                    self.swings.append(sp_low)
                    last_unbroken_low = sp_low

            # 2. 基于当前 K 线实体收盘价 (close) 判定 BOS 或 CHoCH
            if last_unbroken_high is not None and not last_unbroken_high.broken:
                if closes[i] > last_unbroken_high.price:
                    last_unbroken_high.broken = True
                    break_type = "CHoCH" if self.current_trend == "BEARISH" else "BOS"
                    self.current_trend = "BULLISH"
                    self.structures.append(
                        StructureBreak(
                            index=i,
                            timestamp=self.timestamps[i],
                            type=break_type,
                            direction="BULLISH",
                            broken_price=last_unbroken_high.price,
                            swing_index=last_unbroken_high.index
                        )
                    )

            if last_unbroken_low is not None and not last_unbroken_low.broken:
                if closes[i] < last_unbroken_low.price:
                    last_unbroken_low.broken = True
                    break_type = "CHoCH" if self.current_trend == "BULLISH" else "BOS"
                    self.current_trend = "BEARISH"
                    self.structures.append(
                        StructureBreak(
                            index=i,
                            timestamp=self.timestamps[i],
                            type=break_type,
                            direction="BEARISH",
                            broken_price=last_unbroken_low.price,
                            swing_index=last_unbroken_low.index
                        )
                    )

    def _detect_and_track_fvg_ifvg(self):
        """识别 3 K线公允价值缺口 (FVG) 并追踪其回补 (Mitigation) 与反转 (iFVG) 生命周期"""
        n = len(self.df)
        highs = self.df['high'].values
        lows = self.df['low'].values
        closes = self.df['close'].values
        fvg_counter = 1

        for i in range(2, n):
            # 1. 更新已有 FVG 与 iFVG 的状态
            for fvg in self.fvgs:
                if not fvg.is_inverted:
                    if fvg.direction == "BULLISH":
                        # 实体收盘价跌破看涨 FVG 下沿 -> 转化为看跌 iFVG
                        if closes[i] < fvg.bottom:
                            fvg.is_inverted = True
                            fvg.inverted_index = i
                            fvg.inverted_timestamp = self.timestamps[i]
                            fvg.ifvg_direction = "BEARISH"
                        # 影线回踩缺口上沿 -> 标记 FVG 已回补
                        elif not fvg.mitigated and lows[i] <= fvg.top:
                            fvg.mitigated = True
                            fvg.mitigated_index = i

                    elif fvg.direction == "BEARISH":
                        # 实体收盘价突破看跌 FVG 上沿 -> 转化为看涨 iFVG
                        if closes[i] > fvg.top:
                            fvg.is_inverted = True
                            fvg.inverted_index = i
                            fvg.inverted_timestamp = self.timestamps[i]
                            fvg.ifvg_direction = "BULLISH"
                        # 影线回测缺口下沿 -> 标记 FVG 已回补
                        elif not fvg.mitigated and highs[i] >= fvg.bottom:
                            fvg.mitigated = True
                            fvg.mitigated_index = i
                else:
                    # 追踪已转化为 iFVG 后的二次回测状态
                    if not fvg.ifvg_mitigated and fvg.inverted_index is not None and i > fvg.inverted_index:
                        if fvg.ifvg_direction == "BEARISH" and highs[i] >= fvg.bottom:
                            fvg.ifvg_mitigated = True
                            fvg.ifvg_mitigated_index = i
                        elif fvg.ifvg_direction == "BULLISH" and lows[i] <= fvg.top:
                            fvg.ifvg_mitigated = True
                            fvg.ifvg_mitigated_index = i

            # 2. 检测新形成的 FVG (第 i-2 根, 第 i-1 根, 第 i 根 K 线)
            mid_price = closes[i - 1] if closes[i - 1] > 0 else 1.0

            # 看涨 FVG: 第 3 根低点 > 第 1 根高点
            if lows[i] > highs[i - 2]:
                gap_size = lows[i] - highs[i - 2]
                if (gap_size / mid_price) >= self.fvg_min_size_pct:
                    self.fvgs.append(
                        FVGZone(
                            id=fvg_counter,
                            created_index=i,
                            timestamp=self.timestamps[i],
                            direction="BULLISH",
                            top=float(lows[i]),
                            bottom=float(highs[i - 2])
                        )
                    )
                    fvg_counter += 1

            # 看跌 FVG: 第 3 根高点 < 第 1 根低点
            elif highs[i] < lows[i - 2]:
                gap_size = lows[i - 2] - highs[i]
                if (gap_size / mid_price) >= self.fvg_min_size_pct:
                    self.fvgs.append(
                        FVGZone(
                            id=fvg_counter,
                            created_index=i,
                            timestamp=self.timestamps[i],
                            direction="BEARISH",
                            top=float(lows[i - 2]),
                            bottom=float(highs[i])
                        )
                    )
                    fvg_counter += 1

    def print_summary(self, symbol: str = "ASSET"):
        """打印结构与缺口分析摘要报告"""
        print("=" * 68)
        print(f"📊 SMC / FVG / iFVG 结构分析报告 | 标的: {symbol}")
        print("=" * 68)
        print(f"当前市场结构趋势 (Trend) : {self.current_trend}")
        print(f"识别波段高低点总数       : {len(self.swings)}")
        print(f"结构突破总数 (BOS/CHoCH) : {len(self.structures)}")

        if self.structures:
            print("\n--- 最近 5 次市场结构信号 (BOS / CHoCH) ---")
            for s in self.structures[-5:]:
                print(f"  [{s.timestamp}] {s.direction:7s} {s.type:5s} @ {s.broken_price:.2f}")

        active_fvgs = [f for f in self.fvgs if not f.is_inverted and not f.mitigated]
        print(f"\n--- 当前未回补的有效 FVG ({len(active_fvgs)} 个) ---")
        if not active_fvgs:
            print("  暂无未回补的常规 FVG")
        for f in active_fvgs[-6:]:
            print(f"  FVG #{f.id:<2d} | {f.direction:7s} | 区间: [{f.bottom:.2f} - {f.top:.2f}] | 形成时间: {f.timestamp}")

        active_ifvgs = [f for f in self.fvgs if f.is_inverted and not f.ifvg_mitigated]
        print(f"\n--- 当前未回测的有效反转 iFVG ({len(active_ifvgs)} 个) ---")
        if not active_ifvgs:
            print("  暂无未回测的 iFVG")
        for f in active_ifvgs[-6:]:
            print(
                f"  iFVG #{f.id:<2d} | 反转方向: {f.ifvg_direction:7s} | "
                f"区间: [{f.bottom:.2f} - {f.top:.2f}] | 反转时间: {f.inverted_timestamp}"
            )
        print("=" * 68)

    def plot_chart(
        self,
        title: str = "SMC, FVG & iFVG Analysis",
        max_bars: int = 120,
        save_path: Optional[str] = None,
        show_chart: bool = True
    ):
        """绘制 K 线、BOS/CHoCH 结构线、FVG 与 iFVG 区域可视化图表，并支持保存为本地图片"""
        total_bars = len(self.df)
        start_idx = max(0, total_bars - max_bars)
        sub_df = self.df.iloc[start_idx:].copy()

        fig, ax = plt.subplots(figsize=(15, 8), dpi=110)
        ax.set_facecolor("#0f172a")
        fig.patch.set_facecolor("#0f172a")

        # 1. 绘制 K 线蜡烛图
        for idx, row in sub_df.iterrows():
            color = "#10b981" if row['close'] >= row['open'] else "#ef4444"
            # 上下影线
            ax.plot([idx, idx], [row['low'], row['high']], color=color, linewidth=1.0, zorder=2)
            # 实体柱
            body_bottom = min(row['open'], row['close'])
            body_height = max(abs(row['close'] - row['open']), 1e-6)
            rect = patches.Rectangle(
                (idx - 0.32, body_bottom), 0.64, body_height,
                facecolor=color, edgecolor=color, zorder=3
            )
            ax.add_patch(rect)

        # 2. 绘制 BOS / CHoCH 结构突破线
        for s in self.structures:
            if s.index >= start_idx:
                line_start = max(start_idx, s.swing_index)
                line_color = "#38bdf8" if s.direction == "BULLISH" else "#fb7185"
                line_style = "-" if s.type == "CHoCH" else "--"
                ax.plot(
                    [line_start, s.index], [s.broken_price, s.broken_price],
                    color=line_color, linestyle=line_style, linewidth=1.3, zorder=4
                )
                mid_x = (line_start + s.index) / 2
                ax.text(
                    mid_x, s.broken_price, f"{s.type}",
                    color=line_color, fontsize=8, fontweight="bold",
                    ha="center", va="bottom" if s.direction == "BULLISH" else "top", zorder=5
                )

        # 3. 绘制 FVG 与 iFVG 矩形区域
        for f in self.fvgs:
            # 常规 FVG 区域
            fvg_end = f.inverted_index if f.is_inverted else (f.mitigated_index if f.mitigated else total_bars - 1)
            if fvg_end is not None and fvg_end >= start_idx:
                draw_start = max(start_idx, f.created_index)
                width = max(1, fvg_end - draw_start)
                fvg_color = "#22c55e" if f.direction == "BULLISH" else "#f43f5e"
                alpha_val = 0.25 if (not f.mitigated and not f.is_inverted) else 0.08
                rect = patches.Rectangle(
                    (draw_start, f.bottom), width, f.top - f.bottom,
                    facecolor=fvg_color, edgecolor=fvg_color, alpha=alpha_val, linewidth=0.8, zorder=1
                )
                ax.add_patch(rect)
                if not f.mitigated and not f.is_inverted:
                    ax.text(
                        draw_start + 0.3, (f.top + f.bottom) / 2, f"FVG #{f.id}",
                        color=fvg_color, fontsize=7.5, va="center", alpha=0.9
                    )

            # 反转后的 iFVG 区域
            if f.is_inverted and f.inverted_index is not None:
                ifvg_end = f.ifvg_mitigated_index if f.ifvg_mitigated else (total_bars - 1)
                if ifvg_end is not None and ifvg_end >= start_idx:
                    draw_start = max(start_idx, f.inverted_index)
                    width = max(1, ifvg_end - draw_start)
                    ifvg_color = "#3b82f6" if f.ifvg_direction == "BULLISH" else "#f59e0b"
                    alpha_val = 0.30 if not f.ifvg_mitigated else 0.10
                    rect = patches.Rectangle(
                        (draw_start, f.bottom), width, f.top - f.bottom,
                        facecolor=ifvg_color, edgecolor=ifvg_color, linestyle=":",
                        alpha=alpha_val, linewidth=1.1, zorder=1
                    )
                    ax.add_patch(rect)
                    if not f.ifvg_mitigated:
                        ax.text(
                            draw_start + 0.3, (f.top + f.bottom) / 2, f"iFVG #{f.id}",
                            color=ifvg_color, fontsize=7.5, fontweight="bold", va="center"
                        )

        # 坐标轴与样式美化
        tick_step = max(1, len(sub_df) // 10)
        tick_indices = list(range(start_idx, total_bars, tick_step))
        # 日线及以上周期仅显示日期 (YYYY-MM-DD)，日内周期显示完整日期与时间
        is_daily_or_above = all(
            getattr(ts, "hour", 0) == 0 and getattr(ts, "minute", 0) == 0
            for ts in self.timestamps[:min(10, len(self.timestamps))]
        )
        fmt_len = 10 if is_daily_or_above else 16
        tick_labels = [str(self.timestamps[i])[:fmt_len] for i in tick_indices]
        ax.set_xticks(tick_indices)
        ax.set_xticklabels(tick_labels, rotation=25, ha="right", color="#94a3b8", fontsize=8)
        ax.tick_params(axis='y', colors="#94a3b8")
        ax.grid(True, color="#1e293b", linestyle="--", linewidth=0.6)
        ax.set_title(title, color="#f8fafc", fontsize=13, fontweight="bold", pad=12)
        ax.set_ylabel("Price", color="#94a3b8")

        for spine in ax.spines.values():
            spine.set_color("#334155")

        plt.tight_layout()

        # 保存高清图表到本地 (必须在 plt.show() 之前调用，且保留深色背景)
        if save_path:
            save_dir = os.path.dirname(save_path)
            if save_dir:
                os.makedirs(save_dir, exist_ok=True)
            plt.savefig(
                save_path,
                dpi=200,
                bbox_inches="tight",
                facecolor=fig.get_facecolor()
            )
            print(f"✅ 分析图表已自动保存至: {os.path.abspath(save_path)}")

        if show_chart:
            plt.show()
        else:
            plt.close(fig)


def generate_mock_ohlc(periods: int = 120, seed: int = 42) -> pd.DataFrame:
    """生成带趋势波段与价格缺口特征的模拟 K 线数据 (网络异常时的备用数据源)"""
    np.random.seed(seed)
    dates = pd.date_range(end=pd.Timestamp.now().floor("4h"), periods=periods, freq="4h")
    prices = [100.0]
    for i in range(1, periods):
        drift = 0.25 if (i // 30) % 2 == 0 else -0.22
        shock = np.random.normal(drift, 1.3)
        prices.append(max(10.0, prices[-1] + shock))

    data = []
    for i, close in enumerate(prices):
        open_p = prices[i - 1] if i > 0 else close - 0.3
        high_p = max(open_p, close) + abs(np.random.normal(0, 0.7))
        low_p = min(open_p, close) - abs(np.random.normal(0, 0.7))
        data.append({"open": open_p, "high": high_p, "low": low_p, "close": close})

    return pd.DataFrame(data, index=dates)


def fetch_us_stock_data(ticker: str = "NVDA", period: str = "3mo", interval: str = "4h") -> pd.DataFrame:
    """
    通过 yfinance 获取美股真实 OHLC 数据 (支持自动合成 4h 周期)
    :param ticker: 美股代码，例如 'NVDA' (英伟达), 'AAPL' (苹果), 'TSLA' (特斯拉), 'SPY' (标普500 ETF)
    :param period: 数据周期，如 '1mo', '3mo', '6mo', '1y'
    :param interval: K线级别，如 '15m', '1h', '4h', '1d'
    """
    if not HAS_YF:
        raise ImportError("未安装 yfinance，请先在终端运行: pip install yfinance")

    # yfinance 原生不支持 '4h'，需先拉取 '1h' 数据再按美股交易时段进行 4 根 K 线聚合
    fetch_interval = "1h" if interval.lower() == "4h" else interval

    print(f"正在拉取美股 [{ticker}] 的 {interval} 级别行情数据 (周期: {period})...")
    df = yf.download(ticker, period=period, interval=fetch_interval, progress=False, auto_adjust=True)

    if df.empty:
        raise ValueError(f"未能获取到 [{ticker}] 的数据，请检查代码是否正确或网络连接。")

    # 兼容新版 yfinance 返回的 MultiIndex 列名
    if isinstance(df.columns, pd.MultiIndex):
        df.columns = df.columns.get_level_values(0)

    df.columns = [str(c).lower() for c in df.columns]
    df = df[['open', 'high', 'low', 'close']].dropna()

    # 若指定为 4h，按美股每个交易日内的每 4 根 1H K 线合成为 1 根 4H K 线 (避免跨夜/周末产生空K线)
    if interval.lower() == "4h":
        df['trade_date'] = df.index.date
        df['bar_group'] = df.groupby('trade_date').cumcount() // 4

        df_4h = df.groupby(['trade_date', 'bar_group']).agg(
            timestamp=('open', lambda x: x.index[0]),
            open=('open', 'first'),
            high=('high', 'max'),
            low=('low', 'min'),
            close=('close', 'last')
        )
        df = df_4h.set_index('timestamp')[['open', 'high', 'low', 'close']]

    return df


if __name__ == "__main__":
    # 预设各 K 线周期对应的最佳回溯跨度与缺口过滤阈值
    TIMEFRAME_PRESETS = {
        "1": ("15m", "1mo", 0.0005),
        "2": ("1h",  "2mo", 0.0008),
        "3": ("4h",  "3mo", 0.0010),
        "4": ("1d",  "1y",  0.0020),
        "5": ("1wk", "3y",  0.0030),
    }

    print("=== 美股 SMC / FVG / iFVG 交互式分析 ===")
    raw_symbol = input("请输入美股代码 (如 NVDA / AAPL / TSLA，直接回车默认 NVDA): ").strip().upper()
    SYMBOL = raw_symbol if raw_symbol else "NVDA"

    print("请选择 K 线周期: [1] 15分钟  [2] 1小时  [3] 4小时(默认)  [4] 日线(1D)  [5] 周线(1W)")
    choice = input("请输入序号 1-5 (直接回车默认 3): ").strip()
    INTERVAL, PERIOD, MIN_FVG_PCT = TIMEFRAME_PRESETS.get(choice, ("4h", "3mo", 0.0010))

    try:
        # 1. 拉取美股真实 K 线数据
        df_ohlc = fetch_us_stock_data(ticker=SYMBOL, period=PERIOD, interval=INTERVAL)
        data_label = f"{SYMBOL} ({INTERVAL})"
    except Exception as e:
        print(f"⚠️ 获取美股数据失败 ({e})，自动切换为模拟数据进行演示...\n")
        df_ohlc = generate_mock_ohlc(periods=120, seed=108)
        data_label = "MOCK_DATA"

    # 2. 初始化并运行 SMC 分析器
    analyzer = SMCAnalyzer(df=df_ohlc, swing_length=4, fvg_min_size_pct=MIN_FVG_PCT)
    results = analyzer.run_analysis()

    # 3. 打印分析结果摘要
    analyzer.print_summary(symbol=data_label)

    # 4. 可视化展示并自动保存高清 PNG 图表到 smc_charts 文件夹
    timestamp_str = pd.Timestamp.now().strftime("%Y%m%d_%H%M%S")
    chart_file = os.path.join("smc_charts", f"SMC_{SYMBOL}_{INTERVAL}_{timestamp_str}.png")
    analyzer.plot_chart(
        title=f"{data_label} - SMC (BOS/CHoCH), FVG & iFVG Analysis",
        max_bars=120,
        save_path=chart_file
    )