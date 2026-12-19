import os
import json
import threading
from typing import Optional
import pandas as pd

from app.config import PAPER_DB_PATH
from app.quotes import HAS_FUTU, ft


class PaperTradingEngine:
    """内置美股模拟交易引擎 (支持限价挂单、市价成交、自动触发 SL/TP1/TP2 与本地账本持久化)"""

    def __init__(self, db_path: str):
        self.db_path = db_path
        self.lock = threading.Lock()
        self.state = self._load()

    def _default_state(self) -> dict:
        return {
            "initial_capital": 100000.0,
            "cash": 100000.0,
            "positions": [],
            "history": [],
        }

    def _load(self) -> dict:
        if os.path.exists(self.db_path):
            try:
                with open(self.db_path, "r", encoding="utf-8") as f:
                    data = json.load(f)
                    if "cash" in data and "positions" in data:
                        return data
            except Exception:
                pass
        return self._default_state()

    def _save(self):
        tmp_path = f"{self.db_path}.tmp"
        try:
            with open(tmp_path, "w", encoding="utf-8") as f:
                json.dump(self.state, f, ensure_ascii=False, indent=2)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp_path, self.db_path)
        except Exception as e:
            if os.path.exists(tmp_path):
                try:
                    os.remove(tmp_path)
                except OSError:
                    pass
            print(f"⚠️ 保存模拟账户账本失败: {e}")

    def reset_account(self, initial_capital: float = 100000.0) -> dict:
        with self.lock:
            cap = max(1000.0, float(initial_capital))
            self.state = {
                "initial_capital": cap,
                "cash": cap,
                "positions": [],
                "history": [],
            }
            self._save()
            return self.get_summary()

    def place_order(self, order: dict) -> dict:
        with self.lock:
            symbol = str(order.get("symbol", "NVDA")).strip().upper()
            side = str(order.get("side", "LONG")).strip().upper()
            order_type = str(order.get("order_type", "LIMIT")).strip().upper()
            qty = int(order.get("qty", 10))
            entry_price = round(float(order.get("entry_price", 0.0)), 2)
            stop_loss = round(float(order.get("stop_loss", 0.0)), 2)
            tp1 = round(float(order.get("tp1", 0.0)), 2)
            tp2 = round(float(order.get("tp2", 0.0)), 2)
            plan_tag = str(order.get("plan_tag", "手动下单"))
            current_price = float(order.get("current_price", entry_price))

            if qty <= 0 or entry_price <= 0:
                raise ValueError("委托数量和价格必须大于 0")

            status = "PENDING"
            fill_price = entry_price
            if order_type == "MARKET":
                status = "OPEN"
                fill_price = round(current_price if current_price > 0 else entry_price, 2)
            elif side == "LONG" and current_price > 0 and current_price <= entry_price:
                status = "OPEN"
                fill_price = round(current_price, 2)
            elif side == "SHORT" and current_price > 0 and current_price >= entry_price:
                status = "OPEN"
                fill_price = round(current_price, 2)

            if stop_loss > 0:
                if side == "LONG" and stop_loss >= fill_price:
                    raise ValueError(f"做多止损位 (${stop_loss:.2f}) 必须低于入场价 (${fill_price:.2f})")
                if side == "SHORT" and stop_loss <= fill_price:
                    raise ValueError(f"做空止损位 (${stop_loss:.2f}) 必须高于入场价 (${fill_price:.2f})")

            margin_required = round(fill_price * qty, 2)
            if margin_required > self.state["cash"]:
                raise ValueError(f"可用资金不足 (需要 ${margin_required:,.2f}，当前可用 ${self.state['cash']:,.2f})")

            self.state["cash"] = round(self.state["cash"] - margin_required, 2)
            now_str = pd.Timestamp.now().strftime("%Y-%m-%d %H:%M:%S")

            pos = {
                "id": f"ORD-{int(pd.Timestamp.now().timestamp() * 1000) % 10000000}",
                "symbol": symbol,
                "side": side,
                "order_type": order_type,
                "status": status,
                "qty": qty,
                "entry_price": fill_price,
                "current_price": round(current_price if current_price > 0 else fill_price, 2),
                "stop_loss": stop_loss,
                "tp1": tp1,
                "tp2": tp2,
                "tp1_hit": False,
                "margin": margin_required,
                "unrealized_pnl": 0.0,
                "unrealized_pct": 0.0,
                "plan_tag": plan_tag,
                "created_at": now_str,
            }
            self.state["positions"].insert(0, pos)
            self._save()
            return self.get_summary()

    def close_position(self, pos_id: str, exit_price: Optional[float] = None, reason: str = "手动平仓") -> dict:
        with self.lock:
            target = next((p for p in self.state["positions"] if p["id"] == pos_id), None)
            if not target:
                raise ValueError("未找到对应的持仓或挂单")

            self.state["positions"] = [p for p in self.state["positions"] if p["id"] != pos_id]

            if target["status"] == "PENDING":
                self.state["cash"] = round(self.state["cash"] + target["margin"], 2)
                self._save()
                return self.get_summary()

            close_p = round(float(exit_price if exit_price and exit_price > 0 else target["current_price"]), 2)
            qty = target["qty"]
            entry_p = target["entry_price"]
            pnl = (close_p - entry_p) * qty if target["side"] == "LONG" else (entry_p - close_p) * qty
            pnl = round(pnl, 2)
            pnl_pct = round(pnl / max(target["margin"], 1e-4) * 100.0, 2)

            self.state["cash"] = round(self.state["cash"] + target["margin"] + pnl, 2)
            self.state["history"].insert(0, {
                "id": target["id"],
                "symbol": target["symbol"],
                "side": target["side"],
                "qty": qty,
                "entry_price": entry_p,
                "exit_price": close_p,
                "pnl": pnl,
                "pnl_pct": pnl_pct,
                "reason": reason,
                "plan_tag": target["plan_tag"],
                "closed_at": pd.Timestamp.now().strftime("%Y-%m-%d %H:%M:%S"),
            })
            self._save()
            return self.get_summary()

    def update_market_tick(self, symbol: str, last_price: float, bar_high: float, bar_low: float):
        """当拉取最新行情时，自动撮合限价挂单并检测是否触发止损(SL)或止盈(TP1/TP2)"""
        if last_price <= 0:
            return
        with self.lock:
            changed = False
            remaining = []
            for p in self.state["positions"]:
                if p["symbol"] != symbol:
                    remaining.append(p)
                    continue

                changed = True
                p["current_price"] = round(last_price, 2)

                if p["status"] == "PENDING":
                    if p["side"] == "LONG" and bar_low <= p["entry_price"]:
                        p["status"] = "OPEN"
                    elif p["side"] == "SHORT" and bar_high >= p["entry_price"]:
                        p["status"] = "OPEN"

                if p["status"] == "OPEN":
                    is_long = p["side"] == "LONG"
                    hit_sl = (bar_low <= p["stop_loss"]) if (is_long and p["stop_loss"] > 0) else (
                        (bar_high >= p["stop_loss"]) if (not is_long and p["stop_loss"] > 0) else False
                    )
                    hit_tp2 = (bar_high >= p["tp2"]) if (is_long and p["tp2"] > 0) else (
                        (bar_low <= p["tp2"]) if (not is_long and p["tp2"] > 0) else False
                    )
                    hit_tp1 = (bar_high >= p["tp1"]) if (is_long and p["tp1"] > 0) else (
                        (bar_low <= p["tp1"]) if (not is_long and p["tp1"] > 0) else False
                    )

                    if hit_sl:
                        close_p = p["stop_loss"]
                        pnl = round(((close_p - p["entry_price"]) if is_long else (p["entry_price"] - close_p)) * p["qty"], 2)
                        self.state["cash"] = round(self.state["cash"] + p["margin"] + pnl, 2)
                        self.state["history"].insert(0, {
                            "id": p["id"], "symbol": p["symbol"], "side": p["side"], "qty": p["qty"],
                            "entry_price": p["entry_price"], "exit_price": close_p, "pnl": pnl,
                            "pnl_pct": round(pnl / max(p["margin"], 1e-4) * 100.0, 2),
                            "reason": "触发止损 (SL)", "plan_tag": p["plan_tag"],
                            "closed_at": pd.Timestamp.now().strftime("%Y-%m-%d %H:%M:%S"),
                        })
                        continue

                    if hit_tp2:
                        close_p = p["tp2"]
                        pnl = round(((close_p - p["entry_price"]) if is_long else (p["entry_price"] - close_p)) * p["qty"], 2)
                        self.state["cash"] = round(self.state["cash"] + p["margin"] + pnl, 2)
                        self.state["history"].insert(0, {
                            "id": p["id"], "symbol": p["symbol"], "side": p["side"], "qty": p["qty"],
                            "entry_price": p["entry_price"], "exit_price": close_p, "pnl": pnl,
                            "pnl_pct": round(pnl / max(p["margin"], 1e-4) * 100.0, 2),
                            "reason": "达成目标止盈 (TP2)", "plan_tag": p["plan_tag"],
                            "closed_at": pd.Timestamp.now().strftime("%Y-%m-%d %H:%M:%S"),
                        })
                        continue

                    if hit_tp1 and not p.get("tp1_hit"):
                        p["tp1_hit"] = True
                        close_qty = p["qty"] // 2
                        if close_qty > 0:
                            close_p = p["tp1"]
                            closed_margin = round(p["margin"] * (close_qty / p["qty"]), 2)
                            part_pnl = round(((close_p - p["entry_price"]) if is_long else (p["entry_price"] - close_p)) * close_qty, 2)
                            self.state["cash"] = round(self.state["cash"] + closed_margin + part_pnl, 2)
                            self.state["history"].insert(0, {
                                "id": f"{p['id']}-TP1", "symbol": p["symbol"], "side": p["side"], "qty": close_qty,
                                "entry_price": p["entry_price"], "exit_price": close_p, "pnl": part_pnl,
                                "pnl_pct": round(part_pnl / max(closed_margin, 1e-4) * 100.0, 2),
                                "reason": "TP1 减仓 50% 并推保本", "plan_tag": p["plan_tag"],
                                "closed_at": pd.Timestamp.now().strftime("%Y-%m-%d %H:%M:%S"),
                            })
                            p["qty"] = p["qty"] - close_qty
                            p["margin"] = round(p["margin"] - closed_margin, 2)
                        p["stop_loss"] = p["entry_price"]

                    unreal = ((last_price - p["entry_price"]) if is_long else (p["entry_price"] - last_price)) * p["qty"]
                    p["unrealized_pnl"] = round(unreal, 2)
                    p["unrealized_pct"] = round(unreal / max(p["margin"], 1e-4) * 100.0, 2)

                remaining.append(p)

            if changed:
                self.state["positions"] = remaining
                self._save()

    def get_summary(self) -> dict:
        frozen_margin = sum(p["margin"] for p in self.state["positions"])
        unrealized_total = sum(p.get("unrealized_pnl", 0.0) for p in self.state["positions"] if p["status"] == "OPEN")
        total_equity = round(self.state["cash"] + frozen_margin + unrealized_total, 2)
        total_pnl = round(total_equity - self.state["initial_capital"], 2)
        total_pnl_pct = round(total_pnl / max(self.state["initial_capital"], 1e-4) * 100.0, 2)

        closed_trades = self.state["history"]
        wins = sum(1 for t in closed_trades if t["pnl"] > 0)
        win_rate = round(wins / len(closed_trades) * 100.0, 1) if closed_trades else 0.0

        return {
            "initial_capital": self.state["initial_capital"],
            "cash": round(self.state["cash"], 2),
            "frozen_margin": round(frozen_margin, 2),
            "unrealized_pnl": round(unrealized_total, 2),
            "total_equity": total_equity,
            "total_pnl": total_pnl,
            "total_pnl_pct": total_pnl_pct,
            "win_rate": win_rate,
            "closed_count": len(closed_trades),
            "has_futu_sdk": HAS_FUTU,
            "positions": self.state["positions"],
            "history": self.state["history"][:30],
        }


