"""Riset strategi (Tahap 4): pembanding independen & final out-of-sample.

Prinsip:
- Setiap strategi diuji sendiri-sendiri. Tidak ada ensemble.
- Development (train+validasi) dipakai untuk apa pun yang bersifat memilih.
- Final holdout (bagian paling akhir data) HANYA dievaluasi sekali setelah
  keputusan selesai. Modul ini mencatat setiap evaluasi holdout ke ledger
  berisi hash dataset agar pengulangan pada data yang sama terdeteksi.
- Tidak ada optimasi parameter otomatis di sini.
"""

from __future__ import annotations

import json
import logging
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pandas as pd

from backtest.engine import BacktestEngine
from core.config import Settings, WalkForwardConfig
from market_data.storage import dataset_hash
from strategies.base import BaseStrategy
from strategies.indicators import validate_ohlcv
from strategies.registry import available_strategies, make_strategy
from validation.walk_forward import WalkForwardReport, run_walk_forward

logger = logging.getLogger(__name__)

# Minimum bar per bagian agar split dev/holdout bermakna.
MIN_SPLIT_BARS = 50


@dataclass(frozen=True)
class HoldoutSplit:
    dev: pd.DataFrame
    holdout: pd.DataFrame
    holdout_ratio: float

    @property
    def dev_bars(self) -> int:
        return int(len(self.dev))

    @property
    def holdout_bars(self) -> int:
        return int(len(self.holdout))

    @property
    def holdout_hash(self) -> str:
        return dataset_hash(self.holdout)

    @property
    def holdout_start_ts(self) -> int:
        return int(self.holdout["timestamp"].iloc[0])

    @property
    def holdout_end_ts(self) -> int:
        return int(self.holdout["timestamp"].iloc[-1])


def split_dev_holdout(
    df: pd.DataFrame,
    holdout_ratio: float = 0.2,
    min_bars: int = MIN_SPLIT_BARS,
) -> HoldoutSplit:
    """Bagi data kronologis: dev (awal) + holdout (paling akhir).

    Holdout tidak boleh dipakai untuk memilih strategi/parameter. Pemisahan
    berbasis urutan bar, bukan acak.
    """
    validate_ohlcv(df)
    if not (0.0 < holdout_ratio < 1.0):
        raise ValueError("holdout_ratio harus di antara 0 dan 1 (eksklusif)")
    n = len(df)
    holdout_bars = int(round(n * holdout_ratio))
    holdout_bars = max(min(holdout_bars, n - min_bars), min_bars)
    dev_bars = n - holdout_bars
    if dev_bars < min_bars:
        raise ValueError(
            f"Data terlalu pendek: dev {dev_bars} bar < minimum {min_bars}"
        )
    dev = df.iloc[:dev_bars].reset_index(drop=True)
    holdout = df.iloc[dev_bars:].reset_index(drop=True)
    return HoldoutSplit(dev=dev, holdout=holdout, holdout_ratio=holdout_ratio)


def _buy_hold_pct(frame: pd.DataFrame) -> float:
    if len(frame) < 2:
        return 0.0
    first = float(frame["close"].iloc[0])
    last = float(frame["close"].iloc[-1])
    return (last / first - 1.0) * 100.0 if first > 0 else 0.0


def _resolve_names(names: list[str] | None) -> list[str]:
    selected = list(names) if names else list(available_strategies())
    unknown = [n for n in selected if n not in available_strategies()]
    if unknown:
        raise ValueError(
            f"Strategi tidak dikenal: {unknown}. Pilihan: {sorted(available_strategies())}"
        )
    return selected


@dataclass
class StrategyComparison:
    name: str
    walk_forward: WalkForwardReport

    @property
    def aggregate(self) -> dict[str, Any]:
        return self.walk_forward.aggregate()

    @property
    def test_trades(self) -> int:
        return int(sum(f.test.metrics["num_trades"] for f in self.walk_forward.folds))

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "aggregate": self.aggregate,
            "tests_trades": self.test_trades,
            "walk_forward": self.walk_forward.to_dict(),
        }


