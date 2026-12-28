"""Laporan riset Tahap 6: market regime & gross edge discovery (RESEARCH ONLY).

Menggabungkan seluruh modul riset Tahap 6 menjadi satu laporan diagnostik:

1. Verifikasi integritas data & isolasi final holdout.
2. Distribusi & transisi regime (rule-based, causal).
3. Forward return per regime / sinyal / segmen historis (overlap-aware).
4. Signal decay per sinyal strategi (MFE/MAE, persistence, klasifikasi).
5. Gross edge statistics per strategi (expectancy, PF, signifikansi HAC).
6. Cost model & sensitivitas biaya (baseline / 1.5x / 2x).
7. Lima hipotesis regime yang sudah diregistrasi sebelum eksperimen.
8. Perbandingan timeframe 1h/4h/1d.
9. Walk-forward kronologis tanpa leakage.
10. Benchmark (buy-and-hold, cash, matched exposure).

Batasan:
- Hanya memakai development data; final holdout Tahap 4 tidak dipakai.
- Tidak ada tuning parameter, tidak ada ML/RL, dan tidak ada klaim profitable.
- Semua hasil berlabel ``RESEARCH ONLY`` dan tidak valid untuk klaim live.
"""

from __future__ import annotations

import hashlib
import json
import platform
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Sequence

import pandas as pd

from core.config import ResearchConfig, Settings
from core.paths import DATA_DIR, PROJECT_ROOT
from core.timeframes import timeframe_ms
from market_data.resample import resample_ohlcv
from market_data.storage import (
    dataset_hash,
    load_dataset_metadata,
    validate_dataset,
)
from research.cost_model import (
    assumptions_from_settings,
    cost_summary,
    sensitivity_analysis,
)
from research.edge_statistics import (
    DEFAULT_ALPHA,
    DEFAULT_MIN_SAMPLES,
    DEFAULT_N_BOOT,
    DEFAULT_SEED,
    trade_statistics,
)
from research.forward_returns import (
    FORWARD_HORIZONS,
    chronological_segments,
    forward_return_table,
)
from research.market_regime import (
    RegimeConfig,
    add_regime_columns,
    regime_distribution,
    regime_summary,
)
from research.regime_features import FeatureConfig, feature_warmup_bars
from research.regime_research import (
    STATUS_SUPPORTED,
    HypothesisResult,
    RegimeResearchReport,
    add_transition_flags,
    prepare_strategy_run,
    run_regime_research,
)
from research.research_backtest import (
    RESEARCH_LABEL,
    BenchmarkResult,
    benchmark_buy_and_hold,
    benchmark_cash,
    benchmark_matched_exposure,
)
from research.research_walk_forward import ensure_not_holdout
from research.signal_decay import DECAY_HORIZONS, signal_decay_profile
from research.strategy_research import load_holdout_ledger
from research.timeframe_research import (
    DEFAULT_TIMEFRAMES,
    TimeframeResearchReport,
    run_timeframe_research,
    settings_for_timeframe,
)
from research.walk_forward import (
    WalkForwardConfig,
    WalkForwardReport,
    run_walk_forward,
)
from strategies.registry import available_strategies, make_strategy

STAGE6_LABEL = RESEARCH_LABEL
DEFAULT_LEDGER_PATH = DATA_DIR / "final_holdout_ledger.json"

_METRIC_KEYS = (
    "net_return_pct",
    "gross_return_pct",
    "max_drawdown_pct",
    "profit_factor",
    "expectancy_usdt",
    "num_trades",
    "win_rate_pct",
    "exposure_pct",
    "turnover",
    "avg_holding_bars",
    "fees_paid_usdt",
    "slippage_cost_usdt",
    "return_per_exposure_pct",
)

_CODE_MODULES = (
    "research/market_regime.py",
    "research/regime_features.py",
    "research/forward_returns.py",
    "research/signal_decay.py",
    "research/edge_statistics.py",
    "research/cost_model.py",
    "research/regime_research.py",
    "research/walk_forward.py",
    "research/stage6.py",
)


# --------------------------------------------------------------------------- #
# Struktur laporan
# --------------------------------------------------------------------------- #
@dataclass
class Stage6Report:
    timeframe: str
    bars: int
    start_ts: int
    end_ts: int
    audit: dict[str, Any]
    data_integrity: dict[str, Any]
    regime: dict[str, Any]
    forward_returns: dict[str, Any]
    signal_decay: dict[str, Any]
    gross_edge: dict[str, Any]
    cost_sensitivity: dict[str, Any]
    hypotheses: RegimeResearchReport
    timeframes: TimeframeResearchReport | None
    timeframe_extra: dict[str, Any]
    walk_forward: WalkForwardReport | None
    benchmarks: dict[str, Any]
    experiments: list[dict[str, Any]]
    failed_hypotheses: list[dict[str, Any]]
    limitations: list[str]
    remaining_questions: list[str]
    stage7_recommendations: list[str]
    warnings: list[str] = field(default_factory=list)
    label: str = STAGE6_LABEL

    def to_dict(self) -> dict[str, Any]:
        return {
            "label": self.label,
            "timeframe": self.timeframe,
            "bars": self.bars,
            "start_ts": self.start_ts,
            "end_ts": self.end_ts,
            "audit": dict(self.audit),
            "data_integrity": dict(self.data_integrity),
            "regime": dict(self.regime),
            "forward_returns": dict(self.forward_returns),
            "signal_decay": dict(self.signal_decay),
            "gross_edge": dict(self.gross_edge),
            "cost_sensitivity": dict(self.cost_sensitivity),
            "hypotheses": self.hypotheses.to_dict(),
            "timeframes": self.timeframes.to_dict() if self.timeframes else None,
            "timeframe_extra": dict(self.timeframe_extra),
            "walk_forward": self.walk_forward.to_dict() if self.walk_forward else None,
            "benchmarks": dict(self.benchmarks),
            "experiments": [dict(e) for e in self.experiments],
            "failed_hypotheses": [dict(f) for f in self.failed_hypotheses],
            "limitations": list(self.limitations),
            "remaining_questions": list(self.remaining_questions),
            "stage7_recommendations": list(self.stage7_recommendations),
            "warnings": list(self.warnings),
        }

    def summary(self) -> str:
        lines = [
            f"[{self.label}] STAGE 6 DIAGNOSTIC REPORT timeframe={self.timeframe} "
            f"bars={self.bars}",
            "  === Data integrity ===",
            f"   checks passed: {self.data_integrity.get('checks_passed')}; "
            f"holdout hash isolated: {self.data_integrity.get('holdout_isolated')}",
            "  === Regime distribution (valid bars) ===",
        ]
        labels = self.regime.get("distribution", {}).get("labels", {})
        for label, info in labels.items():
            if info.get("bars"):
                lines.append(f"   {label:<24} {info['bars']:>6} bar ({info['pct']:.2f}%)")
        lines.append("  === Hypothesis results (pre-registered) ===")
        for res in self.hypotheses.results:
            lines.append(
                f"   {res.spec.id:<34} {res.status:<20} "
                f"p_adj={res.p_value_adjusted if res.p_value_adjusted is not None else '-'}"
            )
        lines.append("  === Gross edge per strategi ===")
        for name, edge in self.gross_edge.items():
            stats = edge["statistics"]
            costs = self.cost_sensitivity.get(name, {}).get("baseline", {})
            lines.append(
                f"   {name:<18} n={stats['n_trades']:>5} "
                f"gross_exp={stats['expectancy_gross_usdt']} "
                f"net_exp={stats['expectancy_net_usdt']} "
                f"net_ret%={costs['net_return_pct']} "
                f"evidence={stats['evidence']}"
            )
        if self.walk_forward is not None:
            lines.append("  === Walk-forward ===")
            lines.append(self.walk_forward.summary())
        lines.append("  === Stage 7 recommendations ===")
        lines.extend(f"   - {r}" for r in self.stage7_recommendations)
        if self.warnings:
            lines.append("  Warnings:")
            lines.extend(f"   - {w}" for w in self.warnings)
        return "\n".join(lines)


