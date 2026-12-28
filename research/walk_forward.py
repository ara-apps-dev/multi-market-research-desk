"""Walk-forward research kronologis untuk Stage 6 (RESEARCH ONLY).

Modul ini memperluas infrastruktur Tahap 5
(:mod:`research.research_walk_forward`) dengan:

- mode ``expanding`` (train tumbuh) dan ``rolling`` (train berjendela tetap);
- **purge** & **embargo** eksplisit untuk observasi yang tumpang tindih
  (mis. horizon holding/forward return) sehingga batas train-test tidak bocor;
- evaluasi independen per fold: gross vs net, expectancy, drawdown, exposure,
  turnover, jumlah trade, distribusi regime, dan ketidakpastian statistik
  (CI bootstrap blok + HAC/Newey-West + effective sample size);
- agregasi yang **tidak** menyimpulkan positif bila hasil bergantung pada satu
  periode.

Aturan keras:
- Tidak ada random split, tidak ada optimasi parameter dari hasil validasi.
  Modul ini hanya *mengevaluasi* strategi secara kronologis.
- Final holdout Tahap 4 ditolak lewat guard hash ledger.
- Sinyal tetap close ``t`` -> eksekusi open ``t+1`` lewat
  :class:`research.research_backtest.ResearchBacktestEngine`.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Sequence

import numpy as np
import pandas as pd

from backtest.metrics import compute_metrics
from core.config import ResearchConfig, Settings
from core.timeframes import bars_per_year, timeframe_ms
from market_data.storage import dataset_hash
from research.cost_model import assumptions_from_settings, cost_summary
from research.edge_statistics import (
    DEFAULT_ALPHA,
    DEFAULT_MIN_SAMPLES,
    DEFAULT_N_BOOT,
    DEFAULT_SEED,
    describe_values,
)
from research.market_regime import add_regime_columns
from research.research_backtest import (
    RESEARCH_LABEL,
    ResearchBacktestEngine,
    benchmark_buy_and_hold,
    benchmark_matched_exposure,
)
from research.research_walk_forward import (
    DEFAULT_LEDGER_PATH,
    SIX_MONTHS_MS,
    ensure_not_holdout,
)
from strategies.indicators import warmup_bars
from strategies.registry import available_strategies, make_strategy

DEFAULT_STRATEGIES = (
    "trend_breakout",
    "ema_trend",
    "donchian_breakout",
    "momentum",
    "mean_reversion",
)

_MODES = ("expanding", "rolling")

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
class WalkForwardConfig:
    """Konfigurasi fold walk-forward.

    ``purge_bars=None`` berarti otomatis memakai ``max_holding_bars`` dari
    konfigurasi backtest (horizon holding maksimum), karena observasi trade
    bisa tumpang tindih selama durasi tersebut.
    """

    n_folds: int = 5
    mode: str = "expanding"
    min_train_bars: int = 200
    test_bars: int | None = None
    purge_bars: int | None = None
    embargo_bars: int = 0

    def __post_init__(self) -> None:
        if self.n_folds < 2:
            raise ValueError("n_folds minimal 2")
        if self.mode not in _MODES:
            raise ValueError(f"mode harus salah satu dari {_MODES}, dapat {self.mode!r}")
        if self.min_train_bars < 1:
            raise ValueError("min_train_bars minimal 1")
        if self.test_bars is not None and self.test_bars < 1:
            raise ValueError("test_bars harus positif bila diberikan")
        if self.purge_bars is not None and self.purge_bars < 0:
            raise ValueError("purge_bars tidak boleh negatif")
        if self.embargo_bars < 0:
            raise ValueError("embargo_bars tidak boleh negatif")


@dataclass(frozen=True)
class WalkForwardFold:
    index: int
    train_start: int
    train_end: int
    test_start: int
    test_end: int
    purge_bars: int
    embargo_bars: int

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
            "purge_bars": self.purge_bars,
            "embargo_bars": self.embargo_bars,
        }


def make_walk_forward_folds(
    n_bars: int,
    timeframe: str,
    config: WalkForwardConfig | None = None,
    *,
    purge_bars: int = 0,
) -> list[WalkForwardFold]:
    """Bangun fold kronologis tanpa tumpang tindih pada jendela test."""
    cfg = config or WalkForwardConfig()
    n_bars = int(n_bars)
    if n_bars <= 0:
        raise ValueError("n_bars harus positif")

    test_bars = cfg.test_bars or max(
        1, int(round(SIX_MONTHS_MS / timeframe_ms(timeframe)))
    )
    purge = int(purge_bars if cfg.purge_bars is None else cfg.purge_bars)
    embargo = int(cfg.embargo_bars)
    gap = purge + embargo

    required = cfg.min_train_bars + gap
    available = n_bars - required
    if available < 2 * test_bars:
        raise ValueError(
            f"Data tidak cukup untuk >=2 fold test {test_bars} bar "
            f"(tersedia {available} bar setelah train minimum {required})"
        )

    max_folds = available // test_bars
    folds = min(cfg.n_folds, int(max_folds))
    initial_train = n_bars - folds * test_bars
    if initial_train < required:
        raise ValueError(
            f"initial_train {initial_train} < train minimum {required} "
            "(data tidak memadai untuk konfigurasi ini)"
        )

    out: list[WalkForwardFold] = []
    for k in range(folds):
        test_start = initial_train + k * test_bars
        test_end = test_start + test_bars
        train_end = test_start - gap
        if cfg.mode == "expanding":
            train_start = 0
        else:
            train_start = max(0, train_end - initial_train)
        out.append(
            WalkForwardFold(
                index=k,
                train_start=train_start,
                train_end=train_end,
                test_start=test_start,
                test_end=test_end,
                purge_bars=purge,
                embargo_bars=embargo,
            )
        )
    return out


def _fold_metrics(
    result, test_start_ts: int, timeframe: str, slippage_pct: float
) -> dict[str, Any]:
    """Metrik hanya pada jendela test mulai ``test_start_ts``."""
    eq = result.equity_curve
    mask = eq["timestamp"].to_numpy(dtype="int64") >= int(test_start_ts)
    sub = eq.loc[mask].reset_index(drop=True)
    if sub.empty:
        return {k: 0.0 for k in _METRIC_KEYS} | {
            "num_trades": 0,
            "initial_cash": 0.0,
        }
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
        "initial_cash": initial,
    }


def _test_trades(result, test_start_ts: int) -> pd.DataFrame:
    trades = result.trades
    if len(trades) == 0:
        return trades.reset_index(drop=True)
    return trades[trades["entry_ts"] >= int(test_start_ts)].reset_index(drop=True)


def _fold_regime_distribution(
    labeled: pd.DataFrame, test_start: int, test_end: int
) -> dict[str, Any]:
    """Distribusi label regime pada jendela test (bar valid saja)."""
    sl = labeled.iloc[int(test_start) : int(test_end)]
    if sl.empty:
        return {"total_bars": 0, "valid_bars": 0, "labels": {}}
    valid = sl["regime_valid"].astype(bool)
    valid_bars = int(valid.sum())
    labels: dict[str, float] = {}
    if valid_bars:
        counts = sl.loc[valid, "regime_label"].astype(str).value_counts()
        labels = {
            str(k): round(100.0 * float(v) / valid_bars, 4)
            for k, v in counts.items()
        }
        flags = {}
        for col in ("trending", "ranging", "high_vol", "low_vol"):
            flags[col] = round(
                100.0 * float(sl[col].astype(bool).sum()) / valid_bars, 4
            )
    else:
        flags = {}
    return {
        "total_bars": int(len(sl)),
        "valid_bars": valid_bars,
        "labels_pct": labels,
        "flags_pct": flags,
    }


@dataclass
class FoldEvaluation:
    fold: WalkForwardFold
    metrics: dict[str, Any]
    costs: dict[str, Any]
    uncertainty: dict[str, Any]
    regime: dict[str, Any]
    buy_hold_pct: float
    matched_exposure_pct: float | None
    warnings: list[str] = field(default_factory=list)

    @property
    def net_minus_buy_hold_pct(self) -> float:
        return float(self.metrics["net_return_pct"] - self.buy_hold_pct)

    @property
    def net_minus_matched_pct(self) -> float | None:
        if self.matched_exposure_pct is None:
            return None
        return float(self.metrics["net_return_pct"] - self.matched_exposure_pct)

    def to_dict(self) -> dict[str, Any]:
        return {
            "fold": self.fold.to_dict(),
            "metrics": dict(self.metrics),
            "costs": dict(self.costs),
            "uncertainty": dict(self.uncertainty),
            "regime": dict(self.regime),
            "buy_hold_pct": self.buy_hold_pct,
            "matched_exposure_pct": self.matched_exposure_pct,
            "net_minus_buy_hold_pct": self.net_minus_buy_hold_pct,
            "net_minus_matched_pct": self.net_minus_matched_pct,
            "warnings": list(self.warnings),
        }


@dataclass
class StrategyWalkForward:
    strategy: str
    folds: list[FoldEvaluation]
    warnings: list[str] = field(default_factory=list)

    def aggregate(self) -> dict[str, Any]:
        if not self.folds:
            return {
                "num_folds": 0,
                "mean_net_return_pct": 0.0,
                "median_net_return_pct": 0.0,
                "std_net_return_pct": 0.0,
                "mean_gross_return_pct": 0.0,
                "positive_folds": 0,
                "mean_minus_buy_hold_pct": 0.0,
                "worst_max_drawdown_pct": 0.0,
                "total_trades": 0,
                "positive_net_after_costs": False,
                "single_period_dependence": True,
                "verdict": "no_data",
            }
        net = np.array([f.metrics["net_return_pct"] for f in self.folds], dtype="float64")
        gross = np.array(
            [f.costs.get("gross_return_pct") or 0.0 for f in self.folds],
            dtype="float64",
        )
        net_bh = np.array(
            [f.net_minus_buy_hold_pct for f in self.folds], dtype="float64"
        )
        positive_folds = int((net > 0).sum())
        n_folds = len(self.folds)
        positive_net = [max(0.0, float(x)) for x in net]
        total_positive = float(sum(positive_net))
        best_share = (
            float(max(positive_net) / total_positive) if total_positive > 0 else 0.0
        )
        single_period = bool(n_folds >= 3 and positive_folds == 1)
        concentrated = bool(positive_folds >= 2 and best_share > 0.75)

        if positive_folds == 0:
            verdict = "no_positive_fold"
        elif single_period:
            verdict = "single_period_dependence"
        elif positive_folds == n_folds:
            verdict = "consistently_positive"
        else:
            verdict = "mixed"

        return {
            "num_folds": n_folds,
            "mean_net_return_pct": float(np.mean(net)),
            "median_net_return_pct": float(np.median(net)),
            "std_net_return_pct": float(np.std(net, ddof=0)),
            "mean_gross_return_pct": float(np.mean(gross)),
            "positive_folds": positive_folds,
            "mean_minus_buy_hold_pct": float(np.mean(net_bh)),
            "worst_max_drawdown_pct": float(
                min(f.metrics["max_drawdown_pct"] for f in self.folds)
            ),
            "total_trades": int(sum(f.metrics["num_trades"] for f in self.folds)),
            "positive_net_after_costs": bool(np.mean(net) > 0),
            "best_fold_share_of_positive": round(best_share, 4),
            "concentrated_in_one_fold": concentrated,
            "single_period_dependence": single_period,
            "verdict": verdict,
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
class WalkForwardReport:
    timeframe: str
    config: dict[str, Any]
    total_bars: int
    results: list[StrategyWalkForward]
    dataset: dict[str, Any]
    warnings: list[str] = field(default_factory=list)
    label: str = RESEARCH_LABEL

    def to_dict(self) -> dict[str, Any]:
        return {
            "label": self.label,
            "timeframe": self.timeframe,
            "config": dict(self.config),
            "total_bars": self.total_bars,
            "dataset": dict(self.dataset),
            "results": [r.to_dict() for r in self.results],
            "warnings": list(self.warnings),
        }

    def summary(self) -> str:
        lines = [
            f"[{self.label}] WALK-FORWARD timeframe={self.timeframe} "
            f"folds={self.config.get('n_folds')} mode={self.config.get('mode')}",
            "  Strategi | MeanNet% | Median% | PosFolds | Gross% | "
            "Trades | Verdict",
        ]
        for res in self.results:
            a = res.aggregate()
            lines.append(
                f"  {res.strategy:<18} | {a['mean_net_return_pct']:>8.2f} | "
                f"{a['median_net_return_pct']:>7.2f} | "
                f"{a['positive_folds']}/{a['num_folds']} | "
                f"{a['mean_gross_return_pct']:>6.2f} | "
                f"{a['total_trades']:>6d} | {a['verdict']}"
            )
        if self.warnings:
            lines.append("  Warnings:")
            lines.extend(f"   - {w}" for w in self.warnings)
        return "\n".join(lines)


def _resolve_names(names: Sequence[str] | None) -> list[str]:
    available = available_strategies()
    resolved = [str(n).strip() for n in (names or DEFAULT_STRATEGIES) if str(n).strip()]
    unknown = [n for n in resolved if n not in available]
    if unknown:
        raise ValueError(f"Strategi tidak dikenal: {unknown}")
    return resolved


def run_walk_forward(
    settings: Settings,
    dev_df: pd.DataFrame,
    strategy_names: Sequence[str] | None = None,
    timeframe: str | None = None,
    *,
    config: WalkForwardConfig | None = None,
    research_config: ResearchConfig | None = None,
    ledger_path: str | Path | None = None,
    n_boot: int = DEFAULT_N_BOOT,
    alpha: float = DEFAULT_ALPHA,
    seed: int = DEFAULT_SEED,
    min_samples: int = DEFAULT_MIN_SAMPLES,
) -> WalkForwardReport:
    """Evaluasi walk-forward kronologis pada dev data (holdout ditolak)."""
    timeframe = timeframe or settings.market.timeframe
    ensure_not_holdout(dev_df, ledger_path or DEFAULT_LEDGER_PATH)

    cfg = config or WalkForwardConfig()
    names = _resolve_names(strategy_names)

    auto_purge = int(settings.backtest.max_holding_bars)
    folds = make_walk_forward_folds(
        len(dev_df), timeframe, cfg, purge_bars=auto_purge
    )
    test_bars = folds[0].test_bars
    ts = dev_df["timestamp"].to_numpy(dtype="int64")
    context_bars = warmup_bars(settings.strategy) + 5
    slippage_pct = float(settings.backtest.slippage_pct)
    assumptions = assumptions_from_settings(settings)
    min_trades = int(settings.walk_forward.min_trades_warning)

    labeled = add_regime_columns(dev_df, settings.strategy, timeframe)

    warnings: list[str] = [
        "RESEARCH ONLY: tidak ada klaim keamanan atau profit live.",
        "Final holdout Tahap 4 tidak dipakai (guard hash ledger).",
        "Tidak ada random split dan tidak ada optimasi parameter dari hasil "
        "validasi; fold hanya mengevaluasi secara kronologis.",
        f"Purge otomatis = max_holding_bars ({auto_purge} bar) untuk menghindari "
        "tumpang tindih observasi di batas train-test.",
    ]
    if len(folds) < cfg.n_folds:
        warnings.append(
            f"Data hanya memadai untuk {len(folds)} fold (diminta {cfg.n_folds})."
        )

    results: list[StrategyWalkForward] = []
    for name in names:
        fold_evals: list[FoldEvaluation] = []
        strat_warnings: list[str] = []
        for fold in folds:
            context_start = max(fold.train_start, fold.test_start - context_bars)
            chunk = dev_df.iloc[context_start : fold.test_end].reset_index(drop=True)
            test_start_ts = int(ts[fold.test_start])
            engine = ResearchBacktestEngine(
                settings,
                strategy=make_strategy(name, settings.strategy),
                research_config=research_config,
                timeframe=timeframe,
            )
            result = engine.run(chunk)
            metrics = _fold_metrics(result, test_start_ts, timeframe, slippage_pct)
            trades = _test_trades(result, test_start_ts)

            costs = cost_summary(
                trades,
                initial_cash=float(metrics["initial_cash"]) or 1.0,
                exposure_pct=float(metrics.get("exposure_pct", 0.0)),
                assumptions=assumptions,
            )

            returns = (
                trades["return_pct"].to_numpy(dtype="float64")
                if len(trades) and "return_pct" in trades
                else np.empty(0, dtype="float64")
            )
            uncertainty = describe_values(
                returns,
                block_size=1,
                n_boot=n_boot,
                alpha=alpha,
                seed=seed,
                min_samples=min_samples,
            )

            test_slice = dev_df.iloc[fold.test_start : fold.test_end].reset_index(
                drop=True
            )
            bh = benchmark_buy_and_hold(test_slice, settings, timeframe)
            bh_pct = float(bh.metrics["net_return_pct"])
            exposure_frac = min(1.0, max(0.0, float(metrics.get("exposure_pct", 0.0)) / 100.0))
            matched_pct: float | None = None
            if exposure_frac > 0:
                matched = benchmark_matched_exposure(
                    test_slice, settings, exposure_frac, timeframe
                )
                matched_pct = float(matched.metrics["net_return_pct"])

            fold_warn: list[str] = []
            if metrics["num_trades"] < min_trades:
                fold_warn.append(
                    f"Trade fold {fold.index} sedikit "
                    f"({metrics['num_trades']} < {min_trades})."
                )
            if uncertainty.get("insufficient_evidence"):
                fold_warn.append(
                    f"Bukti statistik fold {fold.index} tidak memadai "
                    f"(n={uncertainty.get('n')}, "
                    f"effective_n={uncertainty.get('effective_n')})."
                )

            fold_evals.append(
                FoldEvaluation(
                    fold=fold,
                    metrics=metrics,
                    costs=costs,
                    uncertainty=uncertainty,
                    regime=_fold_regime_distribution(
                        labeled, fold.test_start, fold.test_end
                    ),
                    buy_hold_pct=bh_pct,
                    matched_exposure_pct=matched_pct,
                    warnings=fold_warn,
                )
            )
            strat_warnings.extend(fold_warn)

        results.append(
            StrategyWalkForward(
                strategy=name, folds=fold_evals, warnings=strat_warnings
            )
        )

    dataset_info = {
        "bars": int(len(dev_df)),
        "start_ts": int(ts[0]),
        "end_ts": int(ts[-1]),
        "sha256": dataset_hash(dev_df),
        "timeframe": timeframe,
    }
    config_info = {
        "n_folds": len(folds),
        "requested_folds": cfg.n_folds,
        "mode": cfg.mode,
        "test_bars_per_fold": int(test_bars),
        "min_train_bars": int(cfg.min_train_bars),
        "purge_bars": int(folds[0].purge_bars if folds else 0),
        "embargo_bars": int(cfg.embargo_bars),
        "cost_assumptions": {
            "fee_pct": float(assumptions.fee_pct),
            "slippage_pct": float(assumptions.slippage_pct),
            "round_trip_pct": float(assumptions.round_trip_pct),
        },
    }

    return WalkForwardReport(
        timeframe=timeframe,
        config=config_info,
        total_bars=int(len(dev_df)),
        results=results,
        dataset=dataset_info,
        warnings=warnings,
    )
