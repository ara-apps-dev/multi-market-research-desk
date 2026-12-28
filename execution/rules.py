"""Aturan exit posisi yang dipakai bersama oleh backtest dan paper trading.

Urutan evaluasi per bar (konservatif):
1. Sinyal exit dari close bar sebelumnya -> keluar di open bar ini.
2. Stop loss intrabar (dicek lebih dulu daripada take profit).
3. Take profit intrabar.
4. Batas maksimum bar holding -> keluar di close.
"""

from __future__ import annotations

from dataclasses import dataclass

from core.config import BacktestConfig
from execution.broker import SimulatedPosition


@dataclass(frozen=True)
class ExitDecision:
    reason: str
    price: float


def evaluate_exit(
    bar_open: float,
    bar_high: float,
    bar_low: float,
    bar_close: float,
    position: SimulatedPosition,
    bars_held: int,
    exit_signal: bool,
    config: BacktestConfig,
) -> ExitDecision | None:
    if exit_signal:
        return ExitDecision("signal", float(bar_open))

    atr = position.entry_atr
    if atr <= 0:
        return None

    stop_price = position.entry_price - config.stop_loss_atr * atr
    if bar_low <= stop_price:
        fill = min(float(bar_open), stop_price)
        return ExitDecision("stop_loss", fill)

    take_profit_price = position.entry_price + config.take_profit_atr * atr
    if bar_high >= take_profit_price:
        fill = max(float(bar_open), take_profit_price)
        return ExitDecision("take_profit", fill)

    if config.max_holding_bars > 0 and bars_held >= config.max_holding_bars:
        return ExitDecision("max_holding", float(bar_close))

    return None
