import os
from dataclasses import dataclass
from typing import Any, Dict, List, Optional

import matplotlib
matplotlib.use("Agg")
import matplotlib.patches as patches
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd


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
    swept: bool = False
    swept_index: Optional[int] = None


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
class LiquidityLevel:
    """等高/等低点流动性池 (EQH / EQL)"""
    id: int
    kind: str  # 'EQH' 或 'EQL'
    price: float
    first_index: int
    second_index: int
    timestamp: Any
    swept: bool = False
    swept_index: Optional[int] = None


@dataclass
class LiquiditySweep:
    """流动性扫荡/假突破回收事件"""
    index: int
    timestamp: Any
    direction: str   # 'BULLISH' (扫低收回) 或 'BEARISH' (扫高收回)
    swept_price: float
    swing_index: int
    kind: str = "SWING"  # 'SWING' / 'EQH' / 'EQL'


@dataclass
class OrderBlock:
    """订单块 (Order Block) 数据结构"""
    id: int
    created_index: int
    timestamp: Any
    direction: str   # 'BULLISH' 或 'BEARISH'
    top: float
    bottom: float
    swing_index: int
    broken_price: float
    mitigated: bool = False
    mitigated_index: Optional[int] = None
    invalidated: bool = False
    invalidated_index: Optional[int] = None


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
    # 分级回补追踪
    mitigation_status: str = "UNMITIGATED"  # 'UNMITIGATED', 'PARTIAL', 'CE_FILLED', 'FILLED'
    fill_ratio: float = 0.0
    ce_filled: bool = False
    ce_filled_index: Optional[int] = None
    # 机构位移与成交量验证
    displacement_score: float = 1.0
    gap_atr_ratio: float = 0.0
    volume_ratio: Optional[float] = None
    is_strong: bool = False
    # iFVG (Inversion FVG) 状态属性
    is_inverted: bool = False
    inverted_index: Optional[int] = None
    inverted_timestamp: Any = None
    ifvg_direction: Optional[str] = None  # 反转后的方向: 'BULLISH' 或 'BEARISH'
    ifvg_mitigated: bool = False
    ifvg_mitigated_index: Optional[int] = None
    ifvg_mitigation_status: str = "UNMITIGATED"
    ifvg_fill_ratio: float = 0.0
    ifvg_invalidated: bool = False
    ifvg_invalidated_index: Optional[int] = None


def compute_true_range_array(highs: np.ndarray, lows: np.ndarray, closes: np.ndarray) -> np.ndarray:
    """计算包含隔夜跳空的标准 True Range (TR) 序列"""
    n = len(closes)
    if n == 0:
        return np.array([], dtype=float)
    tr = np.empty(n, dtype=float)
    tr[0] = max(float(highs[0] - lows[0]), 0.0)
    if n > 1:
        hl = highs[1:] - lows[1:]
        hc = np.abs(highs[1:] - closes[:-1])
        lc = np.abs(lows[1:] - closes[:-1])
        tr[1:] = np.maximum(hl, np.maximum(hc, lc))
    return tr


def compute_atr_array(highs: np.ndarray, lows: np.ndarray, closes: np.ndarray, window: int = 14) -> np.ndarray:
    """计算无未来函数的标准滚动 ATR 序列（含跳空修正）"""
    tr = compute_true_range_array(highs, lows, closes)
    if len(tr) == 0:
        return tr
    return pd.Series(tr).rolling(window=max(1, int(window)), min_periods=1).mean().to_numpy(dtype=float)


def local_atr_from_candles(candles: list, end_index: int, window: int = 14) -> float:
    """基于 candle 字典列表计算截止 end_index 的局部标准 TR-ATR（无未来函数）"""
    if not candles:
        return 0.5
    end_idx = max(0, min(int(end_index), len(candles) - 1))
    start_idx = max(0, end_idx - window)
    subset = candles[start_idx : end_idx + 1]
    if not subset:
        return 0.5
    highs = np.array([float(c["high"]) for c in subset], dtype=float)
    lows = np.array([float(c["low"]) for c in subset], dtype=float)
    closes = np.array([float(c["close"]) for c in subset], dtype=float)
    tr = compute_true_range_array(highs, lows, closes)
    # 如果多取了一根用作 prev_close，跳过第 0 根只平均最近 window 根
    if len(tr) > window:
        tr = tr[-window:]
    val = float(np.mean(tr)) if len(tr) > 0 else 0.0
    if val <= 1e-9 or not np.isfinite(val):
        ref_close = float(subset[-1]["close"])
        return max(ref_close * 0.015, 0.5)
    return val


def aggregate_4h_ohlc(df: pd.DataFrame) -> pd.DataFrame:
    """
    将美股 1H K 线按交易日合成为 4H K 线（避免跨夜/周末产生空 K 线，并汇总成交量）。
    美股常规盘 6.5h 返回 7 根 1H bar，会分为 09:30-13:30 (4 根) 与 13:30-16:00 (3 根) 两段，
    同时保留 bar_count 列以便下游识别尾盘短 bar。
    """
    work = df.copy()
    has_vol = "volume" in work.columns
    work["_trade_date"] = work.index.date
    work["_bar_group"] = work.groupby("_trade_date").cumcount() // 4
    work["_ts"] = work.index

    agg_spec: Dict[str, Any] = {
        "timestamp": ("_ts", "first"),
        "open": ("open", "first"),
        "high": ("high", "max"),
        "low": ("low", "min"),
        "close": ("close", "last"),
        "bar_count": ("open", "size"),
    }
    if has_vol:
        agg_spec["volume"] = ("volume", "sum")

    df_4h = work.groupby(["_trade_date", "_bar_group"], sort=True).agg(**agg_spec)
    cols = ["open", "high", "low", "close"] + (["volume"] if has_vol else []) + ["bar_count"]
    return df_4h.set_index("timestamp")[cols]