@dataclass
class ResearchReport:
    strategies: list[StrategyComparison]
    holdout_split: HoldoutSplit
    dev_buy_hold_pct: float
    holdout_buy_hold_pct: float
    warnings: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "dev_bars": self.holdout_split.dev_bars,
            "holdout_bars": self.holdout_split.holdout_bars,
            "holdout_ratio": self.holdout_split.holdout_ratio,
            "dev_buy_hold_pct": self.dev_buy_hold_pct,
            "holdout_buy_hold_pct": self.holdout_buy_hold_pct,
            "holdout_start_ts": self.holdout_split.holdout_start_ts,
            "holdout_end_ts": self.holdout_split.holdout_end_ts,
            "holdout_hash": self.holdout_split.holdout_hash,
            "strategies": [s.to_dict() for s in self.strategies],
            "warnings": list(self.warnings),
        }

    def summary(self) -> str:
        lines = [
            "=" * 78,
            "STRATEGY RESEARCH (development walk-forward, tanpa final holdout)",
            "=" * 78,
            f"Dev bar     : {self.holdout_split.dev_bars}",
            f"Holdout bar : {self.holdout_split.holdout_bars} "
            "(TIDAK dievaluasi di sini; reserved untuk final test sekali pakai)",
            f"Buy&hold dev: {self.dev_buy_hold_pct:+.2f}%",
            "-" * 78,
            f"{'strategi':<20}{'mean ret%':>11}{'median%':>10}{'positive':>10}"
            f"{'trades':>8}{'DD%':>9}{'PF':>8}",
        ]
        for s in self.strategies:
            agg = s.aggregate
            pf = agg.get("mean_test_profit_factor")
            lines.append(
                f"{s.name:<20}{agg.get('mean_test_return_pct', 0.0):>+11.2f}"
                f"{agg.get('median_test_return_pct', 0.0):>10.2f}"
                f"{agg.get('positive_test_folds', 0)}/{agg.get('num_folds', 0):<9}"
                f"{s.test_trades:>8d}"
                f"{agg.get('mean_test_max_drawdown_pct', 0.0):>9.2f}"
                f"{(pf if pf is not None else float('nan')):>8.2f}"
            )
        if self.warnings:
            lines.append("-" * 78)
            for w in self.warnings:
                lines.append(f"PERINGATAN: {w}")
        lines.append("=" * 78)
        return "\n".join(lines)


def run_strategy_comparison(
    settings: Settings,
    df: pd.DataFrame,
    strategy_names: list[str] | None = None,
    holdout_ratio: float = 0.2,
    wf_cfg: WalkForwardConfig | None = None,
) -> ResearchReport:
    """Bandingkan strategi secara independen pada bagian development saja.

    Final holdout dipisahkan dan tidak dijalankan di sini.
    """
    names = _resolve_names(strategy_names)
    split = split_dev_holdout(df, holdout_ratio=holdout_ratio)

    comparisons: list[StrategyComparison] = []
    warnings: list[str] = []
    for name in names:
        strategy = make_strategy(name, settings.strategy)
        report = run_walk_forward(
            settings, split.dev, strategy=strategy, cfg=wf_cfg
        )
        comparisons.append(StrategyComparison(name=name, walk_forward=report))
        if report.aggregate().get("total_test_trades", 0) == 0:
            warnings.append(f"{name}: 0 trade out-of-sample di seluruh fold dev")

    return ResearchReport(
        strategies=comparisons,
        holdout_split=split,
        dev_buy_hold_pct=_buy_hold_pct(split.dev),
        holdout_buy_hold_pct=_buy_hold_pct(split.holdout),
        warnings=warnings,
    )


@dataclass
class HoldoutEvaluation:
    name: str
    metrics: dict[str, Any]
    buy_hold_pct: float

    def to_dict(self) -> dict[str, Any]:
        keys = (
            "total_return_pct",
            "cagr_pct",
            "max_drawdown_pct",
            "sharpe",
            "sortino",
            "num_trades",
            "win_rate_pct",
            "profit_factor",
            "expectancy_usdt",
            "fees_paid_usdt",
            "turnover",
            "exposure_pct",
        )
        payload = {"name": self.name}
        payload.update({k: self.metrics.get(k) for k in keys})
        payload["buy_hold_pct"] = self.buy_hold_pct
        return payload


