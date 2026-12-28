"""Walk-forward riset pada development data (RESEARCH ONLY).

Aturan:
- Hanya memakai development data. Final holdout Tahap 4 ditolak bila hash-nya
  ada di ledger holdout (guard eksplisit).
- Fold test berurutan tanpa tumpang tindih; target >= 6 bulan per fold.
- Setiap fold memakai konteks warmup sebelum test_start, tetapi metrik hanya
  dihitung dari test_start (tanpa lookahead; sinyal tetap close t -> open t+1).
- Deterministik: tidak ada randomisasi.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from backtest.metrics import compute_metrics
from core.config import ResearchConfig, Settings
from core.paths import DATA_DIR
from core.timeframes import bars_per_year, timeframe_ms
from market_data.storage import dataset_hash
from research.research_backtest import (
    RESEARCH_LABEL,
    ResearchBacktestEngine,
    benchmark_buy_and_hold,
)
from research.strategy_research import load_holdout_ledger
from strategies.indicators import warmup_bars
from strategies.registry import make_strategy

# 6 bulan ~ 182 hari (konservatif, bukan 183-184) untuk target test per fold.
SIX_MONTHS_MS = 182 * 86_400_000

DEFAULT_LEDGER_PATH = DATA_DIR / "final_holdout_ledger.json"

_METRIC_KEYS = (
    "gross_return_pct",
    "net_return_pct",
    "cagr_pct",
    "max_drawdown_pct",
    "profit_factor",
    "expectancy_usdt",
    "sharpe",
    "sortino",
    "num_trades",
    "win_rate_pct",
    "exposure_pct",
    "turnover",
    "fees_paid_usdt",
    "slippage_cost_usdt",
    "avg_holding_bars",
    "return_per_exposure_pct",
)


@dataclass(frozen=True)
class ResearchFold:
    index: int
    train_start: int
    train_end: int
    test_start: int
    test_end: int

    @property
    def train_bars(self) -> int:
        return self.train_end - self.train_start

    @property
    def test_bars(self) -> int:
        return self.test_end - self.test_start

    def to_dict(self) -> dict[str, Any]:
        return {
            "index": self.index,
            "train_start": self.train_start,
            "train_end": self.train_end,
            "test_start": self.test_start,
            "test_end": self.test_end,
            "train_bars": self.train_bars,
            "test_bars": self.test_bars,
        }


def make_research_folds(
    n_bars: int,
    timeframe: str,
    n_folds: int = 5,
    min_train_bars: int = 200,
) -> list[ResearchFold]:
    """Bangun fold walk-forward dengan test >= 6 bulan (bila data memadai)."""
    if n_bars <= 0:
        raise ValueError("n_bars harus positif")
    if n_folds < 2:
        raise ValueError("n_folds minimal 2")
    test_bars = max(1, int(round(SIX_MONTHS_MS / timeframe_ms(timeframe))))
    available = int(n_bars) - int(min_train_bars)
    if available < 2 * test_bars:
        raise ValueError(
            f"Data tidak cukup untuk >=2 fold test {test_bars} bar "
            f"(tersedia {available} bar setelah train minimum)"
        )
    max_folds = available // test_bars
    folds = min(int(n_folds), int(max_folds))
    initial_train = int(n_bars) - folds * test_bars
    out: list[ResearchFold] = []
    for k in range(folds):
        test_start = initial_train + k * test_bars
        out.append(
            ResearchFold(
                index=k,
                train_start=0,
                train_end=test_start,
                test_start=test_start,
                test_end=test_start + test_bars,
            )
        )
    return out


def ensure_not_holdout(df: pd.DataFrame, ledger_path: str | Path | None = None) -> None:
    """Tolak data yang hash-nya tercatat sebagai final holdout Tahap 4."""
    path = Path(ledger_path) if ledger_path else DEFAULT_LEDGER_PATH
    if not path.exists() or len(df) == 0:
        return
    records = load_holdout_ledger(path)
    hashes = {str(rec.get("sha256")) for rec in records if rec.get("sha256")}
    if dataset_hash(df) in hashes:
        raise ValueError(
            "Dataset yang diberikan adalah final holdout Tahap 4 (hash cocok). "
            "Holdout tidak boleh dipakai untuk riset/tuning."
        )


def _window_metrics(
    result,
    test_start_ts: int,
    timeframe: str,
    slippage_pct: float,
) -> dict[str, Any]:
    """Hitung metrik hanya pada jendela test (mulai dari test_start_ts)."""
    eq = result.equity_curve
    mask = eq["timestamp"].to_numpy(dtype="int64") >= int(test_start_ts)
    sub = eq.loc[mask].reset_index(drop=True)
    if sub.empty:
        return {k: 0.0 for k in _METRIC_KEYS} | {"num_trades": 0}
    initial = float(sub["equity"].iloc[0])
    trades = result.trades
    if len(trades):
        trades = trades[trades["entry_ts"] >= int(test_start_ts)].reset_index(drop=True)
    metrics = compute_metrics(
        sub["equity"],
        trades,
        initial,
        bars_per_year=bars_per_year(timeframe),
        in_position=sub["in_position"],
        slippage_pct=slippage_pct,
    )
    return {k: metrics.get(k, 0.0) for k in _METRIC_KEYS} | {
        "num_trades": int(metrics.get("num_trades", 0)),
    }


@dataclass
class FoldResult:
    fold: ResearchFold
    metrics: dict[str, Any]
    buy_hold_pct: float
    warnings: list[str] = field(default_factory=list)

    @property
    def net_minus_buy_hold_pct(self) -> float:
        return float(self.metrics["net_return_pct"] - self.buy_hold_pct)

    def to_dict(self) -> dict[str, Any]:
        return {
            "fold": self.fold.to_dict(),
            "metrics": dict(self.metrics),
            "buy_hold_pct": self.buy_hold_pct,
            "net_minus_buy_hold_pct": self.net_minus_buy_hold_pct,
            "warnings": list(self.warnings),
        }


@dataclass
class StrategyWalkForward:
    strategy: str
    folds: list[FoldResult]
    warnings: list[str] = field(default_factory=list)

    def aggregate(self) -> dict[str, Any]:
        if not self.folds:
            return {
                "num_folds": 0,
                "mean_test_return_pct": 0.0,
                "median_test_return_pct": 0.0,
                "positive_folds": 0,
                "worst_test_max_drawdown_pct": 0.0,
                "total_test_trades": 0,
                "mean_profit_factor": 0.0,
                "mean_minus_buy_hold_pct": 0.0,
                "consistent_positive_folds": 0,
            }
        returns = [f.metrics["net_return_pct"] for f in self.folds]
        return {
            "num_folds": len(self.folds),
            "mean_test_return_pct": float(np.mean(returns)),
            "median_test_return_pct": float(np.median(returns)),
            "positive_folds": int(sum(1 for r in returns if r > 0)),
            "worst_test_max_drawdown_pct": float(
                min(f.metrics["max_drawdown_pct"] for f in self.folds)
            ),
            "total_test_trades": int(sum(f.metrics["num_trades"] for f in self.folds)),
            "mean_profit_factor": float(
                np.mean([f.metrics["profit_factor"] for f in self.folds])
            ),
            "mean_minus_buy_hold_pct": float(
                np.mean([f.net_minus_buy_hold_pct for f in self.folds])
            ),
            "consistent_positive_folds": int(
                sum(
                    1
                    for f in self.folds
                    if f.metrics["net_return_pct"] > 0
                    and f.metrics["num_trades"] >= 10
                )
            ),
        }

    def to_dict(self) -> dict[str, Any]:
        return {
            "label": RESEARCH_LABEL,
            "strategy": self.strategy,
            "aggregate": self.aggregate(),
            "folds": [f.to_dict() for f in self.folds],
            "warnings": list(self.warnings),
        }


@dataclass
class ResearchWalkForwardReport:
    timeframe: str
    n_folds: int
    test_bars_per_fold: int
    total_bars: int
    results: list[StrategyWalkForward]
    warnings: list[str] = field(default_factory=list)
    label: str = RESEARCH_LABEL

    def to_dict(self) -> dict[str, Any]:
        return {
            "label": self.label,
            "timeframe": self.timeframe,
            "n_folds": self.n_folds,
            "test_bars_per_fold": self.test_bars_per_fold,
            "total_bars": self.total_bars,
            "results": [r.to_dict() for r in self.results],
            "warnings": list(self.warnings),
        }

    def summary(self) -> str:
        lines = [
            f"[{self.label}] RESEARCH WALK-FORWARD timeframe={self.timeframe} "
            f"folds={self.n_folds} test_bars/fold={self.test_bars_per_fold}",
            "  Strategi | Mean% | Median% | PosFolds | Trades | Mean-BH% | Consistent",
        ]
        for result in self.results:
            a = result.aggregate()
            lines.append(
                f"  {result.strategy:<18} | {a['mean_test_return_pct']:>7.2f} | "
                f"{a['median_test_return_pct']:>7.2f} | "
                f"{a['positive_folds']}/{a['num_folds']} | "
                f"{a['total_test_trades']:>6d} | "
                f"{a['mean_minus_buy_hold_pct']:>8.2f} | "
                f"{a['consistent_positive_folds']}/{a['num_folds']}"
            )
        if self.warnings:
            lines.append("  Warnings:")
            lines.extend(f"   - {w}" for w in self.warnings)
        return "\n".join(lines)


def run_research_walk_forward(
    settings: Settings,
    dev_df: pd.DataFrame,
    strategy_names: tuple[str, ...] | list[str] | None = None,
    timeframe: str | None = None,
    n_folds: int = 5,
    ledger_path: str | Path | None = None,
    research_config: ResearchConfig | None = None,
) -> ResearchWalkForwardReport:
    """Jalankan walk-forward research pada dev data (deterministik)."""
    timeframe = timeframe or settings.market.timeframe
    ensure_not_holdout(dev_df, ledger_path)

    if strategy_names:
        names = [str(n).strip() for n in strategy_names if str(n).strip()]
    else:
        names = ["trend_breakout", "ema_trend", "donchian_breakout", "momentum", "mean_reversion"]
    from strategies.registry import available_strategies

    unknown = [n for n in names if n not in available_strategies()]
    if unknown:
        raise ValueError(f"Strategi tidak dikenal: {unknown}")

    min_train = warmup_bars(settings.strategy) * 4
    folds = make_research_folds(
        len(dev_df), timeframe, n_folds=n_folds, min_train_bars=min_train
    )
    test_bars = folds[0].test_bars
    ts = dev_df["timestamp"].to_numpy(dtype="int64")
    context_bars = warmup_bars(settings.strategy) + 5
    slippage_pct = float(settings.backtest.slippage_pct)
    min_trades = int(settings.walk_forward.min_trades_warning)

    results: list[StrategyWalkForward] = []
    report_warnings: list[str] = [
        "RESEARCH ONLY: tidak ada klaim keamanan live.",
        f"Final holdout Tahap 4 tidak dipakai (guard hash ledger).",
    ]
    if len(folds) < n_folds:
        report_warnings.append(
            f"Data hanya memadai untuk {len(folds)} fold (diminta {n_folds})."
        )

    for name in names:
        fold_results: list[FoldResult] = []
        strategy_warnings: list[str] = []
        for fold in folds:
            context_start = max(0, fold.test_start - context_bars)
            chunk = dev_df.iloc[context_start : fold.test_end].reset_index(drop=True)
            test_start_ts = int(ts[fold.test_start])
            engine = ResearchBacktestEngine(
                settings,
                strategy=make_strategy(name, settings.strategy),
                research_config=research_config,
                timeframe=timeframe,
            )
            result = engine.run(chunk)
            metrics = _window_metrics(result, test_start_ts, timeframe, slippage_pct)

            test_slice = dev_df.iloc[fold.test_start : fold.test_end].reset_index(drop=True)
            bh = benchmark_buy_and_hold(test_slice, settings, timeframe)
            bh_pct = float(bh.metrics["net_return_pct"])

            warnings: list[str] = []
            if metrics["num_trades"] < min_trades:
                warnings.append(
                    f"Trade test fold {fold.index} terlalu sedikit "
                    f"({metrics['num_trades']} < {min_trades})."
                )
            fold_results.append(
                FoldResult(
                    fold=fold,
                    metrics=metrics,
                    buy_hold_pct=bh_pct,
                    warnings=warnings,
                )
            )
        strategy_warnings.extend(
            w for fold_result in fold_results for w in fold_result.warnings
        )
        results.append(
            StrategyWalkForward(
                strategy=name,
                folds=fold_results,
                warnings=strategy_warnings,
            )
        )

    return ResearchWalkForwardReport(
        timeframe=timeframe,
        n_folds=len(folds),
        test_bars_per_fold=test_bars,
        total_bars=int(len(dev_df)),
        results=results,
        warnings=report_warnings,
    )