class SMCAnalyzer:
    """
    Smart Money Concepts (SMC) 核心分析引擎
    支持: Swing High/Low, 多未破结构追踪 BOS/CHoCH, EQH/EQL 流动性池,
          Liquidity Sweep, Order Block (OB), 分级回补 FVG/iFVG 与位移/量能评分,
          以及 Premium/Discount/OTE 交易区间计算。
    """

    def __init__(self, df: pd.DataFrame, swing_length: int = 4, fvg_min_size_pct: float = 0.001):
        """
        :param df: 包含 ['open', 'high', 'low', 'close'] 列的 DataFrame，可选 'volume'、'bar_count'
        :param swing_length: 确认波段高低点所需的左右 K 线数量 (无未来函数延迟确认)
        :param fvg_min_size_pct: 过滤微小缺口的最小价格百分比阈值 (例如 0.001 代表 0.1%)
        """
        required_cols = {"open", "high", "low", "close"}
        df_copy = df.copy()
        df_copy.columns = [str(c).lower() for c in df_copy.columns]

        if not required_cols.issubset(set(df_copy.columns)):
            raise ValueError(f"输入数据必须包含列: {required_cols}")

        keep_cols = ["open", "high", "low", "close"]
        self.has_volume = "volume" in df_copy.columns
        if self.has_volume:
            keep_cols.append("volume")
        if "bar_count" in df_copy.columns:
            keep_cols.append("bar_count")

        self.df = df_copy[keep_cols].dropna(subset=["open", "high", "low", "close"]).copy()
        if self.has_volume:
            self.df["volume"] = pd.to_numeric(self.df["volume"], errors="coerce").fillna(0.0)
        self.timestamps = self.df.index.tolist()
        self.df.reset_index(drop=True, inplace=True)

        self.swing_length = max(2, int(swing_length))
        self.fvg_min_size_pct = max(0.0, float(fvg_min_size_pct))

        self.atr_series = compute_atr_array(
            self.df["high"].to_numpy(dtype=float),
            self.df["low"].to_numpy(dtype=float),
            self.df["close"].to_numpy(dtype=float),
            window=14,
        )

        self.swings: List[SwingPoint] = []
        self.structures: List[StructureBreak] = []
        self.liquidity_levels: List[LiquidityLevel] = []
        self.sweeps: List[LiquiditySweep] = []
        self.order_blocks: List[OrderBlock] = []
        self.fvgs: List[FVGZone] = []
        self.dealing_range: Dict[str, Any] = {}
        self.current_trend: str = "NEUTRAL"  # 'BULLISH', 'BEARISH', 'NEUTRAL'

    def run_analysis(self) -> Dict[str, Any]:
        """执行完整 SMC、Liquidity、Order Block、FVG/iFVG 与 OTE 区间分析流程"""
        self._detect_swings_and_structure()
        self._detect_and_track_fvg_ifvg()
        self._compute_dealing_range()

        active_fvgs = [f for f in self.fvgs if not f.is_inverted and not f.mitigated]
        active_ifvgs = [f for f in self.fvgs if f.is_inverted and not f.ifvg_mitigated and not f.ifvg_invalidated]
        active_obs = [ob for ob in self.order_blocks if not ob.invalidated]

        return {
            "current_trend": self.current_trend,
            "swings": self.swings,
            "structures": self.structures,
            "liquidity_levels": self.liquidity_levels,
            "sweeps": self.sweeps,
            "order_blocks": self.order_blocks,
            "active_order_blocks": active_obs,
            "all_fvgs": self.fvgs,
            "active_fvgs": active_fvgs,
            "active_ifvgs": active_ifvgs,
            "dealing_range": self.dealing_range,
        }

    def _register_eq_liquidity(self, new_sp: SwingPoint, prior_unbroken: List[SwingPoint], liq_id_counter: int) -> int:
        """检查新确认的波段极值是否与近期未破同类极值形成 EQH / EQL 流动性池"""
        idx = new_sp.index
        atr_val = float(self.atr_series[idx]) if idx < len(self.atr_series) else max(new_sp.price * 0.015, 0.5)
        tol = max(atr_val * 0.22, new_sp.price * 0.0015)
        kind = "EQH" if new_sp.type == "HIGH" else "EQL"

        for prev in reversed(prior_unbroken):
            gap_bars = idx - prev.index
            if gap_bars > 90:
                break
            if gap_bars < self.swing_length:
                continue
            if abs(prev.price - new_sp.price) <= tol:
                avg_price = float((prev.price + new_sp.price) / 2.0)
                # 避免对同一价位重复注册
                dup = any(
                    lv.kind == kind and not lv.swept and abs(lv.price - avg_price) <= tol
                    for lv in self.liquidity_levels
                )
                if not dup:
                    self.liquidity_levels.append(
                        LiquidityLevel(
                            id=liq_id_counter,
                            kind=kind,
                            price=avg_price,
                            first_index=prev.index,
                            second_index=new_sp.index,
                            timestamp=new_sp.timestamp,
                        )
                    )
                    liq_id_counter += 1
                break
        return liq_id_counter

    def _create_order_block(
        self,
        break_idx: int,
        swing_idx: int,
        direction: str,
        broken_price: float,
        ob_id: int,
    ) -> Optional[OrderBlock]:
        """在 BOS/CHoCH 突破前的起涨/起跌波段内寻找最后一根反向 K 线作为订单块 (OB)"""
        opens = self.df["open"].values
        highs = self.df["high"].values
        lows = self.df["low"].values
        closes = self.df["close"].values

        search_start = max(swing_idx, break_idx - 15, 0)
        ob_idx = None
        for k in range(break_idx - 1, search_start - 1, -1):
            if direction == "BULLISH" and closes[k] < opens[k]:
                ob_idx = k
                break
            if direction == "BEARISH" and closes[k] > opens[k]:
                ob_idx = k
                break

        if ob_idx is None:
            return None

        top = float(highs[ob_idx])
        bottom = float(lows[ob_idx])
        if top <= bottom:
            return None

        # 过滤过宽的异常大阴/大阳 OB，若超过 2.8 ATR 则取实体范围
        atr_val = float(self.atr_series[ob_idx]) if ob_idx < len(self.atr_series) else (top - bottom)
        if atr_val > 0 and (top - bottom) > atr_val * 2.8:
            top = float(max(opens[ob_idx], closes[ob_idx]))
            bottom = float(min(opens[ob_idx], closes[ob_idx]))
            if top <= bottom:
                return None

        # 避免与已有未失效 OB 完全重复
        for existing in self.order_blocks[-8:]:
            if not existing.invalidated and existing.direction == direction and existing.created_index == ob_idx:
                return None

        return OrderBlock(
            id=ob_id,
            created_index=ob_idx,
            timestamp=self.timestamps[ob_idx],
            direction=direction,
            top=top,
            bottom=bottom,
            swing_index=swing_idx,
            broken_price=float(broken_price),
        )

    def _detect_swings_and_structure(self):
        """无未来函数识别 Swing High/Low、多未破结构 BOS/CHoCH、EQH/EQL、Sweep 与 OB"""
        n = len(self.df)
        highs = self.df["high"].values
        lows = self.df["low"].values
        closes = self.df["close"].values

        unbroken_highs: List[SwingPoint] = []
        unbroken_lows: List[SwingPoint] = []
        liq_id_counter = 1
        ob_id_counter = 1

        for i in range(n):
            # 1. 延迟 swing_length 根 K 线确认左侧 candidate 位置的波段极值 (杜绝未来函数)
            c = i - self.swing_length
            if c >= self.swing_length:
                left_highs = highs[c - self.swing_length : c]
                right_highs = highs[c + 1 : c + self.swing_length + 1]
                left_lows = lows[c - self.swing_length : c]
                right_lows = lows[c + 1 : c + self.swing_length + 1]

                # 允许等值平台极值（右侧严格回落/反弹时确认一次），从而保留双顶/双底 (EQH/EQL)
                if highs[c] >= np.max(left_highs) and highs[c] > np.max(right_highs):
                    sp_high = SwingPoint(
                        index=c,
                        timestamp=self.timestamps[c],
                        price=float(highs[c]),
                        type="HIGH",
                    )
                    self.swings.append(sp_high)
                    liq_id_counter = self._register_eq_liquidity(sp_high, unbroken_highs, liq_id_counter)
                    unbroken_highs.append(sp_high)

                if lows[c] <= np.min(left_lows) and lows[c] < np.min(right_lows):
                    sp_low = SwingPoint(
                        index=c,
                        timestamp=self.timestamps[c],
                        price=float(lows[c]),
                        type="LOW",
                    )
                    self.swings.append(sp_low)
                    liq_id_counter = self._register_eq_liquidity(sp_low, unbroken_lows, liq_id_counter)
                    unbroken_lows.append(sp_low)

            # 2. 更新已有 Order Block 回测与失效状态
            for ob in self.order_blocks:
                if ob.invalidated or i <= ob.created_index:
                    continue
                if ob.direction == "BULLISH":
                    if closes[i] < ob.bottom:
                        ob.invalidated = True
                        ob.invalidated_index = i
                    elif not ob.mitigated and lows[i] <= ob.top:
                        ob.mitigated = True
                        ob.mitigated_index = i
                else:
                    if closes[i] > ob.top:
                        ob.invalidated = True
                        ob.invalidated_index = i
                    elif not ob.mitigated and highs[i] >= ob.bottom:
                        ob.mitigated = True
                        ob.mitigated_index = i

            # 3. 检查未破 Swing High：实体突破 (BOS/CHoCH) 或影线假突破扫荡 (Liquidity Sweep)
            broken_high_list = [sp for sp in unbroken_highs if not sp.broken and closes[i] > sp.price]
            if broken_high_list:
                # 选取被突破的最高波段高点作为代表信号，避免一根大阳线刷多条重复 BOS
                rep_high = max(broken_high_list, key=lambda x: x.price)
                for sp in broken_high_list:
                    sp.broken = True
                break_type = "CHoCH" if self.current_trend == "BEARISH" else "BOS"
                self.current_trend = "BULLISH"
                self.structures.append(
                    StructureBreak(
                        index=i,
                        timestamp=self.timestamps[i],
                        type=break_type,
                        direction="BULLISH",
                        broken_price=rep_high.price,
                        swing_index=rep_high.index,
                    )
                )
                ob = self._create_order_block(i, rep_high.index, "BULLISH", rep_high.price, ob_id_counter)
                if ob is not None:
                    self.order_blocks.append(ob)
                    ob_id_counter += 1
            else:
                # 影线刺穿前高但实体收回 -> 看跌 Liquidity Sweep (扫 BSL)
                swept_highs = [sp for sp in unbroken_highs if not sp.broken and not sp.swept and highs[i] > sp.price and closes[i] <= sp.price]
                if swept_highs:
                    rep_sw = max(swept_highs, key=lambda x: x.price)
                    for sp in swept_highs:
                        sp.swept = True
                        sp.swept_index = i
                    is_eqh = any(
                        lv.kind == "EQH" and not lv.swept and abs(lv.price - rep_sw.price) <= max(self.atr_series[i] * 0.25, rep_sw.price * 0.002)
                        for lv in self.liquidity_levels
                    )
                    self.sweeps.append(
                        LiquiditySweep(
                            index=i,
                            timestamp=self.timestamps[i],
                            direction="BEARISH",
                            swept_price=rep_sw.price,
                            swing_index=rep_sw.index,
                            kind="EQH" if is_eqh else "SWING",
                        )
                    )

            # 4. 检查未破 Swing Low：实体跌破 (BOS/CHoCH) 或影线假跌破收回 (Liquidity Sweep)
            broken_low_list = [sp for sp in unbroken_lows if not sp.broken and closes[i] < sp.price]
            if broken_low_list:
                rep_low = min(broken_low_list, key=lambda x: x.price)
                for sp in broken_low_list:
                    sp.broken = True
                break_type = "CHoCH" if self.current_trend == "BULLISH" else "BOS"
                self.current_trend = "BEARISH"
                self.structures.append(
                    StructureBreak(
                        index=i,
                        timestamp=self.timestamps[i],
                        type=break_type,
                        direction="BEARISH",
                        broken_price=rep_low.price,
                        swing_index=rep_low.index,
                    )
                )
                ob = self._create_order_block(i, rep_low.index, "BEARISH", rep_low.price, ob_id_counter)
                if ob is not None:
                    self.order_blocks.append(ob)
                    ob_id_counter += 1
            else:
                # 影线刺穿前低但实体收回 -> 看涨 Liquidity Sweep (扫 SSL)
                swept_lows = [sp for sp in unbroken_lows if not sp.broken and not sp.swept and lows[i] < sp.price and closes[i] >= sp.price]
                if swept_lows:
                    rep_sw = min(swept_lows, key=lambda x: x.price)
                    for sp in swept_lows:
                        sp.swept = True
                        sp.swept_index = i
                    is_eql = any(
                        lv.kind == "EQL" and not lv.swept and abs(lv.price - rep_sw.price) <= max(self.atr_series[i] * 0.25, rep_sw.price * 0.002)
                        for lv in self.liquidity_levels
                    )
                    self.sweeps.append(
                        LiquiditySweep(
                            index=i,
                            timestamp=self.timestamps[i],
                            direction="BULLISH",
                            swept_price=rep_sw.price,
                            swing_index=rep_sw.index,
                            kind="EQL" if is_eql else "SWING",
                        )
                    )

            # 5. 更新 EQH/EQL 流动性池被扫状态
            for lv in self.liquidity_levels:
                if lv.swept or i <= lv.second_index + self.swing_length:
                    continue
                if lv.kind == "EQH" and highs[i] > lv.price:
                    lv.swept = True
                    lv.swept_index = i
                elif lv.kind == "EQL" and lows[i] < lv.price:
                    lv.swept = True
                    lv.swept_index = i

            # 控制未破列表长度，保留最近 40 个未破极值以兼顾外部大结构与性能
            unbroken_highs = [sp for sp in unbroken_highs if not sp.broken][-40:]
            unbroken_lows = [sp for sp in unbroken_lows if not sp.broken][-40:]

    def _detect_and_track_fvg_ifvg(self):
        """识别 3 K 线公允价值缺口 (FVG)，追踪分级回补、iFVG 反转/失效，以及位移与成交量验证"""
        n = len(self.df)
        opens = self.df["open"].values
        highs = self.df["high"].values
        lows = self.df["low"].values
        closes = self.df["close"].values
        volumes = self.df["volume"].values if self.has_volume else None
        vol_ma = (
            pd.Series(volumes).rolling(20, min_periods=1).mean().to_numpy(dtype=float)
            if volumes is not None
            else None
        )
        fvg_counter = 1

        for i in range(2, n):
            # 1. 更新已有 FVG 与 iFVG 的分级回补/反转/失效状态
            for fvg in self.fvgs:
                width = max(fvg.top - fvg.bottom, 1e-9)
                if not fvg.is_inverted:
                    if fvg.direction == "BULLISH":
                        # 实体收盘价跌破看涨 FVG 下沿 -> 转化为看跌 iFVG
                        if closes[i] < fvg.bottom:
                            fvg.is_inverted = True
                            fvg.inverted_index = i
                            fvg.inverted_timestamp = self.timestamps[i]
                            fvg.ifvg_direction = "BEARISH"
                            fvg.mitigation_status = "FILLED"
                            fvg.fill_ratio = 1.0
                        else:
                            fill = max(0.0, min(1.0, (fvg.top - lows[i]) / width))
                            if fill > fvg.fill_ratio:
                                fvg.fill_ratio = fill
                            if fill >= 0.5 and not fvg.ce_filled:
                                fvg.ce_filled = True
                                fvg.ce_filled_index = i
                            if fill >= 0.99 and not fvg.mitigated:
                                fvg.mitigated = True
                                fvg.mitigated_index = i
                                fvg.mitigation_status = "FILLED"
                            elif fvg.ce_filled and not fvg.mitigated:
                                fvg.mitigation_status = "CE_FILLED"
                            elif fvg.fill_ratio > 0.01 and not fvg.mitigated:
                                fvg.mitigation_status = "PARTIAL"

                    elif fvg.direction == "BEARISH":
                        # 实体收盘价突破看跌 FVG 上沿 -> 转化为看涨 iFVG
                        if closes[i] > fvg.top:
                            fvg.is_inverted = True
                            fvg.inverted_index = i
                            fvg.inverted_timestamp = self.timestamps[i]
                            fvg.ifvg_direction = "BULLISH"
                            fvg.mitigation_status = "FILLED"
                            fvg.fill_ratio = 1.0
                        else:
                            fill = max(0.0, min(1.0, (highs[i] - fvg.bottom) / width))
                            if fill > fvg.fill_ratio:
                                fvg.fill_ratio = fill
                            if fill >= 0.5 and not fvg.ce_filled:
                                fvg.ce_filled = True
                                fvg.ce_filled_index = i
                            if fill >= 0.99 and not fvg.mitigated:
                                fvg.mitigated = True
                                fvg.mitigated_index = i
                                fvg.mitigation_status = "FILLED"
                            elif fvg.ce_filled and not fvg.mitigated:
                                fvg.mitigation_status = "CE_FILLED"
                            elif fvg.fill_ratio > 0.01 and not fvg.mitigated:
                                fvg.mitigation_status = "PARTIAL"
                else:
                    # 追踪 iFVG 的失效（实体反穿回去）与分级回补状态
                    if fvg.inverted_index is not None and i > fvg.inverted_index and not fvg.ifvg_invalidated:
                        if fvg.ifvg_direction == "BEARISH":
                            if closes[i] > fvg.top:
                                fvg.ifvg_invalidated = True
                                fvg.ifvg_invalidated_index = i
                                fvg.ifvg_mitigated = True
                                fvg.ifvg_mitigated_index = i
                                fvg.ifvg_mitigation_status = "INVALIDATED"
                                fvg.ifvg_fill_ratio = 1.0
                            else:
                                fill = max(0.0, min(1.0, (highs[i] - fvg.bottom) / width))
                                if fill > fvg.ifvg_fill_ratio:
                                    fvg.ifvg_fill_ratio = fill
                                if fill >= 0.99 and not fvg.ifvg_mitigated:
                                    fvg.ifvg_mitigated = True
                                    fvg.ifvg_mitigated_index = i
                                    fvg.ifvg_mitigation_status = "FILLED"
                                elif fvg.ifvg_fill_ratio >= 0.5 and not fvg.ifvg_mitigated:
                                    fvg.ifvg_mitigation_status = "CE_FILLED"
                                elif fvg.ifvg_fill_ratio > 0.01 and not fvg.ifvg_mitigated:
                                    fvg.ifvg_mitigation_status = "PARTIAL"
                        elif fvg.ifvg_direction == "BULLISH":
                            if closes[i] < fvg.bottom:
                                fvg.ifvg_invalidated = True
                                fvg.ifvg_invalidated_index = i
                                fvg.ifvg_mitigated = True
                                fvg.ifvg_mitigated_index = i
                                fvg.ifvg_mitigation_status = "INVALIDATED"
                                fvg.ifvg_fill_ratio = 1.0
                            else:
                                fill = max(0.0, min(1.0, (fvg.top - lows[i]) / width))
                                if fill > fvg.ifvg_fill_ratio:
                                    fvg.ifvg_fill_ratio = fill
                                if fill >= 0.99 and not fvg.ifvg_mitigated:
                                    fvg.ifvg_mitigated = True
                                    fvg.ifvg_mitigated_index = i
                                    fvg.ifvg_mitigation_status = "FILLED"
                                elif fvg.ifvg_fill_ratio >= 0.5 and not fvg.ifvg_mitigated:
                                    fvg.ifvg_mitigation_status = "CE_FILLED"
                                elif fvg.ifvg_fill_ratio > 0.01 and not fvg.ifvg_mitigated:
                                    fvg.ifvg_mitigation_status = "PARTIAL"

            # 2. 检测新形成的 FVG (第 i-2 根, 第 i-1 根, 第 i 根 K 线)
            mid_price = closes[i - 1] if closes[i - 1] > 0 else 1.0
            local_atr = float(self.atr_series[i - 1]) if (i - 1) < len(self.atr_series) else max(mid_price * 0.015, 0.5)
            body_size = abs(float(closes[i - 1] - opens[i - 1]))
            disp_score = round(body_size / max(local_atr, 1e-6), 2)
            vol_ratio: Optional[float] = None
            if volumes is not None and vol_ma is not None and vol_ma[i - 1] > 0:
                vol_ratio = round(float(volumes[i - 1] / vol_ma[i - 1]), 2)
            is_strong = bool(disp_score >= 1.05 and (vol_ratio is None or vol_ratio >= 1.05))

            # 看涨 FVG: 第 3 根低点 > 第 1 根高点
            if lows[i] > highs[i - 2]:
                gap_size = float(lows[i] - highs[i - 2])
                if (gap_size / mid_price) >= self.fvg_min_size_pct:
                    self.fvgs.append(
                        FVGZone(
                            id=fvg_counter,
                            created_index=i,
                            timestamp=self.timestamps[i],
                            direction="BULLISH",
                            top=float(lows[i]),
                            bottom=float(highs[i - 2]),
                            displacement_score=disp_score,
                            gap_atr_ratio=round(gap_size / max(local_atr, 1e-6), 2),
                            volume_ratio=vol_ratio,
                            is_strong=is_strong,
                        )
                    )
                    fvg_counter += 1

            # 看跌 FVG: 第 3 根高点 < 第 1 根低点
            elif highs[i] < lows[i - 2]:
                gap_size = float(lows[i - 2] - highs[i])
                if (gap_size / mid_price) >= self.fvg_min_size_pct:
                    self.fvgs.append(
                        FVGZone(
                            id=fvg_counter,
                            created_index=i,
                            timestamp=self.timestamps[i],
                            direction="BEARISH",
                            top=float(lows[i - 2]),
                            bottom=float(highs[i]),
                            displacement_score=disp_score,
                            gap_atr_ratio=round(gap_size / max(local_atr, 1e-6), 2),
                            volume_ratio=vol_ratio,
                            is_strong=is_strong,
                        )
                    )
                    fvg_counter += 1

    def _compute_dealing_range(self):
        """基于近期确认波段高低点计算真正的 Premium / Discount / OTE (0.618-0.786) 区间"""
        n = len(self.df)
        if n < 5:
            self.dealing_range = {}
            return

        latest_close = float(self.df["close"].iloc[-1])
        lookback_start = max(0, n - 80)
        recent_highs = [s for s in self.swings if s.type == "HIGH" and s.index >= lookback_start]
        recent_lows = [s for s in self.swings if s.type == "LOW" and s.index >= lookback_start]

        if recent_highs and recent_lows:
            r_high_sp = max(recent_highs, key=lambda s: s.price)
            r_low_sp = min(recent_lows, key=lambda s: s.price)
            r_high = float(r_high_sp.price)
            r_low = float(r_low_sp.price)
            source = "SWING"
        else:
            tail = self.df.iloc[max(0, n - 60) :]
            r_high = float(tail["high"].max())
            r_low = float(tail["low"].min())
            source = "ROLLING"

        if r_high <= r_low:
            self.dealing_range = {}
            return

        span = r_high - r_low
        eq = r_low + span * 0.50
        price_pct = (latest_close - r_low) / span * 100.0
        if price_pct < 45.0:
            zone = "DISCOUNT"
        elif price_pct > 55.0:
            zone = "PREMIUM"
        else:
            zone = "EQUILIBRIUM"

        self.dealing_range = {
            "source": source,
            "high": round(r_high, 4),
            "low": round(r_low, 4),
            "equilibrium": round(eq, 4),
            "bull_ote_low": round(r_high - span * 0.786, 4),
            "bull_ote_high": round(r_high - span * 0.618, 4),
            "bear_ote_low": round(r_low + span * 0.618, 4),
            "bear_ote_high": round(r_low + span * 0.786, 4),
            "price_pct": round(price_pct, 1),
            "zone": zone,
        }

    def print_summary(self, symbol: str = "ASSET"):
        """打印结构与缺口分析摘要报告"""
        print("=" * 68)
        print(f"📊 SMC / FVG / iFVG 结构分析报告 | 标的: {symbol}")
        print("=" * 68)
        print(f"当前市场结构趋势 (Trend) : {self.current_trend}")
        print(f"识别波段高低点总数       : {len(self.swings)}")
        print(f"结构突破总数 (BOS/CHoCH) : {len(self.structures)}")
        print(f"流动性池 (EQH/EQL)       : {len(self.liquidity_levels)} (未扫荡 {sum(1 for l in self.liquidity_levels if not l.swept)})")
        print(f"假突破扫荡 (Sweep)       : {len(self.sweeps)}")
        print(f"活跃订单块 (OB)          : {sum(1 for ob in self.order_blocks if not ob.invalidated)}")
        if self.dealing_range:
            dr = self.dealing_range
            print(f"当前交易区间 (Range)     : [{dr['low']:.2f} - {dr['high']:.2f}] | 0.5中轴: {dr['equilibrium']:.2f} | 位置: {dr['price_pct']}% ({dr['zone']})")

        if self.structures:
            print("\n--- 最近 5 次市场结构信号 (BOS / CHoCH) ---")
            for s in self.structures[-5:]:
                print(f"  [{s.timestamp}] {s.direction:7s} {s.type:5s} @ {s.broken_price:.2f}")

        active_fvgs = [f for f in self.fvgs if not f.is_inverted and not f.mitigated]
        print(f"\n--- 当前未完全回补的有效 FVG ({len(active_fvgs)} 个) ---")
        if not active_fvgs:
            print("  暂无未回补的常规 FVG")
        for f in active_fvgs[-6:]:
            fill_pct = int(round(f.fill_ratio * 100))
            strong_tag = " [强位移]" if f.is_strong else ""
            print(
                f"  FVG #{f.id:<2d} | {f.direction:7s} | 区间: [{f.bottom:.2f} - {f.top:.2f}] | "
                f"状态: {f.mitigation_status} ({fill_pct}%){strong_tag} | 形成时间: {f.timestamp}"
            )

        active_ifvgs = [f for f in self.fvgs if f.is_inverted and not f.ifvg_mitigated and not f.ifvg_invalidated]
        print(f"\n--- 当前未失效的有效反转 iFVG ({len(active_ifvgs)} 个) ---")
        if not active_ifvgs:
            print("  暂无未失效的 iFVG")
        for f in active_ifvgs[-6:]:
            print(
                f"  iFVG #{f.id:<2d} | 反转方向: {f.ifvg_direction:7s} | "
                f"区间: [{f.bottom:.2f} - {f.top:.2f}] | 状态: {f.ifvg_mitigation_status} | 反转时间: {f.inverted_timestamp}"
            )
        print("=" * 68)

    def plot_chart(
        self,
        title: str = "SMC, FVG & iFVG Analysis",
        max_bars: int = 120,
        save_path: Optional[str] = None,
        show_chart: bool = True,
    ):
        """绘制 K 线、BOS/CHoCH、OB、EQH/EQL、Sweep、FVG 与 iFVG 可视化图表"""
        total_bars = len(self.df)
        start_idx = max(0, total_bars - max_bars)
        sub_df = self.df.iloc[start_idx:].copy()

        fig, ax = plt.subplots(figsize=(15, 8), dpi=110)
        ax.set_facecolor("#0f172a")
        fig.patch.set_facecolor("#0f172a")

        # 1. 绘制 K 线蜡烛图
        for idx, row in sub_df.iterrows():
            color = "#10b981" if row["close"] >= row["open"] else "#ef4444"
            ax.plot([idx, idx], [row["low"], row["high"]], color=color, linewidth=1.0, zorder=2)
            body_bottom = min(row["open"], row["close"])
            body_height = max(abs(row["close"] - row["open"]), 1e-6)
            rect = patches.Rectangle(
                (idx - 0.32, body_bottom), 0.64, body_height,
                facecolor=color, edgecolor=color, zorder=3,
            )
            ax.add_patch(rect)

        # 2. 绘制活跃 Order Block
        for ob in self.order_blocks:
            if ob.invalidated:
                continue
            ob_end = total_bars - 1
            if ob_end >= start_idx and ob.created_index <= total_bars - 1:
                draw_start = max(start_idx, ob.created_index)
                width = max(1, ob_end - draw_start)
                ob_color = "#14b8a6" if ob.direction == "BULLISH" else "#f97316"
                rect = patches.Rectangle(
                    (draw_start, ob.bottom), width, ob.top - ob.bottom,
                    facecolor=ob_color, edgecolor=ob_color, alpha=0.10, linewidth=0.8, linestyle="-.", zorder=1,
                )
                ax.add_patch(rect)

        # 3. 绘制 BOS / CHoCH 结构突破线
        for s in self.structures:
            if s.index >= start_idx:
                line_start = max(start_idx, s.swing_index)
                line_color = "#38bdf8" if s.direction == "BULLISH" else "#fb7185"
                line_style = "-" if s.type == "CHoCH" else "--"
                ax.plot(
                    [line_start, s.index], [s.broken_price, s.broken_price],
                    color=line_color, linestyle=line_style, linewidth=1.3, zorder=4,
                )
                mid_x = (line_start + s.index) / 2
                ax.text(
                    mid_x, s.broken_price, f"{s.type}",
                    color=line_color, fontsize=8, fontweight="bold",
                    ha="center", va="bottom" if s.direction == "BULLISH" else "top", zorder=5,
                )

        # 4. 绘制未扫荡 EQH / EQL 流动性线
        for lv in self.liquidity_levels:
            if lv.swept:
                continue
            if lv.second_index >= start_idx or total_bars - 1 >= start_idx:
                x1 = max(start_idx, lv.first_index)
                c = "#f59e0b" if lv.kind == "EQH" else "#38bdf8"
                ax.plot([x1, total_bars - 1], [lv.price, lv.price], color=c, linestyle=":", linewidth=1.0, zorder=2)
                ax.text(total_bars - 1, lv.price, f" {lv.kind}", color=c, fontsize=7, va="center")

        # 5. 绘制 FVG 与 iFVG 矩形区域
        for f in self.fvgs:
            fvg_end = f.inverted_index if f.is_inverted else (f.mitigated_index if f.mitigated else total_bars - 1)
            if fvg_end is not None and fvg_end >= start_idx:
                draw_start = max(start_idx, f.created_index)
                width = max(1, fvg_end - draw_start)
                fvg_color = "#22c55e" if f.direction == "BULLISH" else "#f43f5e"
                alpha_val = 0.25 if (not f.mitigated and not f.is_inverted) else 0.08
                rect = patches.Rectangle(
                    (draw_start, f.bottom), width, f.top - f.bottom,
                    facecolor=fvg_color, edgecolor=fvg_color, alpha=alpha_val, linewidth=0.8, zorder=1,
                )
                ax.add_patch(rect)
                if not f.mitigated and not f.is_inverted:
                    status_suffix = " (CE)" if f.ce_filled else ""
                    ax.text(
                        draw_start + 0.3, (f.top + f.bottom) / 2, f"FVG #{f.id}{status_suffix}",
                        color=fvg_color, fontsize=7.5, va="center", alpha=0.9,
                    )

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
                        alpha=alpha_val, linewidth=1.1, zorder=1,
                    )
                    ax.add_patch(rect)
                    if not f.ifvg_mitigated and not f.ifvg_invalidated:
                        ax.text(
                            draw_start + 0.3, (f.top + f.bottom) / 2, f"iFVG #{f.id}",
                            color=ifvg_color, fontsize=7.5, fontweight="bold", va="center",
                        )

        # 6. 绘制 Liquidity Sweep 标记
        for sw in self.sweeps:
            if sw.index >= start_idx:
                row = self.df.iloc[sw.index]
                y = row["low"] - self.atr_series[sw.index] * 0.25 if sw.direction == "BULLISH" else row["high"] + self.atr_series[sw.index] * 0.25
                marker = "^" if sw.direction == "BULLISH" else "v"
                color = "#22d3ee" if sw.direction == "BULLISH" else "#facc15"
                ax.scatter([sw.index], [y], color=color, marker=marker, s=36, zorder=6)

        # 坐标轴与样式美化
        tick_step = max(1, len(sub_df) // 10)
        tick_indices = list(range(start_idx, total_bars, tick_step))
        is_daily_or_above = all(
            getattr(ts, "hour", 0) == 0 and getattr(ts, "minute", 0) == 0
            for ts in self.timestamps[: min(10, len(self.timestamps))]
        )
        fmt_len = 10 if is_daily_or_above else 16
        tick_labels = [str(self.timestamps[i])[:fmt_len] for i in tick_indices]
        ax.set_xticks(tick_indices)
        ax.set_xticklabels(tick_labels, rotation=25, ha="right", color="#94a3b8", fontsize=8)
        ax.tick_params(axis="y", colors="#94a3b8")
        ax.grid(True, color="#1e293b", linestyle="--", linewidth=0.6)
        ax.set_title(title, color="#f8fafc", fontsize=13, fontweight="bold", pad=12)
        ax.set_ylabel("Price", color="#94a3b8")

        for spine in ax.spines.values():
            spine.set_color("#334155")

        plt.tight_layout()

        if save_path:
            save_dir = os.path.dirname(save_path)
            if save_dir:
                os.makedirs(save_dir, exist_ok=True)
            plt.savefig(
                save_path,
                dpi=200,
                bbox_inches="tight",
                facecolor=fig.get_facecolor(),
            )
            print(f"✅ 分析图表已自动保存至: {os.path.abspath(save_path)}")

        if show_chart:
            plt.show()
        else:
            plt.close(fig)


def generate_mock_ohlc(periods: int = 120, seed: int = 42) -> pd.DataFrame:
    """生成带趋势波段、价格缺口与成交量特征的模拟 K 线数据 (网络异常时的备用数据源)"""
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
        body = abs(close - open_p)
        vol = int(max(100_000, np.random.normal(1_000_000, 250_000) * (1.0 + body * 0.25)))
        data.append({"open": open_p, "high": high_p, "low": low_p, "close": close, "volume": vol})

    return pd.DataFrame(data, index=dates)


def fetch_us_stock_data(ticker: str = "NVDA", period: str = "3mo", interval: str = "4h") -> pd.DataFrame:
    """
    通过 yfinance 获取美股真实 OHLCV 数据 (支持自动合成 4h 周期)
    :param ticker: 美股代码，例如 'NVDA' (英伟达), 'AAPL' (苹果), 'TSLA' (特斯拉), 'SPY' (标普500 ETF)
    :param period: 数据周期，如 '1mo', '3mo', '6mo', '1y'
    :param interval: K线级别，如 '15m', '1h', '4h', '1d'
    """
    if not HAS_YF:
        raise ImportError("未安装 yfinance，请先在终端运行: pip install yfinance")

    fetch_interval = "1h" if interval.lower() == "4h" else interval

    print(f"正在拉取美股 [{ticker}] 的 {interval} 级别行情数据 (周期: {period})...")
    df = yf.download(ticker, period=period, interval=fetch_interval, progress=False, auto_adjust=True)

    if df.empty:
        raise ValueError(f"未能获取到 [{ticker}] 的数据，请检查代码是否正确或网络连接。")

    if isinstance(df.columns, pd.MultiIndex):
        df.columns = df.columns.get_level_values(0)

    df.columns = [str(c).lower() for c in df.columns]
    keep = ["open", "high", "low", "close"] + (["volume"] if "volume" in df.columns else [])
    df = df[keep].dropna(subset=["open", "high", "low", "close"])

    if interval.lower() == "4h":
        df = aggregate_4h_ohlc(df)

    return df


if __name__ == "__main__":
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
        df_ohlc = fetch_us_stock_data(ticker=SYMBOL, period=PERIOD, interval=INTERVAL)
        data_label = f"{SYMBOL} ({INTERVAL})"
    except Exception as e:
        print(f"⚠️ 获取美股数据失败 ({e})，自动切换为模拟数据进行演示...\n")
        df_ohlc = generate_mock_ohlc(periods=120, seed=108)
        data_label = "MOCK_DATA"

    analyzer = SMCAnalyzer(df=df_ohlc, swing_length=4, fvg_min_size_pct=MIN_FVG_PCT)
    analyzer.run_analysis()
    analyzer.print_summary(symbol=data_label)

    timestamp_str = pd.Timestamp.now().strftime("%Y%m%d_%H%M%S")
    chart_file = os.path.join("smc_charts", f"SMC_{SYMBOL}_{INTERVAL}_{timestamp_str}.png")
    analyzer.plot_chart(
        title=f"{data_label} - SMC (BOS/CHoCH), OB, FVG & iFVG Analysis",
        max_bars=120,
        save_path=chart_file,
    )