@dataclass
class FinalHoldoutReport:
    split: HoldoutSplit
    results: list[HoldoutEvaluation]
    warnings: list[str]
    ledger_path: Path | None = None

    @property
    def holdout_hash(self) -> str:
        return self.split.holdout_hash

    def to_dict(self) -> dict[str, Any]:
        return {
            "bars": self.split.holdout_bars,
            "start_ts": self.split.holdout_start_ts,
            "end_ts": self.split.holdout_end_ts,
            "sha256": self.holdout_hash,
            "results": [r.to_dict() for r in self.results],
            "warnings": list(self.warnings),
        }

    def summary(self) -> str:
        lines = [
            "=" * 78,
            "FINAL OUT-OF-SAMPLE HOLDOUT (sekali pakai untuk evaluasi)",
            "=" * 78,
            f"Bar       : {self.split.holdout_bars}",
            f"Mulai     : {pd.to_datetime(self.split.holdout_start_ts, unit='ms', utc=True)}",
            f"Selesai   : {pd.to_datetime(self.split.holdout_end_ts, unit='ms', utc=True)}",
            f"SHA-256   : {self.holdout_hash[:16]}...",
            "-" * 78,
            f"{'strategi':<20}{'ret%':>10}{'B&H%':>9}{'DD%':>9}{'trades':>8}"
            f"{'PF':>8}{'Sharpe':>9}",
        ]
        for r in self.results:
            m = r.metrics
            lines.append(
                f"{r.name:<20}{m['total_return_pct']:>+10.2f}{r.buy_hold_pct:>+9.2f}"
                f"{m['max_drawdown_pct']:>9.2f}{m['num_trades']:>8d}"
                f"{m['profit_factor']:>8.2f}{m['sharpe']:>9.2f}"
            )
        if self.warnings:
            lines.append("-" * 78)
            for w in self.warnings:
                lines.append(f"PERINGATAN: {w}")
        lines.append("=" * 78)
        return "\n".join(lines)


def load_holdout_ledger(path: str | Path) -> list[dict[str, Any]]:
    path = Path(path)
    if not path.exists():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    return data if isinstance(data, list) else []


def record_holdout_evaluation(
    path: str | Path,
    record: dict[str, Any],
) -> None:
    """Tambahkan record evaluasi holdout secara atomik."""
    path = Path(path)
    records = load_holdout_ledger(path)
    records.append(record)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(records, indent=2, sort_keys=True), encoding="utf-8")
    os.replace(tmp, path)


def run_final_holdout(
    settings: Settings,
    df: pd.DataFrame,
    strategy_names: list[str] | None = None,
    holdout_ratio: float = 0.2,
    ledger_path: str | Path | None = None,
) -> FinalHoldoutReport:
    """Evaluasi strategi pada final holdout SATU KALI.

    Bila hash holdout sudah pernah dicatat di ledger, hasil ini bukan lagi
    out-of-sample murni dan akan diberi peringatan keras.
    """
    names = _resolve_names(strategy_names)
    split = split_dev_holdout(df, holdout_ratio=holdout_ratio)
    holdout = split.holdout
    holdout_hash = split.holdout_hash

    warnings: list[str] = []
    if ledger_path is not None:
        previous = load_holdout_ledger(ledger_path)
        if any(r.get("sha256") == holdout_hash for r in previous):
            warnings.append(
                "Final holdout dengan hash ini SUDAH pernah dievaluasi. "
                "Hasil sekarang tidak lagi out-of-sample murni; buat periode "
                "test baru yang belum pernah dipakai bila ingin klaim OOS."
            )

    results: list[HoldoutEvaluation] = []
    buy_hold = _buy_hold_pct(holdout)
    for name in names:
        strategy: BaseStrategy = make_strategy(name, settings.strategy)
        result = BacktestEngine(settings, strategy=strategy).run(holdout)
        results.append(
            HoldoutEvaluation(name=name, metrics=result.metrics, buy_hold_pct=buy_hold)
        )

    if ledger_path is not None:
        record_holdout_evaluation(
            ledger_path,
            {
                "sha256": holdout_hash,
                "bars": split.holdout_bars,
                "start_ts": split.holdout_start_ts,
                "end_ts": split.holdout_end_ts,
                "holdout_ratio": holdout_ratio,
                "strategies": names,
                "evaluated_at_utc": pd.Timestamp.now(tz="UTC").isoformat(),
            },
        )

    return FinalHoldoutReport(
        split=split,
        results=results,
        warnings=warnings,
        ledger_path=Path(ledger_path) if ledger_path is not None else None,
    )
