"""Laporan diagnostik Tahap 5 (RESEARCH ONLY).

Menggabungkan tiga riset Bagian 3-5:
1. Signal edge isolation (5 rezim pembanding).
2. Multi-timeframe research (1h / 4h / 1d).
3. Walk-forward research pada development data.

Tujuan: menunjukkan apakah sinyal strategi punya edge setelah biaya dan setelah
efek circuit breaker, minimum notional, dan exposure dipisahkan. Bila seluruh
strategi tetap negatif / tidak konsisten, laporan merekomendasikan penghentian
penambahan kompleksitas strategi.

Batasan:
- Hanya memakai development data; final holdout Tahap 4 tidak dipakai.
- Tidak ada tuning parameter dan tidak ada klaim profitable.
- Semua hasil berlabel ``RESEARCH ONLY`` dan tidak valid untuk klaim live.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from core.config import ResearchConfig, Settings
from research.edge_isolation import (
    DEFAULT_STRATEGIES,
    EdgeIsolationReport,
    run_edge_isolation,
)
from research.research_backtest import RESEARCH_LABEL
from research.research_walk_forward import (
    ResearchWalkForwardReport,
    ensure_not_holdout,
    run_research_walk_forward,
)
from research.timeframe_research import (
    DEFAULT_TIMEFRAMES,
    TimeframeResearchReport,
    run_timeframe_research,
)

STAGE5_LABEL = RESEARCH_LABEL

CATEGORIES = (
    "signal_quality",
    "execution_model",
    "risk_manager",
    "min_notional",
    "exposure",
    "costs",
    "trade_count",
    "timeframes",
    "walk_forward",
    "benchmark",
    "overfitting",
)


def _mean(values: list[float]) -> float:
    return float(np.mean(values)) if values else 0.0


@dataclass
class DiagnosticFinding:
    category: str
    statement: str
    evidence: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "category": self.category,
            "statement": self.statement,
            "evidence": dict(self.evidence),
        }


@dataclass
class Stage5DiagnosticReport:
    timeframe: str
    bars: int
    start_ts: int
    end_ts: int
    edge: EdgeIsolationReport
    timeframes: TimeframeResearchReport | None
    walk_forward: ResearchWalkForwardReport | None
    findings: list[DiagnosticFinding]
    weaknesses: list[str]
    overfitting_potential: str
    recommendation: str
    warnings: list[str] = field(default_factory=list)
    label: str = STAGE5_LABEL

    def to_dict(self) -> dict[str, Any]:
        return {
            "label": self.label,
            "timeframe": self.timeframe,
            "bars": self.bars,
            "start_ts": self.start_ts,
            "end_ts": self.end_ts,
            "edge_isolation": self.edge.to_dict(),
            "timeframes": self.timeframes.to_dict() if self.timeframes else None,
            "walk_forward": self.walk_forward.to_dict() if self.walk_forward else None,
            "findings": [f.to_dict() for f in self.findings],
            "weaknesses": list(self.weaknesses),
            "overfitting_potential": self.overfitting_potential,
            "recommendation": self.recommendation,
            "warnings": list(self.warnings),
        }

    def summary(self) -> str:
        lines = [
            f"[{self.label}] STAGE 5 DIAGNOSTIC REPORT timeframe={self.timeframe} "
            f"bars={self.bars}",
            "  === Signal edge isolation ===",
            self.edge.summary(),
        ]
        if self.timeframes is not None:
            lines.append("  === Multi-timeframe research ===")
            lines.append(self.timeframes.summary())
        if self.walk_forward is not None:
            lines.append("  === Research walk-forward ===")
            lines.append(self.walk_forward.summary())
        lines.append("  === Findings ===")
        for finding in self.findings:
            lines.append(f"   - [{finding.category}] {finding.statement}")
        if self.weaknesses:
            lines.append("  === Kelemahan tersisa ===")
            lines.extend(f"   - {w}" for w in self.weaknesses)
        lines.append(f"  Potensi overfitting: {self.overfitting_potential}")
        lines.append(f"  REKOMENDASI: {self.recommendation}")
        if self.warnings:
            lines.append("  Warnings:")
            lines.extend(f"   - {w}" for w in self.warnings)
        return "\n".join(lines)


def _edge_findings(
    edge: EdgeIsolationReport, settings: Settings
) -> tuple[list[DiagnosticFinding], list[str], str]:
    rows = edge.rows
    findings: list[DiagnosticFinding] = []
    weaknesses: list[str] = []
    if not rows:
        return findings, ["Tidak ada strategi yang dapat dievaluasi."], "unknown"

    initial = float(settings.research.initial_cash)
    min_trades = int(settings.walk_forward.min_trades_warning)

    prod_returns = [float(r.production["net_return_pct"]) for r in rows]
    research_returns = [float(r.research["net_return_pct"]) for r in rows]
    matched_returns = [float(r.matched_exposure["net_return_pct"]) for r in rows]
    buy_hold = float(rows[0].buy_hold["net_return_pct"])

    halted = [r.name for r in rows if r.production["risk_halted"]]
    blocked = int(sum(r.production["blocked_entries"] for r in rows))
    total_prod_trades = int(sum(r.production["num_trades"] for r in rows))
    total_research_trades = int(sum(r.research["num_trades"] for r in rows))

    findings.append(
        DiagnosticFinding(
            "risk_manager",
            f"Circuit breaker produksi menghentikan {len(halted)}/{len(rows)} "
            f"strategi. Rata-rata net produksi {_mean(prod_returns):.2f}% vs riset "
            f"{_mean(research_returns):.2f}% (selisih {_mean(research_returns) - _mean(prod_returns):.2f} pp).",
            {
                "halted_strategies": halted,
                "mean_production_net_pct": _mean(prod_returns),
                "mean_research_net_pct": _mean(research_returns),
                "production_trades": total_prod_trades,
            },
        )
    )

    findings.append(
        DiagnosticFinding(
            "min_notional",
            f"Produksi memblokir {blocked} entry (min notional $"
            f"{settings.risk.min_notional_usdt:.2f} & risk sizing). Riset membuka "
            f"{total_research_trades} trade vs produksi {total_prod_trades}.",
            {
                "blocked_entries": blocked,
                "research_trades": total_research_trades,
                "production_trades": total_prod_trades,
            },
        )
    )

    exposures = [float(r.research["exposure_pct"]) for r in rows]
    findings.append(
        DiagnosticFinding(
            "exposure",
            f"Exposure riset rata-rata {_mean(exposures):.2f}% (rentang "
            f"{min(exposures):.2f}%-{max(exposures):.2f}%) vs buy-and-hold 100%.",
            {"mean_exposure_pct": _mean(exposures), "per_strategy": exposures},
        )
    )

    fee_pct = [float(r.research["fees_paid_usdt"]) / initial * 100.0 for r in rows]
    slip_pct = [float(r.research["slippage_cost_usdt"]) / initial * 100.0 for r in rows]
    turnover = [float(r.research["turnover"]) for r in rows]
    findings.append(
        DiagnosticFinding(
            "costs",
            f"Biaya riset: fee {_mean(fee_pct):.2f}% + slippage {_mean(slip_pct):.2f}% "
            f"dari modal awal. Turnover rata-rata {_mean(turnover):.2f}x.",
            {
                "mean_fee_pct_of_initial": _mean(fee_pct),
                "mean_slippage_pct_of_initial": _mean(slip_pct),
                "mean_turnover": _mean(turnover),
            },
        )
    )

    outperforming = [r.name for r in rows if r.verdict == "outperforms_matched_exposure"]
    underperforming = [r.name for r in rows if r.verdict == "underperforms_matched_exposure"]
    insufficient = [r.name for r in rows if r.verdict == "insufficient_data"]
    findings.append(
        DiagnosticFinding(
            "signal_quality",
            f"Mengungguli matched-exposure: {len(outperforming)}/{len(rows)} "
            f"({outperforming or '-'}); di bawah matched: {len(underperforming)}; "
            f"sampel kurang: {len(insufficient)}.",
            {
                "outperforming": outperforming,
                "underperforming": underperforming,
                "insufficient": insufficient,
                "mean_research_minus_matched_pct": _mean(
                    [r.research_minus_matched_pct for r in rows]
                ),
            },
        )
    )

    findings.append(
        DiagnosticFinding(
            "benchmark",
            f"Buy-and-hold {buy_hold:.2f}%; matched-exposure B&H rata-rata "
            f"{_mean(matched_returns):.2f}%; strategi riset rata-rata {_mean(research_returns):.2f}%.",
            {
                "buy_hold_pct": buy_hold,
                "mean_matched_exposure_pct": _mean(matched_returns),
                "mean_research_pct": _mean(research_returns),
            },
        )
    )

    too_few = [r.name for r in rows if int(r.research["num_trades"]) < min_trades]
    if too_few:
        weaknesses.append(
            f"Trade riset di bawah ambang {min_trades} untuk: {', '.join(too_few)}."
        )

    all_negative = all(v <= 0.0 for v in research_returns)
    none_beats_matched = not outperforming
    if all_negative and none_beats_matched:
        signal_state = "negative_all"
    elif not outperforming:
        signal_state = "no_matched_edge"
    elif len(outperforming) == len(rows):
        signal_state = "positive_all"
    else:
        signal_state = "mixed"

    return findings, weaknesses, signal_state


def _timeframe_findings(
    report: TimeframeResearchReport,
) -> tuple[list[DiagnosticFinding], list[str]]:
    findings: list[DiagnosticFinding] = []
    weaknesses: list[str] = []
    rows = report.rows
    if not rows:
        weaknesses.append("Tidak ada hasil multi-timeframe.")
        return findings, weaknesses

    by_tf: dict[str, list[float]] = {}
    for row in rows:
        by_tf.setdefault(row.timeframe, []).append(float(row.research["net_return_pct"]))
    tf_means = {tf: _mean(vals) for tf, vals in by_tf.items()}
    best_tf = max(tf_means, key=tf_means.get)
    worst_tf = min(tf_means, key=tf_means.get)
    positive_rows = sum(1 for row in rows if row.research["net_return_pct"] > 0)
    consistent_rows = sum(
        1
        for row in rows
        if row.stability.n_segments
        and row.stability.positive_segments > row.stability.n_segments // 2
    )

    findings.append(
        DiagnosticFinding(
            "timeframes",
            f"Rata-rata net per timeframe: "
            + ", ".join(f"{tf}={tf_means[tf]:.2f}%" for tf in sorted(tf_means, key=lambda t: tf_means[t]))
            + f". Terbaik {best_tf}, terburuk {worst_tf}; "
            f"{positive_rows}/{len(rows)} kombinasi positif; "
            f"{consistent_rows}/{len(rows)} konsisten antar segmen.",
            {
                "timeframe_means_pct": tf_means,
                "positive_rows": positive_rows,
                "consistent_rows": consistent_rows,
                "resample_info": report.resample_info,
            },
        )
    )

    if positive_rows == 0:
        weaknesses.append("Semua kombinasi timeframe-strategi negatif pada data dev.")
    if consistent_rows < len(rows):
        weaknesses.append(
            "Sebagian kombinasi tidak konsisten antar segmen (indikasi hasil tidak stabil)."
        )
    return findings, weaknesses


def _walk_forward_findings(
    report: ResearchWalkForwardReport,
) -> tuple[list[DiagnosticFinding], list[str], str]:
    findings: list[DiagnosticFinding] = []
    weaknesses: list[str] = []
    if not report.results:
        weaknesses.append("Tidak ada hasil walk-forward.")
        return findings, weaknesses, "unknown"

    per_strategy: dict[str, dict[str, Any]] = {}
    for result in report.results:
        per_strategy[result.strategy] = result.aggregate()

    fully_consistent = [
        name
        for name, agg in per_strategy.items()
        if agg["num_folds"] > 0
        and agg["consistent_positive_folds"] == agg["num_folds"]
        and agg["mean_test_return_pct"] > 0
    ]
    any_positive = [
        name for name, agg in per_strategy.items() if agg["mean_test_return_pct"] > 0
    ]
    findings.append(
        DiagnosticFinding(
            "walk_forward",
            f"{len(fully_consistent)}/{len(per_strategy)} strategi konsisten positif di "
            f"semua fold; {len(any_positive)} memiliki rata-rata positif. "
            f"Fold: {report.n_folds}, test {report.test_bars_per_fold} bar/fold.",
            {
                "per_strategy": per_strategy,
                "fully_consistent": fully_consistent,
                "any_positive": any_positive,
            },
        )
    )

    if not fully_consistent:
        weaknesses.append(
            "Tidak ada strategi yang konsisten positif di seluruh fold walk-forward."
        )
    if report.n_folds < 5:
        weaknesses.append(
            f"Hanya {report.n_folds} fold (target >= 5); bukti out-of-sample lemah."
        )
    wf_state = "consistent" if fully_consistent else (
        "mixed" if any_positive else "negative_all"
    )
    return findings, weaknesses, wf_state


def _overfitting_potential(
    signal_state: str, wf_state: str, edge: EdgeIsolationReport
) -> str:
    if signal_state in {"negative_all", "no_matched_edge"}:
        return "rendah (tidak ada sinyal positif yang perlu ditakutkan overfit)"
    if wf_state == "consistent":
        return "sedang (perlu konfirmasi periode baru yang belum dipakai)"
    if wf_state == "mixed":
        return "tinggi (hasil dev positif tapi tidak konsisten antar fold)"
    if any(r.verdict == "insufficient_data" for r in edge.rows):
        return "tinggi (sampel trade terlalu kecil)"
    return "tinggi (edge hanya tampak in-sample/dev)"


def _recommendation(signal_state: str, wf_state: str, weaknesses: list[str]) -> str:
    if signal_state in {"negative_all", "no_matched_edge"} and wf_state != "consistent":
        return (
            "Hentikan penambahan kompleksitas strategi. Sinyal yang ada tidak "
            "mengungguli matched-exposure setelah biaya dan tidak konsisten OOS; "
            "evaluasi ulang pendekatan sebelum menambah fitur/ML."
        )
    if wf_state == "consistent":
        return (
            "Edge kandidat terdeteksi pada dev, tetapi BELUM terbukti. Konfirmasi "
            "pada periode baru yang belum pernah dipakai sebelum mempertimbangkan "
            "paper/live. Live tetap disabled."
        )
    return (
        "Edge tidak konsisten. Jangan lanjutkan ke live; pertimbangkan penyederhanaan "
        "atau penghentian penambahan kompleksitas strategi."
    )


def run_stage5(
    settings: Settings,
    dev_df: pd.DataFrame,
    strategy_names: tuple[str, ...] | list[str] | None = None,
    timeframes: tuple[str, ...] = DEFAULT_TIMEFRAMES,
    n_folds: int = 5,
    n_segments: int = 4,
    ledger_path: str | Path | None = None,
    research_config: ResearchConfig | None = None,
    include_timeframes: bool = True,
    include_walk_forward: bool = True,
) -> Stage5DiagnosticReport:
    """Bangun laporan diagnostik Tahap 5 dari development data (RESEARCH ONLY)."""
    ensure_not_holdout(dev_df, ledger_path)

    names = list(strategy_names) if strategy_names else list(DEFAULT_STRATEGIES)
    edge = run_edge_isolation(
        settings,
        dev_df,
        strategy_names=names,
        research_config=research_config,
        timeframe=settings.market.timeframe,
    )

    tf_report: TimeframeResearchReport | None = None
    if include_timeframes:
        tf_report = run_timeframe_research(
            settings,
            dev_df,
            strategy_names=names,
            timeframes=timeframes,
            n_segments=n_segments,
            research_config=research_config,
        )

    wf_report: ResearchWalkForwardReport | None = None
    if include_walk_forward:
        wf_report = run_research_walk_forward(
            settings,
            dev_df,
            strategy_names=names,
            n_folds=n_folds,
            ledger_path=ledger_path,
            research_config=research_config,
        )

    findings, weaknesses, signal_state = _edge_findings(edge, settings)
    if tf_report is not None:
        tf_findings, tf_weaknesses = _timeframe_findings(tf_report)
        findings.extend(tf_findings)
        weaknesses.extend(tf_weaknesses)
        if all(
            row.research["net_return_pct"] <= 0 for row in tf_report.rows
        ) and tf_report.rows:
            find = DiagnosticFinding(
                "execution_model",
                "Semua timeframe negatif dengan asumsi fee/slippage eksekusi yang sama.",
                {"fee_pct": float(settings.backtest.fee_pct),
                 "slippage_pct": float(settings.backtest.slippage_pct)},
            )
            findings.append(find)

    wf_state = "unknown"
    if wf_report is not None:
        wf_findings, wf_weaknesses, wf_state = _walk_forward_findings(wf_report)
        findings.extend(wf_findings)
        weaknesses.extend(wf_weaknesses)

    overfitting = _overfitting_potential(signal_state, wf_state, edge)
    recommendation = _recommendation(signal_state, wf_state, weaknesses)

    warnings = [
        "RESEARCH ONLY: hasil tidak valid untuk klaim keamanan atau profit live.",
        "Final holdout Tahap 4 tidak dipakai; seluruh angka berasal dari dev data.",
    ]
    if settings.runtime.live_trading_enabled:
        warnings.append("PERINGATAN: live trading aktif pada settings; riset ini tetap tidak mengirim order.")

    return Stage5DiagnosticReport(
        timeframe=settings.market.timeframe,
        bars=int(len(dev_df)),
        start_ts=int(dev_df["timestamp"].iloc[0]) if len(dev_df) else 0,
        end_ts=int(dev_df["timestamp"].iloc[-1]) if len(dev_df) else 0,
        edge=edge,
        timeframes=tf_report,
        walk_forward=wf_report,
        findings=findings,
        weaknesses=weaknesses,
        overfitting_potential=overfitting,
        recommendation=recommendation,
        warnings=warnings,
    )
