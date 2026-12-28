"""Backtester event-driven sederhana untuk BTC Spot long-only.

Prinsip anti-lookahead:
- Sinyal dihitung dari close bar t.
- Eksekusi dilakukan pada open bar t+1.
- Stop loss / take profit dievaluasi memakai high/low bar berjalan, dengan
  asumsi konservatif: stop loss dicek lebih dulu daripada take profit.

Fee dan slippage diterapkan pada harga fill entry maupun exit.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any

import numpy as np
import pandas as pd

from backtest.metrics import compute_metrics
from core.config import Settings
from execution.broker import SimulatedBroker
from execution.rules import ExitDecision, evaluate_exit
from market_data.collector import timeframe_to_ms
from risk.manager import RiskManager
from strategies.base import BaseStrategy
from strategies.trend_breakout import TrendBreakoutStrategy
from strategies.indicators import finite, validate_ohlcv, warmup_bars

logger = logging.getLogger(__name__)

TRADE_COLUMNS = [
    "entry_ts",
    "exit_ts",
    "entry_price",
    "exit_price",
    "qty",
    "notional",
    "entry_fee",
    "exit_fee",
    "fees_total",
    "gross_pnl",
    "net_pnl",
    "return_pct",
    "exit_reason",
    "bars_held",
]


def _count_true(signals: pd.DataFrame, column: str) -> int | None:
    """Hitung jumlah True pada kolom boolean opsional; None bila tidak ada."""
    if column not in signals.columns:
        return None
    return int(signals[column].fillna(False).astype(bool).sum())


def _signal_diagnostics(
    signals: pd.DataFrame,
    cfg,
    n_bars: int,
) -> dict[str, Any]:
    """Funnel sinyal entry untuk audit (tidak memengaruhi hasil backtest).

    Strategi boleh menyediakan kolom ``diag_*``; bila tidak tersedia,
    hanya jumlah sinyal akhir yang dilaporkan agar tetap generik.
    """
    base = _count_true(signals, "diag_breakout")
    after_ema = _count_true(signals, "diag_ema")
    after_adx = _count_true(signals, "diag_adx")
    after_volume = _count_true(signals, "diag_volume")
    entry = _count_true(signals, "diag_entry")
    if entry is None:
        entry = _count_true(signals, "entry_signal")

    atr = signals["atr"].to_numpy(dtype="float64") if "atr" in signals else np.array([])
    valid = signals["diag_valid"].fillna(False).astype(bool) if "diag_valid" in signals else None
    if valid is not None and len(atr) == len(valid):
        tradeable = int((valid.to_numpy() & np.isfinite(atr) & (atr > 0)).sum())
        bars_valid = int(valid.sum())
    else:
        tradeable = int((np.isfinite(atr) & (atr > 0)).sum()) if len(atr) else 0
        bars_valid = n_bars

    def _delta(later: int | None, earlier: int | None) -> int | None:
        if later is None or earlier is None:
            return None
        return max(earlier - later, 0)

    return {
        "bars": int(n_bars),
        "warmup_bars": int(warmup_bars(cfg.strategy)),
        "bars_valid": bars_valid,
        "bars_tradeable": tradeable,
        "entry_before_filter": base,
        "after_ema": after_ema,
        "after_adx": after_adx,
        "after_volume": after_volume,
        "entry_after_filter": entry,
        "rejected_ema": _delta(after_ema, base),
        "rejected_adx": _delta(after_adx, after_ema),
        "rejected_volume": _delta(after_volume, after_adx),
        "rejected_rsi": _delta(entry, after_volume),
    }


@dataclass
class BacktestResult:
    equity_curve: pd.DataFrame
    trades: pd.DataFrame
    metrics: dict[str, Any]
    strategy_name: str = "trend_breakout"
    metadata: dict[str, Any] = field(default_factory=dict)

    def summary(self) -> str:
        m = self.metrics
        lines = [
            f"Strategi          : {self.strategy_name}",
            f"Modal awal        : {m['initial_cash']:.2f} USDT",
            f"Equity akhir      : {m['final_equity']:.2f} USDT",
            f"Total return      : {m['total_return_pct']:.2f}%",
            f"CAGR              : {m['cagr_pct']:.2f}%",
            f"Max drawdown      : {m['max_drawdown_pct']:.2f}%",
            f"Sharpe (annual.)  : {m['sharpe']:.2f}",
            f"Sortino (annual.) : {m['sortino']:.2f}",
            f"Jumlah trade      : {m['num_trades']}",
            f"Win rate          : {m['win_rate_pct']:.1f}%",
            f"Profit factor     : {m['profit_factor']:.2f}",
            f"Expectancy/trade  : {m['expectancy_usdt']:.4f} USDT",
            f"Fee dibayar       : {m['fees_paid_usdt']:.4f} USDT",
            f"Turnover          : {m['turnover']:.2f}x",
            f"Exposure          : {m['exposure_pct']:.1f}% bar",
            f"Entry diblokir    : {m.get('blocked_entries', 0)}",
        ]
        return "\n".join(lines)


class BacktestEngine:
    def __init__(
        self,
        settings: Settings,
        strategy: BaseStrategy | None = None,
        risk_manager: RiskManager | None = None,
    ) -> None:
        self.settings = settings
        self.strategy = strategy or TrendBreakoutStrategy(settings.strategy)
        # check_emergency=False: hasil backtest harus deterministik dan tidak
        # terpengaruh file emergency stop nyata di disk.
        self.risk = risk_manager or RiskManager(
            settings.risk, persist=False, check_emergency=False
        )

    def run(
        self,
        df: pd.DataFrame,
        signal_filter: pd.Series | None = None,
    ) -> BacktestResult:
        validate_ohlcv(df)
        signals = self.strategy.generate_signals(df)
        if signal_filter is not None:
            if len(signal_filter) != len(signals):
                raise ValueError("signal_filter harus sejajar dengan data")
            signals["entry_signal"] = signals["entry_signal"] & signal_filter.fillna(False).astype(bool)

        ts = signals["timestamp"].to_numpy(dtype="int64")
        opens = signals["open"].to_numpy(dtype="float64")
        highs = signals["high"].to_numpy(dtype="float64")
        lows = signals["low"].to_numpy(dtype="float64")
        closes = signals["close"].to_numpy(dtype="float64")
        atr = signals["atr"].to_numpy(dtype="float64")
        entry_sig = signals["entry_signal"].to_numpy(dtype=bool)
        exit_sig = signals["exit_signal"].to_numpy(dtype=bool)

        n = len(signals)
        if n < 2:
            raise ValueError("Data terlalu pendek untuk backtest")

        cfg = self.settings.backtest
        broker = SimulatedBroker(cfg.initial_cash, cfg.fee_pct, cfg.slippage_pct)
        # State risk selalu baru per run agar hasil deterministik, tetapi
        # hormati pengaturan emergency dari instance yang diberikan.
        self.risk = RiskManager(
            self.settings.risk,
            emergency_file=self.risk.emergency_file,
            persist=False,
            check_emergency=self.risk.check_emergency,
        )

        equity_values = np.zeros(n, dtype="float64")
        equity_values[0] = broker.cash
        in_position = np.zeros(n, dtype=bool)
        trades: list[dict[str, Any]] = []
        blocked_entries = 0

        for i in range(1, n):
            prev = i - 1
            if broker.in_position:
                position = broker.position
                assert position is not None
                decision: ExitDecision | None = None
                if self.risk.halted:
                    decision = ExitDecision("risk_halt", float(opens[i]))
                else:
                    decision = evaluate_exit(
                        opens[i],
                        highs[i],
                        lows[i],
                        closes[i],
                        position,
                        bars_held=i - position.entry_index,
                        exit_signal=bool(exit_sig[prev]),
                        config=cfg,
                    )
                if decision is not None:
                    trade = broker.sell(decision.price, int(ts[i]), decision.reason)
                    trade["bars_held"] = i - position.entry_index
                    trades.append(trade)
                    self.risk.on_trade_closed(
                        trade["net_pnl"], broker.equity(float(closes[i])), int(ts[i])
                    )
            elif entry_sig[prev] and finite(atr[prev]) and atr[prev] > 0:
                equity = broker.equity(float(opens[i]))
                allowed, reason = self.risk.can_trade(equity, int(ts[i]))
                if allowed:
                    # Stop dihitung dari harga fill entry (setelah slippage)
                    # agar konsisten dengan evaluate_exit yang memakai
                    # position.entry_price (harga fill broker).
                    entry_fill = float(opens[i]) * (1.0 + cfg.slippage_pct)
                    stop_price = entry_fill - cfg.stop_loss_atr * float(atr[prev])
                    notional = self.risk.position_size(
                        equity,
                        broker.cash,
                        float(opens[i]),
                        stop_price,
                        cfg.fee_pct,
                        cfg.slippage_pct,
                    )
                    if notional > 0:
                        broker.buy(float(opens[i]), notional, int(ts[i]), float(atr[prev]), i)
                    else:
                        blocked_entries += 1
                else:
                    blocked_entries += 1

            equity_values[i] = broker.equity(float(closes[i]))
            in_position[i] = broker.in_position
            self.risk.update_equity(equity_values[i], int(ts[i]))

        # Tutup paksa posisi tersisa di akhir data.
        if broker.in_position:
            position = broker.position
            assert position is not None
            trade = broker.sell(float(closes[-1]), int(ts[-1]), "end_of_data")
            trade["bars_held"] = (n - 1) - position.entry_index
            trades.append(trade)
            equity_values[-1] = broker.cash

        trades_df = pd.DataFrame(trades, columns=TRADE_COLUMNS) if trades else pd.DataFrame(columns=TRADE_COLUMNS)
        equity_df = pd.DataFrame(
            {"timestamp": ts, "equity": equity_values, "in_position": in_position}
        )

        bars_per_year = 365 * 24 * 3600 * 1000 / timeframe_to_ms(self.settings.market.timeframe)
        metrics = compute_metrics(
            equity_df["equity"],
            trades_df,
            cfg.initial_cash,
            bars_per_year=bars_per_year,
            in_position=equity_df["in_position"],
        )
        metrics["blocked_entries"] = blocked_entries
        diag = _signal_diagnostics(signals, self.settings, n)
        diag["positions_opened"] = len(trades)
        diag["blocked_entries"] = blocked_entries
        metrics["signal_diagnostics"] = diag
        metrics["risk_halted"] = self.risk.halted
        metrics["risk_halt_reason"] = self.risk.state.halt_reason
        metrics["bars"] = n
        metrics["start_ts"] = int(ts[0])
        metrics["end_ts"] = int(ts[-1])
        metrics["fee_pct"] = cfg.fee_pct
        metrics["slippage_pct"] = cfg.slippage_pct

        logger.info(
            "Backtest selesai: %d bar, %d trade, return %.2f%%",
            n,
            len(trades),
            metrics["total_return_pct"],
        )
        return BacktestResult(
            equity_curve=equity_df,
            trades=trades_df,
            metrics=metrics,
            strategy_name=self.strategy.name,
            metadata={"signal_filter": signal_filter is not None},
        )