# --------------------------------------------------------------------------- #
# Helper
# --------------------------------------------------------------------------- #
def _resolve_names(names: Sequence[str] | None) -> list[str]:
    available = available_strategies()
    resolved = [str(n).strip() for n in (names or []) if str(n).strip()]
    if not resolved:
        resolved = [n for n in available if n != "buy_hold"]
    unknown = [n for n in resolved if n not in available]
    if unknown:
        raise ValueError(f"Strategi tidak dikenal: {unknown}")
    return resolved


def _code_version() -> dict[str, Any]:
    out: dict[str, Any] = {
        "vcs": "no VCS (workspace tanpa .git)",
        "python": platform.python_version(),
        "modules_sha256": {},
    }
    for rel in _CODE_MODULES:
        path = PROJECT_ROOT / rel
        if path.exists():
            out["modules_sha256"][rel] = hashlib.sha256(path.read_bytes()).hexdigest()
    return out


def _pick(metrics: dict[str, Any]) -> dict[str, Any]:
    return {k: metrics.get(k) for k in _METRIC_KEYS if k in metrics}


def _experiment(
    exp_id: str,
    hypothesis: str,
    *,
    dataset: dict[str, Any],
    config: dict[str, Any],
    assumptions: dict[str, Any] | None,
    seed: int | None,
    code_version: dict[str, Any],
    results: dict[str, Any],
) -> dict[str, Any]:
    return {
        "id": exp_id,
        "label": STAGE6_LABEL,
        "hypothesis": hypothesis,
        "dataset": dict(dataset),
        "config": dict(config),
        "execution_assumptions": dict(assumptions or {}),
        "seed": seed,
        "code_version": code_version,
        "results": results,
    }


def _dataset_info(dev_df: pd.DataFrame, timeframe: str, source: str) -> dict[str, Any]:
    return {
        "source": source,
        "timeframe": timeframe,
        "bars": int(len(dev_df)),
        "start_ts": int(dev_df["timestamp"].iloc[0]) if len(dev_df) else 0,
        "end_ts": int(dev_df["timestamp"].iloc[-1]) if len(dev_df) else 0,
        "sha256": dataset_hash(dev_df) if len(dev_df) else None,
    }


# --------------------------------------------------------------------------- #
# Audit & integritas data
# --------------------------------------------------------------------------- #
def _repository_audit() -> dict[str, Any]:
    return {
        "label": STAGE6_LABEL,
        "files_inspected": [
            "main.py",
            "core/config.py",
            "core/paths.py",
            "core/timeframes.py",
            "market_data/storage.py",
            "market_data/resample.py",
            "backtest/engine.py",
            "backtest/metrics.py",
            "execution/broker.py",
            "risk/manager.py",
            "strategies/*.py",
            "research/strategy_research.py",
            "research/research_backtest.py",
            "research/research_walk_forward.py",
            "research/edge_isolation.py",
            "research/timeframe_research.py",
            "research/stage5.py",
            "tests/*.py",
            "data/stage5_diagnostic_report.json",
        ],
        "reuse_decisions": [
            "ResearchBacktestEngine & broker fills dipakai ulang tanpa perubahan.",
            "Resample 1h->4h/1d memakai market_data.resample (bucket parsial dibuang).",
            "Cost assumptions memakai fee 0.001/sisi & slippage 0.0005/sisi dari settings.",
            "Walk-forward memakai research/walk_forward.py dengan purge=max_holding_bars.",
        ],
        "lookahead_risks_reviewed": [
            "Sinyal close t -> eksekusi open t+1 (dipertahankan).",
            "Fitur regime hanya rolling historis; warm-up dibuang (187 bar untuk konfigurasi ini).",
            "Forward return memakai next_open (default) sehingga tidak memakai close t untuk entry.",
            "Regime trade dipetakan ke bar keputusan t = entry bar - 1.",
            "Overlapping forward returns ditangani block bootstrap + HAC (Newey-West).",
        ],
        "known_test_gaps": [
            "Tidak ada test kausalitas data pasar nyata di luar dataset sintetis.",
            "Tidak ada test eksekusi live (live memang disabled).",
        ],
        "production_files_modified": [],
        "production_behavior_changed": False,
    }


