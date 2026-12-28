"""Backtest RESEARCH ONLY — terpisah penuh dari paper dan live.

Mode ini dipakai untuk mengukur kualitas sinyal strategi secara independen
dari account-level circuit breaker dan minimum notional produksi.

Jaminan keamanan:
- Tidak pernah mengirim order nyata (hanya SimulatedBroker).
- Tidak memakai RiskManager produksi dan tidak mengubahnya.
- Tidak dapat dipakai runner paper/live (run_live/run_paper selalu raise).
- Menolak settings dengan live_trading_enabled=True.
- Semua hasil berlabel ``RESEARCH ONLY``.

Asumsi eksekusi tetap sama dengan backtest produksi:
- sinyal dihitung pada close bar t, eksekusi pada open bar t+1.
- fee dan slippage per sisi diterapkan pada fill.
- SL/TP berbasis ATR dengan gap handling (SL dicek sebelum TP).
- realized/unrealized PnL ditandai ke equity tiap bar.

Hasil mode ini TIDAK BOLEH dipakai untuk mengklaim strategi aman untuk live.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import numpy as np
import pandas as pd

from backtest.metrics import compute_metrics
from core.config import ResearchConfig, Settings
from core.timeframes import bars_per_year
from execution.broker import SimulatedBroker
from execution.rules import evaluate_exit
from strategies.indicators import finite, validate_ohlcv
from strategies.trend_breakout import TrendBreakoutStrategy

RESEARCH_LABEL = "RESEARCH ONLY"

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


class ResearchModeViolation(RuntimeError):
    """Dilempar bila mode riset dicoba dipakai untuk live/paper."""


# ---------------------------------------------------------------------- #
# Sizing (deterministik, terdokumentasi)
# ---------------------------------------------------------------------- #
def research_sizing_label(cfg: ResearchConfig) -> str:
    if cfg.sizing_mode == "fixed_fractional":
        return f"fixed_fractional {cfg.fixed_fraction_pct:.0%} of equity"
    if cfg.sizing_mode == "fixed_notional":
        return f"fixed_notional {cfg.fixed_notional_usdt:.2f} USDT"
    raise ValueError(f"sizing_mode tidak dikenal: {cfg.sizing_mode}")


def research_notional(
    cfg: ResearchConfig,
    equity: float,
    cash: float,
    fee_pct: float,
) -> float:
    """Notional deterministik untuk satu entry riset.

    - fixed_fractional: equity * fixed_fraction_pct.
    - fixed_notional: fixed_notional_usdt.
    - Tidak ada leverage: dibatasi equity dan kas yang tersedia (termasuk fee).
    - Tidak ada minimum notional produksi (``bypass_min_notional``).
    """
    if equity <= 0 or cash <= 0:
        return 0.0
    if cfg.sizing_mode == "fixed_fractional":
        target = equity * float(cfg.fixed_fraction_pct)
    elif cfg.sizing_mode == "fixed_notional":
        target = float(cfg.fixed_notional_usdt)
    else:
        raise ValueError(f"sizing_mode tidak dikenal: {cfg.sizing_mode}")
    target = min(target, float(equity))
    affordable = float(cash) / (1.0 + float(fee_pct))
    return float(min(target, affordable))


# ---------------------------------------------------------------------- #
# Hasil
# ---------------------------------------------------------------------- #
@dataclass
class ResearchResult:
    strategy_name: str
    timeframe: str
    equity_curve: pd.DataFrame
    trades: pd.DataFrame
    metrics: dict[str, Any]
    warnings: list[str] = field(default_factory=list)
    metadata: dict[str, Any] = field(default_factory=dict)
    label: str = RESEARCH_LABEL

    def to_dict(self) -> dict[str, Any]:
        return {
            "label": self.label,
            "strategy_name": self.strategy_name,
            "timeframe": self.timeframe,
            "metrics": dict(self.metrics),
            "warnings": list(self.warnings),
            "metadata": dict(self.metadata),
            "num_trades": int(len(self.trades)),
            "trades": self.trades.to_dict(orient="records"),
        }

    def summary(self) -> str:
        m = self.metrics
        lines = [
            f"[{self.label}] strategy={self.strategy_name} timeframe={self.timeframe}",
            f"  Sizing: {self.metadata.get('sizing', '-')}",
            f"  Net return: {m['net_return_pct']:.2f}% | Gross: {m['gross_return_pct']:.2f}%",
            f"  CAGR: {m['cagr_pct']:.2f}% | Max DD: {m['max_drawdown_pct']:.2f}%",
            f"  Sharpe: {m['sharpe']:.2f} | Sortino: {m['sortino']:.2f}",
            f"  Trades: {m['num_trades']} | PF: {m['profit_factor']:.2f} | "
            f"Win: {m['win_rate_pct']:.1f}%",
            f"  Exposure: {m['exposure_pct']:.2f}% | Turnover: {m['turnover']:.2f}",
            f"  Fees: {m['fees_paid_usdt']:.4f} | Slip: {m['slippage_cost_usdt']:.4f}",
            f"  Return/exposure: {m['return_per_exposure_pct']:.2f}",
        ]
        if self.warnings:
            lines.append("  Warnings:")
            lines.extend(f"   - {w}" for w in self.warnings)
        return "\n".join(lines)


@dataclass
class BenchmarkResult:
    name: str
    equity_curve: pd.DataFrame
    metrics: dict[str, Any]
    metadata: dict[str, Any] = field(default_factory=dict)
    label: str = RESEARCH_LABEL

    def to_dict(self) -> dict[str, Any]:
        return {
            "label": self.label,
            "name": self.name,
            "metrics": dict(self.metrics),
            "metadata": dict(self.metadata),
        }


def _warnings(metrics: dict[str, Any], cfg: ResearchConfig) -> list[str]:
    warnings = [
        "RESEARCH ONLY: hasil tidak valid untuk klaim keamanan atau profit live."
    ]
    if int(metrics.get("num_trades", 0)) == 0:
        warnings.append("Tidak ada trade; sampel terlalu kecil untuk menyimpulkan edge.")
    if float(metrics.get("exposure_pct", 0.0)) > cfg.high_exposure_warning_pct:
        warnings.append(
            f"Exposure tinggi ({metrics['exposure_pct']:.1f}% > "
            f"{cfg.high_exposure_warning_pct:.1f}%): risiko akun tinggi."
        )
    if abs(float(metrics.get("max_drawdown_pct", 0.0))) > cfg.high_drawdown_warning_pct:
        warnings.append(
            f"Drawdown tinggi ({metrics['max_drawdown_pct']:.1f}%): "
            "risiko signifikan, simulasi tetap dilanjutkan tanpa circuit breaker."
        )
    return warnings


def _equity_frame(ts: np.ndarray, equity: np.ndarray, in_position: np.ndarray) -> pd.DataFrame:
    return pd.DataFrame(
        {
            "timestamp": ts.astype("int64"),
            "equity": equity.astype("float64"),
            "in_position": in_position.astype("float64"),
        }
    )


# ---------------------------------------------------------------------- #
# Engine
# ---------------------------------------------------------------------- #
class ResearchBacktestEngine:
    """Engine backtest riset tanpa RiskManager produksi."""

    def __init__(
        self,
        settings: Settings,
        strategy=None,
        research_config: ResearchConfig | None = None,
        timeframe: str | None = None,
    ) -> None:
        if settings.runtime.live_trading_enabled:
            raise ResearchModeViolation(
                "Mode riset tidak boleh dipakai dengan live trading aktif"
            )
        self.settings = settings
        self.research = research_config or settings.research
        self.timeframe = timeframe or settings.market.timeframe
        self.strategy = strategy or TrendBreakoutStrategy(settings.strategy)
        self.fee_pct = float(settings.backtest.fee_pct)
        self.slippage_pct = float(settings.backtest.slippage_pct)
        self.initial_cash = float(self.research.initial_cash)

    # Guard eksplisit: mode riset tidak dapat dipakai paper/live.
    def run_live(self, *args: Any, **kwargs: Any) -> None:  # pragma: no cover - guard
        raise ResearchModeViolation("ResearchBacktestEngine tidak mendukung live trading")

    def run_paper(self, *args: Any, **kwargs: Any) -> None:  # pragma: no cover - guard
        raise ResearchModeViolation("ResearchBacktestEngine tidak mendukung paper trading")

    def run(self, df: pd.DataFrame, signal_filter: pd.Series | None = None) -> ResearchResult:
        validate_ohlcv(df)
        if len(df) < 2:
            raise ValueError("Butuh minimal 2 bar untuk backtest riset")

        signals = self.strategy.generate_signals(df)
        if signal_filter is not None:
            filt = pd.Series(signal_filter).to_numpy(dtype=bool)
            if len(filt) != len(signals):
                raise ValueError("signal_filter harus sepanjang data")
            signals = signals.copy()
            signals["entry_signal"] = signals["entry_signal"].to_numpy(dtype=bool) & filt

        n = len(signals)
        ts = signals["timestamp"].to_numpy(dtype="int64")
        opens = signals["open"].to_numpy(dtype="float64")
        highs = signals["high"].to_numpy(dtype="float64")
        lows = signals["low"].to_numpy(dtype="float64")
        closes = signals["close"].to_numpy(dtype="float64")
        atr = signals["atr"].to_numpy(dtype="float64")
        entry_sig = signals["entry_signal"].to_numpy(dtype=bool)
        exit_sig = signals["exit_signal"].to_numpy(dtype=bool)

        broker = SimulatedBroker(self.initial_cash, self.fee_pct, self.slippage_pct)
        cfg = self.settings.backtest
        trades: list[dict[str, Any]] = []
        equity_values = np.full(n, self.initial_cash, dtype="float64")
        in_position = np.zeros(n, dtype=bool)
        blocked_entries = 0

        for i in range(1, n):
            prev = i - 1
            if broker.in_position:
                position = broker.position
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
            elif entry_sig[prev] and finite(atr[prev]) and atr[prev] > 0:
                equity = broker.equity(opens[i])
                notional = research_notional(self.research, equity, broker.cash, self.fee_pct)
                if notional > 0:
                    broker.buy(opens[i], notional, int(ts[i]), float(atr[prev]), i)
                else:
                    blocked_entries += 1
            equity_values[i] = broker.equity(closes[i])
            in_position[i] = broker.in_position

        if broker.in_position:
            position = broker.position
            trade = broker.sell(float(closes[-1]), int(ts[-1]), "end_of_data")
            trade["bars_held"] = (n - 1) - position.entry_index
            trades.append(trade)

        trades_df = pd.DataFrame(trades, columns=TRADE_COLUMNS)
        equity_df = _equity_frame(ts, equity_values, in_position)
        metrics = compute_metrics(
            equity_df["equity"],
            trades_df,
            self.initial_cash,
            bars_per_year=bars_per_year(self.timeframe),
            in_position=equity_df["in_position"],
            slippage_pct=self.slippage_pct,
        )
        metrics["blocked_entries"] = int(blocked_entries)
        metadata = {
            "label": RESEARCH_LABEL,
            "sizing": research_sizing_label(self.research),
            "sizing_mode": self.research.sizing_mode,
            "initial_cash": self.initial_cash,
            "fee_pct": self.fee_pct,
            "slippage_pct": self.slippage_pct,
            "timeframe": self.timeframe,
            "bars": n,
            "start_ts": int(ts[0]),
            "end_ts": int(ts[-1]),
            "entry_signals": int(entry_sig.sum()),
            "positions_opened": len(trades),
            "circuit_breaker": "disabled (research only)",
            "min_notional": "bypassed (research only)",
        }
        return ResearchResult(
            strategy_name=getattr(self.strategy, "name", "unknown"),
            timeframe=self.timeframe,
            equity_curve=equity_df,
            trades=trades_df,
            metrics=metrics,
            warnings=_warnings(metrics, self.research),
            metadata=metadata,
        )


# ---------------------------------------------------------------------- #
# Benchmark
# ---------------------------------------------------------------------- #
def _hold_benchmark(
    df: pd.DataFrame,
    settings: Settings,
    fraction: float,
    name: str,
    timeframe: str | None = None,
) -> BenchmarkResult:
    validate_ohlcv(df)
    n = len(df)
    if n < 2:
        raise ValueError("Butuh minimal 2 bar untuk benchmark")
    timeframe = timeframe or settings.market.timeframe
    initial = float(settings.research.initial_cash)
    fee = float(settings.backtest.fee_pct)
    slip = float(settings.backtest.slippage_pct)

    ts = df["timestamp"].to_numpy(dtype="int64")
    opens = df["open"].to_numpy(dtype="float64")
    closes = df["close"].to_numpy(dtype="float64")

    fraction = float(min(max(fraction, 0.0), 1.0))
    if fraction <= 0.0:
        equity = np.full(n, initial, dtype="float64")
        equity_df = _equity_frame(ts, equity, np.zeros(n, dtype=bool))
        metrics = compute_metrics(
            equity_df["equity"],
            pd.DataFrame(columns=TRADE_COLUMNS),
            initial,
            bars_per_year=bars_per_year(timeframe),
            in_position=equity_df["in_position"],
            slippage_pct=slip,
        )
        return BenchmarkResult(name=name, equity_curve=equity_df, metrics=metrics,
                               metadata={"target_exposure_pct": 0.0})

    broker = SimulatedBroker(initial, fee, slip)
    notional = min(initial * fraction, broker.cash / (1.0 + fee))
    broker.buy(float(opens[0]), notional, int(ts[0]), 1.0, 0)

    equity_values = np.full(n, initial, dtype="float64")
    for i in range(n):
        equity_values[i] = broker.equity(closes[i])
    # Exposure = porsi modal yang dialokasikan (bukan sekadar bool), agar
    # benchmark matched-exposure melaporkan exposure yang benar.
    in_position = np.full(n, fraction, dtype="float64")

    trade = broker.sell(float(closes[-1]), int(ts[-1]), "benchmark_end")
    trade["bars_held"] = n - 1
    trades_df = pd.DataFrame([trade], columns=TRADE_COLUMNS)
    equity_df = _equity_frame(ts, equity_values, in_position)
    metrics = compute_metrics(
        equity_df["equity"],
        trades_df,
        initial,
        bars_per_year=bars_per_year(timeframe),
        in_position=equity_df["in_position"],
        slippage_pct=slip,
    )
    return BenchmarkResult(
        name=name,
        equity_curve=equity_df,
        metrics=metrics,
        metadata={
            "target_exposure_pct": fraction * 100.0,
            "fee_pct": fee,
            "slippage_pct": slip,
        },
    )


def benchmark_buy_and_hold(
    df: pd.DataFrame, settings: Settings, timeframe: str | None = None
) -> BenchmarkResult:
    """Buy-and-hold full exposure (100% modal, beli di open awal, tahan)."""
    return _hold_benchmark(df, settings, 1.0, "buy_and_hold", timeframe)


def benchmark_cash(
    df: pd.DataFrame, settings: Settings, timeframe: str | None = None
) -> BenchmarkResult:
    """Cash / no-trade benchmark (equity konstan, tanpa posisi)."""
    return _hold_benchmark(df, settings, 0.0, "cash", timeframe)


def benchmark_matched_exposure(
    df: pd.DataFrame,
    settings: Settings,
    exposure_fraction: float,
    timeframe: str | None = None,
) -> BenchmarkResult:
    """Buy-and-hold dengan porsi modal tetap sebanding exposure strategi."""
    return _hold_benchmark(
        df, settings, exposure_fraction, "matched_exposure", timeframe
    )