PAPER_ENGINE = PaperTradingEngine(PAPER_DB_PATH)


def send_order_to_futu_simulate(order: dict) -> dict:
    """连接本地 FutuOpenD (127.0.0.1:11111) 将订单推送到富途牛牛美股模拟账户"""
    if not HAS_FUTU:
        raise RuntimeError(
            "未检测到 futu-api 库。请先在终端运行 `pip install futu-api` 并启动本地 FutuOpenD 客户端。"
        )
    symbol = str(order.get("symbol", "NVDA")).strip().upper()
    futu_code = symbol if "." in symbol else f"US.{symbol}"
    side = str(order.get("side", "LONG")).strip().upper()
    qty = int(order.get("qty", 10))
    price = round(float(order.get("entry_price", 0.0)), 2)
    trd_side = ft.TrdSide.BUY if side == "LONG" else ft.TrdSide.SELL

    trd_ctx = ft.OpenSecTradeContext(
        filter_trdmarket=ft.TrdMarket.US,
        host="127.0.0.1",
        port=11111,
        security_firm=ft.SecurityFirm.FUTUSECURITIES,
    )
    try:
        ret, data = trd_ctx.place_order(
            price=price,
            qty=qty,
            code=futu_code,
            trd_side=trd_side,
            order_type=ft.OrderType.NORMAL,
            trd_env=ft.TrdEnv.SIMULATE,
        )
        if ret != ft.RET_OK:
            raise RuntimeError(f"富途模拟盘拒单: {data}")
        order_id = str(data["order_id"].iloc[0]) if "order_id" in data.columns else "SUBMITTED"
        return {"futu_order_id": order_id, "futu_code": futu_code}
    finally:
        trd_ctx.close()
