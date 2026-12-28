"""Broker simulasi untuk backtest dan paper trading.

Mensimulasikan fill Spot long-only dengan fee dan slippage. Tidak pernah
mengirim order ke exchange.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass
class SimulatedPosition:
    entry_ts: int
    entry_price: float
    qty: float
    notional: float
    entry_fee: float
    entry_atr: float
    entry_index: int


class SimulatedBroker:
    def __init__(
        self,
        cash: float,
        fee_pct: float = 0.001,
        slippage_pct: float = 0.0005,
    ) -> None:
        if cash <= 0:
            raise ValueError("Modal awal harus > 0")
        self.cash = float(cash)
        self.initial_cash = float(cash)
        self.fee_pct = float(fee_pct)
        self.slippage_pct = float(slippage_pct)
        self.position: SimulatedPosition | None = None

    # ------------------------------------------------------------------ #
    # State
    # ------------------------------------------------------------------ #
    @property
    def in_position(self) -> bool:
        return self.position is not None

    def equity(self, mark_price: float) -> float:
        qty = self.position.qty if self.position else 0.0
        return self.cash + qty * float(mark_price)

    # ------------------------------------------------------------------ #
    # Orders (simulasi)
    # ------------------------------------------------------------------ #
    def buy(
        self,
        price: float,
        requested_notional: float,
        ts: int,
        atr: float,
        bar_index: int,
    ) -> SimulatedPosition | None:
        if self.in_position:
            raise RuntimeError("Sudah ada posisi terbuka")
        price = float(price)
        if price <= 0 or requested_notional <= 0:
            return None

        affordable = self.cash / (1.0 + self.fee_pct)
        notional = min(float(requested_notional), affordable)
        if notional <= 0:
            return None

        fill_price = price * (1.0 + self.slippage_pct)
        qty = notional / fill_price
        fee = notional * self.fee_pct
        self.cash = max(self.cash - notional - fee, 0.0)
        self.position = SimulatedPosition(
            entry_ts=int(ts),
            entry_price=fill_price,
            qty=qty,
            notional=notional,
            entry_fee=fee,
            entry_atr=float(atr),
            entry_index=int(bar_index),
        )
        return self.position

    def sell(self, price: float, ts: int, reason: str) -> dict[str, Any]:
        if self.position is None:
            raise RuntimeError("Tidak ada posisi untuk dijual")
        price = float(price)
        fill_price = price * (1.0 - self.slippage_pct)
        gross = self.position.qty * fill_price
        fee = gross * self.fee_pct
        self.cash += gross - fee
        net_pnl = gross - fee - self.position.notional - self.position.entry_fee
        trade = {
            "entry_ts": self.position.entry_ts,
            "exit_ts": int(ts),
            "entry_price": self.position.entry_price,
            "exit_price": fill_price,
            "qty": self.position.qty,
            "notional": self.position.notional,
            "entry_fee": self.position.entry_fee,
            "exit_fee": fee,
            "fees_total": self.position.entry_fee + fee,
            "gross_pnl": gross - self.position.notional,
            "net_pnl": net_pnl,
            "return_pct": net_pnl / self.position.notional if self.position.notional else 0.0,
            "exit_reason": reason,
            "bars_held": 0,
        }
        self.position = None
        return trade

    # ------------------------------------------------------------------ #
    # Serialization (paper trading)
    # ------------------------------------------------------------------ #
    def to_dict(self) -> dict[str, Any]:
        return {
            "cash": self.cash,
            "initial_cash": self.initial_cash,
            "fee_pct": self.fee_pct,
            "slippage_pct": self.slippage_pct,
            "position": None
            if self.position is None
            else {
                "entry_ts": self.position.entry_ts,
                "entry_price": self.position.entry_price,
                "qty": self.position.qty,
                "notional": self.position.notional,
                "entry_fee": self.position.entry_fee,
                "entry_atr": self.position.entry_atr,
                "entry_index": self.position.entry_index,
            },
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "SimulatedBroker":
        broker = cls(
            cash=float(data["cash"]),
            fee_pct=float(data.get("fee_pct", 0.001)),
            slippage_pct=float(data.get("slippage_pct", 0.0005)),
        )
        broker.initial_cash = float(data.get("initial_cash", broker.cash))
        pos = data.get("position")
        if pos:
            broker.position = SimulatedPosition(
                entry_ts=int(pos["entry_ts"]),
                entry_price=float(pos["entry_price"]),
                qty=float(pos["qty"]),
                notional=float(pos["notional"]),
                entry_fee=float(pos["entry_fee"]),
                entry_atr=float(pos["entry_atr"]),
                entry_index=int(pos.get("entry_index", 0)),
            )
        return broker