def _data_integrity(
    dev_df: pd.DataFrame, timeframe: str, ledger_path: str | Path | None
) -> dict[str, Any]:
    meta_path = DATA_DIR / "ohlcv_BTCUSDT_1h.csv.meta.json"
    meta = load_dataset_metadata(DATA_DIR / "ohlcv_BTCUSDT_1h.csv") or {}
    dev_hash = dataset_hash(dev_df) if len(dev_df) else None
    validation = validate_dataset(dev_df, timeframe_ms(timeframe)) if len(dev_df) else {}

    path = Path(ledger_path) if ledger_path else DEFAULT_LEDGER_PATH
    records = load_holdout_ledger(path) if path.exists() else []
    holdout_hashes = {str(r.get("sha256")) for r in records if r.get("sha256")}
    holdout_starts = [
        int(r["start_ts"]) for r in records if r.get("start_ts") is not None
    ]
    holdout_bars = int(sum(int(r.get("bars", 0)) for r in records))

    dev_start = int(dev_df["timestamp"].iloc[0]) if len(dev_df) else 0
    dev_end = int(dev_df["timestamp"].iloc[-1]) if len(dev_df) else 0
    checks = {
        "dev_hash_not_in_holdout_ledger": bool(dev_hash) and dev_hash not in holdout_hashes,
        "dev_end_before_holdout_start": (
            not holdout_starts or dev_end < min(holdout_starts)
        ),
        "no_duplicate_timestamps": int(validation.get("duplicates", 0)) == 0,
        "timestamps_monotonic": int(validation.get("non_monotonic", 0)) == 0,
        "no_invalid_ohlcv": int(validation.get("invalid_ohlcv", 0)) == 0,
        "bars_match_meta_dev_plus_holdout": (
            not meta.get("bars")
            or int(meta["bars"]) == int(len(dev_df)) + holdout_bars
        ),
    }
    return {
        "label": STAGE6_LABEL,
        "dataset_file": str(meta_path),
        "dataset_metadata_sha256": meta.get("sha256"),
        "dataset_metadata_bars": meta.get("bars"),
        "dev_bars": int(len(dev_df)),
        "dev_start_ts": dev_start,
        "dev_end_ts": dev_end,
        "dev_sha256": dev_hash,
        "dev_validation": validation,
        "holdout_records": [
            {
                "bars": r.get("bars"),
                "start_ts": r.get("start_ts"),
                "end_ts": r.get("end_ts"),
                "sha256": r.get("sha256"),
            }
            for r in records
        ],
        "holdout_bars": holdout_bars,
        "holdout_hashes": sorted(holdout_hashes),
        "holdout_data_read": False,
        "checks": checks,
        "checks_passed": bool(all(checks.values())),
        "holdout_isolated": bool(checks["dev_hash_not_in_holdout_ledger"]),
    }


# --------------------------------------------------------------------------- #
# Forward return & signal decay
# --------------------------------------------------------------------------- #
def _forward_return_block(
    labeled: pd.DataFrame,
    signal_frames: dict[str, pd.DataFrame],
    *,
    n_boot: int,
    alpha: float,
    seed: int,
    min_samples: int,
) -> dict[str, Any]:
    horizons = tuple(FORWARD_HORIZONS)
    seg = chronological_segments(len(labeled), 5)
    segmented = labeled.copy()
    segmented["history_segment"] = [f"seg_{int(i) + 1}" for i in seg]

    by_signal: dict[str, Any] = {}
    for name, frame in signal_frames.items():
        mask = frame.get("entry_signal")
        if mask is None:
            continue
        by_signal[name] = forward_return_table(
            labeled,
            horizons,
            group_cols=(),
            mask=mask,
            n_boot=n_boot,
            alpha=alpha,
            seed=seed,
            min_samples=min_samples,
        )
    return {
        "horizons": list(horizons),
        "base": "next_open",
        "overall": forward_return_table(
            labeled,
            horizons,
            group_cols=(),
            n_boot=n_boot,
            alpha=alpha,
            seed=seed,
            min_samples=min_samples,
        ),
        "by_regime": forward_return_table(
            labeled,
            horizons,
            group_cols=("regime_label",),
            n_boot=n_boot,
            alpha=alpha,
            seed=seed,
            min_samples=min_samples,
        ),
        "by_trend_direction": forward_return_table(
            labeled,
            horizons,
            group_cols=("trend_direction",),
            n_boot=n_boot,
            alpha=alpha,
            seed=seed,
            min_samples=min_samples,
        ),
        "by_history_segment": forward_return_table(
            segmented,
            horizons,
            group_cols=("history_segment",),
            n_boot=n_boot,
            alpha=alpha,
            seed=seed,
            min_samples=min_samples,
        ),
        "by_signal": by_signal,
    }


def _signal_decay_block(
    signal_frames: dict[str, pd.DataFrame],
    *,
    n_boot: int,
    seed: int,
    min_samples: int,
) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for name, frame in signal_frames.items():
        try:
            profile = signal_decay_profile(
                frame,
                "entry_signal",
                DECAY_HORIZONS,
                regime_col="regime_label",
                n_boot=n_boot,
                seed=seed,
                min_samples=min_samples,
                per_regime=True,
            )
        except Exception as exc:  # pragma: no cover - diagnostic context only
            out[name] = {"error": str(exc)}
            continue
        out[name] = profile.get("entry_signal", {})
    return out


# --------------------------------------------------------------------------- #
# Gross edge & biaya
# --------------------------------------------------------------------------- #
def _edge_and_cost_block(
    runs: dict[str, Any],
    settings: Settings,
    dev_df: pd.DataFrame,
    timeframe: str,
    *,
    n_boot: int,
    seed: int,
    min_samples: int,
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    assumptions = assumptions_from_settings(settings)
    initial_cash = float(settings.research.initial_cash)
    buy_hold = benchmark_buy_and_hold(dev_df, settings, timeframe)
    cash = benchmark_cash(dev_df, settings, timeframe)

    gross_edge: dict[str, Any] = {}
    costs_block: dict[str, Any] = {}
    matched: dict[str, Any] = {}
    for name, run in runs.items():
        exposure = float(run.metrics.get("exposure_pct", 0.0) or 0.0)
        stats = trade_statistics(
            run.trades,
            pnl_col="net_pnl",
            return_col="return_pct",
            gross_col="true_gross_pnl_usdt",
            n_boot=n_boot,
            seed=seed,
            min_samples=min_samples,
        )
        costs = cost_summary(
            run.trades,
            initial_cash=initial_cash,
            exposure_pct=exposure,
            assumptions=assumptions,
        )
        sensitivity = sensitivity_analysis(
            run.trades,
            initial_cash=initial_cash,
            exposure_pct=exposure,
            assumptions=assumptions,
        )
        gross_edge[name] = {
            "statistics": stats,
            "metrics": _pick(run.metrics),
            "buy_hold_pct": float(run.buy_hold_pct),
        }
        costs_block[name] = {"baseline": costs, "sensitivity": sensitivity}

        frac = min(1.0, max(0.0, exposure / 100.0))
        if frac > 0:
            bench: BenchmarkResult = benchmark_matched_exposure(
                dev_df, settings, frac, timeframe
            )
            matched[name] = {
                "exposure_fraction": frac,
                "net_return_pct": float(bench.metrics["net_return_pct"]),
                "metrics": _pick(bench.metrics),
            }
        else:
            matched[name] = {"exposure_fraction": 0.0, "net_return_pct": None}

    benchmarks = {
        "buy_and_hold": {
            "net_return_pct": float(buy_hold.metrics["net_return_pct"]),
            "metrics": _pick(buy_hold.metrics),
        },
        "cash": {
            "net_return_pct": float(cash.metrics["net_return_pct"]),
            "metrics": _pick(cash.metrics),
        },
        "matched_exposure": matched,
        "evaluation_period_consistent": True,
        "execution_assumptions": {
            "fee_pct_per_side": assumptions.fee_pct,
            "slippage_pct_per_side": assumptions.slippage_pct,
            "round_trip_pct": assumptions.round_trip_pct,
        },
    }
    return gross_edge, costs_block, benchmarks


# --------------------------------------------------------------------------- #
# Timeframe
# --------------------------------------------------------------------------- #
def _timeframe_extra(
    dev_df: pd.DataFrame,
    settings: Settings,
    timeframes: Sequence[str],
    *,
    n_boot: int,
    alpha: float,
    seed: int,
    min_samples: int,
) -> tuple[dict[str, Any], list[str]]:
    source = settings.market.timeframe
    extra: dict[str, Any] = {}
    warnings: list[str] = []
    for tf in timeframes:
        frame = dev_df if tf == source else resample_ohlcv(dev_df, tf, source)
        tf_settings = settings_for_timeframe(settings, tf, source)
        try:
            labeled = add_regime_columns(frame, tf_settings.strategy, timeframe=tf)
            extra[tf] = {
                "bars": int(len(frame)),
                "warmup_bars": int(feature_warmup_bars(tf_settings.strategy)),
                "regime": regime_distribution(labeled),
                "forward_returns": forward_return_table(
                    labeled,
                    (1, 6, 24, 72),
                    group_cols=(),
                    require_regime_valid=False,
                    n_boot=n_boot,
                    alpha=alpha,
                    seed=seed,
                    min_samples=min_samples,
                ),
            }
        except Exception as exc:  # pragma: no cover - diagnostic context only
            warnings.append(f"Analisis regime timeframe {tf} dilewati: {exc}")
            extra[tf] = {"bars": int(len(frame)), "error": str(exc)}
    return extra, warnings


# --------------------------------------------------------------------------- #
# Kesimpulan
# --------------------------------------------------------------------------- #
def _failed_hypotheses(results: list[HypothesisResult]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for res in results:
        if res.status == STATUS_SUPPORTED:
            continue
        out.append(
            {
                "id": res.spec.id,
                "title": res.spec.title,
                "status": res.status,
                "explanation": res.explanation,
                "sample": dict(res.sample),
                "p_value": res.p_value,
                "p_value_adjusted": res.p_value_adjusted,
            }
        )
    return out


def _limitations(
    integrity: dict[str, Any], regime: dict[str, Any], labels_valid: int
) -> list[str]:
    items = [
        "Seluruh hasil berasal dari development data tunggal (satu aset, satu periode); "
        "tidak ada validasi out-of-sample di luar walk-forward kronologis.",
        "Forward return overlapping dikoreksi dengan block bootstrap & HAC, tetapi "
        "observasi tetap tidak sepenuhnya independen.",
        "Koreksi multiple testing dilakukan per modul (BH); koreksi gabungan lintas "
        "modul tidak diterapkan sehingga p-value antar bagian tidak sebanding langsung.",
        "Ambang regime ditetapkan a priori dan tidak dioptimasi; ambang lain dapat "
        "mengubah klasifikasi dan hasil per regime.",
        "Asumsi biaya konstan (fee 0.10%/sisi, slippage 0.05%/sisi); dampak likuiditas "
        "nyata hanya didekati lewat sensitivitas 1.5x/2x.",
        "Timeframe 4h/1d dibentuk lewat resampling 1h (bucket parsial dibuang) sehingga "
        "jumlah observasi lebih sedikit dan batas bar tidak identik dengan data native.",
        "Win rate dilaporkan tetapi tidak dipakai sebagai dasar kesimpulan.",
        "Gross return sebelum fee/slippage bukan return yang dapat direalisasikan.",
        "Final holdout Tahap 4 tetap tersegel dan tidak dipakai untuk memilih apa pun.",
    ]
    if not integrity.get("checks_passed"):
        items.append("Verifikasi integritas data tidak sepenuhnya lulus; lihat checks.")
    gaps = integrity.get("dev_validation", {}).get("gaps")
    if gaps:
        items.append(f"Dev data memiliki {gaps} gap; gap tidak diinterpolasi.")
    items.append(
        f"Bar valid untuk analisis regime: {labels_valid} dari {regime.get('distribution', {}).get('total_bars', 0)}."
    )
    return items


def _remaining_questions() -> list[str]:
    return [
        "Apakah ambang regime yang sama tetap menghasilkan klasifikasi serupa pada "
        "periode baru yang belum dipakai?",
        "Apakah gross edge (bila ada) bertahan setelah biaya 2x dan pada pasar bear panjang?",
        "Apakah transisi regime memiliki nilai prediktif out-of-sample, bukan hanya in-sample?",
        "Apakah horizon holding optimal stabil antar fold walk-forward?",
        "Apakah edge muncul pada aset lain atau hanya artefak periode BTC ini?",
        "Apakah filter likuiditas/volatilitas (tanpa future info) memperbaiki net expectancy?",
    ]


def _recommendations(
    results: list[HypothesisResult],
    walk_forward: WalkForwardReport | None,
    gross_edge: dict[str, Any],
    cost_block: dict[str, Any],
) -> list[str]:
    supported = [r.spec.id for r in results if r.status == STATUS_SUPPORTED]
    positive_net = [
        name
        for name, data in cost_block.items()
        if (data["baseline"].get("net_return_pct") or 0.0) > 0
    ]
    positive_gross = [
        name
        for name, data in gross_edge.items()
        if bool(cost_block.get(name, {}).get("baseline", {}).get("gross_edge_positive"))
    ]
    consistent = []
    if walk_forward is not None:
        consistent = [
            r.strategy
            for r in walk_forward.results
            if r.aggregate()["verdict"] == "consistently_positive"
        ]

    recs: list[str] = []
    if not supported and not positive_net:
        recs.append(
            "Tidak ada hipotesis regime yang didukung dan tidak ada strategi dengan net "
            "return positif setelah biaya. Hentikan penambahan kompleksitas strategi; "
            "fokus pada validasi data, model eksekusi, dan desain edge yang berbeda."
        )
    elif supported:
        recs.append(
            f"Hipotesis yang didukung: {', '.join(supported)}. Ini masih in-sample; "
            "wajib dikonfirmasi pada periode baru yang belum dipakai sebelum klaim apa pun."
        )
    if positive_gross and not positive_net:
        recs.append(
            "Ada gross edge positif tetapi habis oleh biaya. Jangan naikkan frekuensi; "
            "uji holding lebih panjang dan biaya 2x sebelum mempertimbangkan implementasi."
        )
    if consistent:
        recs.append(
            f"Walk-forward konsisten positif: {', '.join(consistent)}. Tetap RESEARCH ONLY; "
            "perlu confirmation period independen dan pengujian biaya lebih ketat."
        )
    else:
        recs.append(
            "Tidak ada strategi dengan walk-forward yang konsisten positif; bukti edge "
            "out-of-sample belum ada."
        )
    recs.append(
        "Stage 7 sebaiknya fokus pada: (a) confirmation period independen, (b) analisis "
        "biaya/likuiditas lebih realistis, (c) uji robustness ambang regime, tanpa ML/RL "
        "dan tanpa menaikkan risiko produksi. Live tetap disabled."
    )
    recs.append(
        "Final holdout Tahap 4 tetap tersegel; jangan dipakai sampai ada hipotesis yang "
        "lolos confirmation period dan disetujui untuk evaluasi sekali pakai."
    )
    return recs


# --------------------------------------------------------------------------- #
# Orkestrasi utama
# --------------------------------------------------------------------------- #
def run_stage6(
    settings: Settings,
    dev_df: pd.DataFrame,
    strategy_names: Sequence[str] | None = None,
    timeframes: Sequence[str] = DEFAULT_TIMEFRAMES,
    n_folds: int = 5,
    *,
    research_config: ResearchConfig | None = None,
    feature_config: FeatureConfig | None = None,
    regime_config: RegimeConfig | None = None,
    ledger_path: str | Path | None = None,
    holding_buckets: int = 3,
    n_boot: int = DEFAULT_N_BOOT,
    alpha: float = DEFAULT_ALPHA,
    seed: int = DEFAULT_SEED,
    min_samples: int = DEFAULT_MIN_SAMPLES,
    include_timeframes: bool = True,
    include_walk_forward: bool = True,
) -> Stage6Report:
    """Bangun laporan riset Tahap 6 dari development data (RESEARCH ONLY)."""
    if settings.runtime.live_trading_enabled:
        raise ValueError("Stage 6 research tidak boleh dijalankan dengan live trading aktif")
    ensure_not_holdout(dev_df, ledger_path)
    if len(dev_df) == 0:
        raise ValueError("development data kosong")

    timeframe = settings.market.timeframe
    dev_df = dev_df.reset_index(drop=True)
    names = _resolve_names(strategy_names)
    assumptions = assumptions_from_settings(settings)
    code_version = _code_version()
    dataset = _dataset_info(dev_df, timeframe, "development (holdout tersegel)")
    execution = {
        "fee_pct_per_side": assumptions.fee_pct,
        "slippage_pct_per_side": assumptions.slippage_pct,
        "round_trip_pct": assumptions.round_trip_pct,
        "initial_cash": float(settings.research.initial_cash),
        "sizing_mode": settings.research.sizing_mode,
        "entry_timing": "signal close t -> fill open t+1",
        "max_holding_bars": int(settings.backtest.max_holding_bars),
    }

    audit = _repository_audit()
    integrity = _data_integrity(dev_df, timeframe, ledger_path)

    labeled = add_regime_columns(
        dev_df,
        settings.strategy,
        timeframe=timeframe,
        features=feature_config,
        regime=regime_config,
    )
    labeled = add_transition_flags(labeled)
    regime = regime_summary(labeled)
    valid_labels = int(regime["distribution"]["valid_bars"])

    runs = {
        name: prepare_strategy_run(
            settings,
            labeled,
            name,
            timeframe=timeframe,
            research_config=research_config,
            assumptions=assumptions,
            n_boot=n_boot,
            seed=seed,
            min_samples=min_samples,
        )
        for name in names
    }

    signal_frames: dict[str, pd.DataFrame] = {}
    for name in names:
        signal_frames[name] = make_strategy(name, settings.strategy).generate_signals(
            labeled
        )

    forward = _forward_return_block(
        labeled,
        signal_frames,
        n_boot=n_boot,
        alpha=alpha,
        seed=seed,
        min_samples=min_samples,
    )
    decay = _signal_decay_block(
        signal_frames, n_boot=n_boot, seed=seed, min_samples=min_samples
    )
    gross_edge, cost_block, benchmarks = _edge_and_cost_block(
        runs,
        settings,
        dev_df,
        timeframe,
        n_boot=n_boot,
        seed=seed,
        min_samples=min_samples,
    )

    hypotheses = run_regime_research(
        settings,
        dev_df,
        strategy_names=names,
        timeframe=timeframe,
        research_config=research_config,
        feature_config=feature_config,
        regime_config=regime_config,
        n_boot=n_boot,
        alpha=alpha,
        seed=seed,
        min_samples=min_samples,
        ledger_path=ledger_path,
        holding_buckets=holding_buckets,
    )

    tf_report: TimeframeResearchReport | None = None
    tf_extra: dict[str, Any] = {}
    extra_warnings: list[str] = []
    if include_timeframes:
        tf_report = run_timeframe_research(
            settings,
            dev_df,
            strategy_names=names,
            timeframes=tuple(timeframes),
            n_segments=4,
            research_config=research_config,
        )
        tf_extra, extra_warnings = _timeframe_extra(
            dev_df,
            settings,
            tuple(timeframes),
            n_boot=n_boot,
            alpha=alpha,
            seed=seed,
            min_samples=min_samples,
        )

    wf_report: WalkForwardReport | None = None
    if include_walk_forward:
        wf_report = run_walk_forward(
            settings,
            dev_df,
            strategy_names=names,
            timeframe=timeframe,
            config=WalkForwardConfig(n_folds=n_folds, mode="expanding"),
            research_config=research_config,
            ledger_path=ledger_path,
            n_boot=n_boot,
            alpha=alpha,
            seed=seed,
            min_samples=min_samples,
        )

    experiments: list[dict[str, Any]] = []
    base_config = {
        "timeframe": timeframe,
        "strategies": names,
        **execution,
        "n_boot": n_boot,
        "alpha": alpha,
        "seed": seed,
        "min_samples": min_samples,
    }
    experiments.append(
        _experiment(
            "S6-REGIME",
            "Klasifikasi regime deterministik tanpa look-ahead",
            dataset=dataset,
            config={
                **base_config,
                "regime_config": regime_config.__dict__
                if regime_config
                else RegimeConfig().__dict__,
                "feature_config": feature_config.__dict__
                if feature_config
                else FeatureConfig().__dict__,
                "feature_warmup_bars": int(
                    feature_warmup_bars(settings.strategy, feature_config)
                ),
            },
            assumptions=execution,
            seed=seed,
            code_version=code_version,
            results={"distribution": regime["distribution"], "run_lengths": regime["run_lengths"]},
        )
    )
    experiments.append(
        _experiment(
            "S6-FORWARD",
            "Forward return per regime/sinyal/segmen (overlap-aware)",
            dataset=dataset,
            config={**base_config, "horizons": list(FORWARD_HORIZONS), "base": "next_open"},
            assumptions=execution,
            seed=seed,
            code_version=code_version,
            results={"overall": forward["overall"]},
        )
    )
    for name in names:
        experiments.append(
            _experiment(
                f"S6-DECAY-{name}",
                "Signal decay & MFE/MAE per horizon",
                dataset=dataset,
                config={**base_config, "signal": "entry_signal", "horizons": list(DECAY_HORIZONS)},
                assumptions=execution,
                seed=seed,
                code_version=code_version,
                results={
                    "classification": decay.get(name, {}).get("classification"),
                    "explanation": decay.get(name, {}).get("explanation"),
                    "n_events": decay.get(name, {}).get("n_events"),
                },
            )
        )
        experiments.append(
            _experiment(
                f"S6-EDGE-{name}",
                "Gross/net edge statistics per strategi",
                dataset=dataset,
                config=dict(base_config),
                assumptions=execution,
                seed=seed,
                code_version=code_version,
                results=gross_edge[name]["statistics"],
            )
        )
        experiments.append(
            _experiment(
                f"S6-COST-{name}",
                "Cost model & sensitivitas baseline/1.5x/2x",
                dataset=dataset,
                config=dict(base_config),
                assumptions=execution,
                seed=seed,
                code_version=code_version,
                results=cost_block[name],
            )
        )
    for res in hypotheses.results:
        experiments.append(
            _experiment(
                f"S6-HYP-{res.spec.id}",
                res.spec.statement,
                dataset=dataset,
                config={**base_config, "hypothesis": res.spec.to_dict()},
                assumptions=execution,
                seed=seed,
                code_version=code_version,
                results={"status": res.status, "p_value": res.p_value,
                         "p_value_adjusted": res.p_value_adjusted,
                         "metrics": res.metrics},
            )
        )
    if tf_report is not None:
        for tf in timeframes:
            experiments.append(
                _experiment(
                    f"S6-TF-{tf}",
                    "Perbandingan timeframe (gross/net, turnover, biaya, stabilitas)",
                    dataset=dataset,
                    config={**base_config, "timeframe_target": tf},
                    assumptions=execution,
                    seed=seed,
                    code_version=code_version,
                    results={"rows": [r.to_dict() for r in tf_report.rows if r.timeframe == tf],
                             "regime": tf_extra.get(tf, {})},
                )
            )
    if wf_report is not None:
        experiments.append(
            _experiment(
                "S6-WALKFORWARD",
                "Walk-forward kronologis dengan purge otomatis",
                dataset=dataset,
                config={**base_config, "walk_forward": dict(wf_report.config)},
                assumptions=execution,
                seed=seed,
                code_version=code_version,
                results={r.strategy: r.aggregate() for r in wf_report.results},
            )
        )
    experiments.append(
        _experiment(
            "S6-BENCHMARK",
            "Benchmark B&H, cash, matched exposure",
            dataset=dataset,
            config=dict(base_config),
            assumptions=execution,
            seed=seed,
            code_version=code_version,
            results=benchmarks,
        )
    )

    failed = _failed_hypotheses(hypotheses.results)
    limitations = _limitations(integrity, regime, valid_labels)
    questions = _remaining_questions()
    recommendations = _recommendations(
        hypotheses.results, wf_report, gross_edge, cost_block
    )

    warnings = [
        "RESEARCH ONLY: hasil tidak valid untuk klaim keamanan atau profit live.",
        "Final holdout Tahap 4 tidak dipakai; seluruh angka berasal dari dev data.",
        f"Bar valid regime: {valid_labels} (warm-up/gap dibuang).",
    ]
    warnings.extend(extra_warnings)
    if not integrity.get("checks_passed"):
        warnings.append("PERINGATAN: verifikasi integritas data tidak sepenuhnya lulus.")
    if not decay:
        warnings.append("Signal decay tidak menghasilkan profil untuk sinyal apa pun.")

    return Stage6Report(
        timeframe=timeframe,
        bars=int(len(dev_df)),
        start_ts=dataset["start_ts"],
        end_ts=dataset["end_ts"],
        audit=audit,
        data_integrity=integrity,
        regime=regime,
        forward_returns=forward,
        signal_decay=decay,
        gross_edge=gross_edge,
        cost_sensitivity=cost_block,
        hypotheses=hypotheses,
        timeframes=tf_report,
        timeframe_extra=tf_extra,
        walk_forward=wf_report,
        benchmarks=benchmarks,
        experiments=experiments,
        failed_hypotheses=failed,
        limitations=limitations,
        remaining_questions=questions,
        stage7_recommendations=recommendations,
        warnings=warnings,
    )


# --------------------------------------------------------------------------- #
# Markdown report (16 bagian)
# --------------------------------------------------------------------------- #
def _fmt(value: Any, digits: int = 2) -> str:
    if value is None:
        return "-"
    try:
        return f"{float(value):.{digits}f}"
    except (TypeError, ValueError):
        return str(value)


def _table(headers: Sequence[str], rows: Sequence[Sequence[Any]]) -> str:
    lines = ["| " + " | ".join(headers) + " |", "|" + "|".join(["---"] * len(headers)) + "|"]
    for row in rows:
        lines.append("| " + " | ".join(str(cell) for cell in row) + " |")
    return "\n".join(lines)


def render_markdown(report: Stage6Report) -> str:
    """Render laporan riset 16 bagian dalam Markdown."""
    data = report.to_dict()
    lines: list[str] = [
        "# STAGE 6 — MARKET REGIME & GROSS EDGE DISCOVERY",
        "",
        "**RESEARCH ONLY — NOT VALIDATED FOR LIVE TRADING**",
        "",
        f"- Timeframe: `{report.timeframe}`",
        f"- Dev bars: {report.bars}",
        f"- Periode: {report.start_ts} -> {report.end_ts} (epoch ms)",
        f"- Dev sha256: `{data['data_integrity'].get('dev_sha256')}`",
        "",
        "## 1. Audit repositori",
        "",
    ]
    audit = report.audit
    lines.append(f"- Production files dimodifikasi: `{audit['production_files_modified']}`")
    lines.append(f"- Perilaku produksi berubah: `{audit['production_behavior_changed']}`")
    lines.append("")
    lines.append("**File diperiksa:**")
    lines.extend(f"- `{f}`" for f in audit["files_inspected"])
    lines.append("")
    lines.append("**Risiko look-ahead yang ditinjau:**")
    lines.extend(f"- {item}" for item in audit["lookahead_risks_reviewed"])
    lines.append("")
    lines.append("## 2. Verifikasi integritas data & isolasi holdout")
    lines.append("")
    integ = report.data_integrity
    lines.append(
        _table(
            ["check", "hasil"],
            [[k, "PASS" if v else "FAIL"] for k, v in integ["checks"].items()],
        )
    )
    lines.append("")
    lines.append(f"- Holdout dibaca: `{integ['holdout_data_read']}`")
    lines.append(f"- Holdout bars (dari ledger): {integ['holdout_bars']}")
    lines.append(f"- Holdout sha256: `{', '.join(integ['holdout_hashes']) or '-'}`")
    lines.append(f"- Checks passed: `{integ['checks_passed']}`")
    lines.append("")
    lines.append("## 3. Distribusi regime")
    lines.append("")
    dist = report.regime["distribution"]
    lines.append(
        f"Total {dist['total_bars']} bar; valid {dist['valid_bars']}; "
        f"warm-up {dist['warmup_bars']} ({dist['warmup_pct']}%)."
    )
    lines.append("")
    lines.append(
        _table(
            ["regime_label", "bars", "pct"],
            [
                [label, info["bars"], _fmt(info["pct"], 4)]
                for label, info in dist["labels"].items()
                if info["bars"]
            ],
        )
    )
    lines.append("")
    lines.append("**Flag (tidak saling eksklusif):**")
    lines.append("")
    lines.append(
        _table(
            ["flag", "bars", "pct"],
            [[k, v["bars"], _fmt(v["pct"], 4)] for k, v in dist["flags"].items()],
        )
    )
    lines.append("")
    lines.append("## 4. Statistik transisi regime")
    lines.append("")
    runs = report.regime["run_lengths"]
    lines.append(
        _table(
            ["regime_label", "runs", "mean_bars", "median_bars", "max_bars"],
            [
                [label, v["runs"], _fmt(v["mean_bars"], 2), _fmt(v["median_bars"], 2), v["max_bars"]]
                for label, v in runs.items()
            ],
        )
    )
    lines.append("")
    trans = report.regime["transitions"]
    lines.append(f"Jumlah transisi antar regime valid: {trans['n_transitions']}.")
    lines.append("")
    lines.append("## 5. Forward return")
    lines.append("")
    overall = report.forward_returns["overall"]
    lines.append("**Seluruh bar valid (next_open):**")
    lines.append("")
    lines.append(
        _table(
            ["horizon", "n", "mean%", "median%", "pct_pos", "ci_low", "ci_high", "evidence"],
            [
                [
                    row["horizon"],
                    row["n"],
                    _fmt(row["mean"], 4),
                    _fmt(row["median"], 4),
                    _fmt(row["pct_positive"], 2),
                    _fmt(row["ci_low"], 4),
                    _fmt(row["ci_high"], 4),
                    row["evidence"],
                ]
                for row in overall
            ],
        )
    )
    lines.append("")
    lines.append("**Per regime (horizon 24 & 72):**")
    lines.append("")
    chosen = [row for row in report.forward_returns["by_regime"] if row["horizon"] in (24, 72)]
    lines.append(
        _table(
            ["regime", "h", "n", "mean%", "ci_low", "ci_high", "evidence"],
            [
                [
                    row["group"].get("regime_label"),
                    row["horizon"],
                    row["n"],
                    _fmt(row["mean"], 4),
                    _fmt(row["ci_low"], 4),
                    _fmt(row["ci_high"], 4),
                    row["evidence"],
                ]
                for row in chosen
            ],
        )
    )
    lines.append("")
    lines.append("## 6. Signal decay")
    lines.append("")
    lines.append(
        _table(
            ["strategy", "n_events", "classification", "best_h", "explanation"],
            [
                [
                    name,
                    prof.get("n_events"),
                    prof.get("classification"),
                    prof.get("best_horizon"),
                    prof.get("explanation"),
                ]
                for name, prof in report.signal_decay.items()
            ],
        )
    )
    lines.append("")
    lines.append("## 7. Gross edge statistics")
    lines.append("")
    lines.append(
        _table(
            ["strategy", "n", "win%", "PF_net", "exp_gross", "exp_net", "ci_low", "ci_high", "evidence"],
            [
                [
                    name,
                    data["statistics"]["n_trades"],
                    _fmt(data["statistics"]["win_rate_pct"], 2),
                    _fmt(data["statistics"]["profit_factor_net"], 3),
                    _fmt(data["statistics"]["expectancy_gross_usdt"], 5),
                    _fmt(data["statistics"]["expectancy_net_usdt"], 5),
                    _fmt(data["statistics"]["distribution_net_pnl"].get("ci_low"), 5),
                    _fmt(data["statistics"]["distribution_net_pnl"].get("ci_high"), 5),
                    data["statistics"]["evidence"],
                ]
                for name, data in report.gross_edge.items()
            ],
        )
    )
    lines.append("")
    lines.append("## 8. Sensitivitas biaya")
    lines.append("")
    rows = []
    for name, block in report.cost_sensitivity.items():
        base = block["baseline"]
        sens = block["sensitivity"]
        worst = max(sens, key=lambda r: r["fee_multiplier"] * r["slippage_multiplier"])
        rows.append(
            [
                name,
                _fmt(base.get("gross_return_pct"), 4),
                _fmt(base.get("net_return_pct"), 4),
                _fmt(base.get("cost_to_gross_edge"), 3),
                _fmt(worst.get("net_return_pct"), 4),
            ]
        )
    lines.append(
        _table(
            ["strategy", "gross%", "net%", "cost/gross", "net% (2x biaya)"],
            rows,
        )
    )
    lines.append("")
    lines.append("## 9. Hasil riset berbasis regime (hipotesis pra-registrasi)")
    lines.append("")
    lines.append(
        _table(
            ["id", "status", "p", "p_adj", "sampel", "mean_in%", "mean_out%"],
            [
                [
                    res.spec.id,
                    res.status,
                    _fmt(res.p_value, 4),
                    _fmt(res.p_value_adjusted, 4),
                    res.sample.get("n_in", res.sample.get("n_total", "-")),
                    _fmt(res.metrics.get("in_scope", {}).get("mean_return_pct")
                         if res.metrics.get("in_scope") else None, 4),
                    _fmt(res.metrics.get("out_scope", {}).get("mean_return_pct")
                         if res.metrics.get("out_scope") else None, 4),
                ]
                for res in report.hypotheses.results
            ],
        )
    )
    lines.append("")
    lines.append("## 10. Perbandingan timeframe")
    lines.append("")
    if report.timeframes is not None:
        lines.append(
            _table(
                ["tf", "strategy", "bars", "net%", "trades", "exposure%", "turnover", "avg_hold", "pos_seg"],
                [
                    [
                        row.timeframe,
                        row.strategy,
                        row.bars,
                        _fmt(row.research.get("net_return_pct"), 2),
                        row.research.get("num_trades"),
                        _fmt(row.research.get("exposure_pct"), 2),
                        _fmt(row.research.get("turnover"), 2),
                        _fmt(row.research.get("avg_holding_bars"), 1),
                        f"{row.stability.positive_segments}/{row.stability.n_segments}",
                    ]
                    for row in report.timeframes.rows
                ],
            )
        )
        lines.append("")
        lines.append("**Forward return per timeframe (h=24):**")
        lines.append("")
        for tf, extra in report.timeframe_extra.items():
            rows24 = [r for r in extra.get("forward_returns", []) if r["horizon"] == 24]
            for r in rows24:
                lines.append(
                    f"- `{tf}`: n={r['n']} mean={_fmt(r['mean'], 4)}% "
                    f"CI=[{_fmt(r['ci_low'], 4)}, {_fmt(r['ci_high'], 4)}] evidence={r['evidence']}"
                )
    lines.append("")
    lines.append("## 11. Walk-forward kronologis")
    lines.append("")
    if report.walk_forward is not None:
        lines.append(
            _table(
                ["strategy", "folds", "mean_net%", "positive_folds", "gross%", "trades", "verdict"],
                [
                    [
                        r.strategy,
                        a["num_folds"],
                        _fmt(a["mean_net_return_pct"], 2),
                        f"{a['positive_folds']}/{a['num_folds']}",
                        _fmt(a["mean_gross_return_pct"], 2),
                        a["total_trades"],
                        a["verdict"],
                    ]
                    for r in report.walk_forward.results
                    for a in [r.aggregate()]
                ],
            )
        )
    lines.append("")
    lines.append("## 12. Benchmark")
    lines.append("")
    bench = report.benchmarks
    lines.append(
        _table(
            ["benchmark", "net%"],
            [
                ["buy_and_hold", _fmt(bench["buy_and_hold"]["net_return_pct"], 2)],
                ["cash", _fmt(bench["cash"]["net_return_pct"], 2)],
            ]
            + [
                [f"matched_exposure:{name}", _fmt(v.get("net_return_pct"), 2)]
                for name, v in bench["matched_exposure"].items()
            ],
        )
    )
    lines.append("")
    lines.append("## 13. Keterbatasan statistik")
    lines.append("")
    lines.extend(f"- {item}" for item in report.limitations)
    lines.append("")
    lines.append("## 14. Hipotesis yang gagal")
    lines.append("")
    if report.failed_hypotheses:
        lines.extend(
            f"- `{item['id']}` — {item['status']}: {item['explanation']}"
            for item in report.failed_hypotheses
        )
    else:
        lines.append("- Tidak ada hipotesis yang gagal (semua didukung) — tetap RESEARCH ONLY.")
    lines.append("")
    lines.append("## 15. Pertanyaan riset tersisa")
    lines.append("")
    lines.extend(f"- {q}" for q in report.remaining_questions)
    lines.append("")
    lines.append("## 16. Rekomendasi Stage 7")
    lines.append("")
    lines.extend(f"- {r}" for r in report.stage7_recommendations)
    lines.append("")
    lines.append("## Warnings")
    lines.append("")
    lines.extend(f"- {w}" for w in report.warnings)
    lines.append("")
    return "\n".join(lines)


def export_experiments(report: Stage6Report, directory: str | Path) -> list[Path]:
    """Simpan tiap eksperimen sebagai JSON terpisah (tidak menimpa diam-diam)."""
    path = Path(directory)
    path.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []
    for exp in report.experiments:
        out = path / f"{exp['id']}.json"
        if out.exists():
            out = path / f"{exp['id']}.rerun.json"
        out.write_text(json.dumps(exp, indent=2, default=str), encoding="utf-8")
        written.append(out)
    return written
