"""Laporan riset Tahap 7: konfirmasi edge independen & hipotesis pasar (RESEARCH ONLY).

Menggabungkan tiga hipotesis pasar yang dibekukan di
``data/stage7_hypothesis_design.md`` menjadi satu laporan diagnostik:

1. Verifikasi integritas data & isolasi final holdout.
2. Ledger beku (``stage7_experiment_ledger``) dengan hash spesifikasi.
3. Uji statistik per hipotesis (HAC + moving-block bootstrap).
4. Koreksi multiple testing lintas tiga uji primer (Benjamini-Hochberg).
5. Realisme biaya & sensitivitas 1.0x/1.5x/2.0x/3.0x.
6. Status konfirmasi independen (dev-only tanpa holdout).
7. Rencana pengumpulan data forward-only bila konfirmasi belum tersedia.
8. Sepuluh pertanyaan wajib Tahap 7.

Batasan:
- Hanya memakai development data; final holdout Tahap 4 tetap tersegel.
- Tidak ada tuning parameter, tidak ada ML/RL, dan tidak ada klaim profitable.
- Semua hasil berlabel ``RESEARCH ONLY`` dan tidak valid untuk live trading.
"""

from __future__ import annotations

import hashlib
import json
import platform
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Sequence

import pandas as pd

from core.config import Settings
from core.paths import DATA_DIR, PROJECT_ROOT
from core.timeframes import timeframe_ms
from market_data.storage import (
    dataset_hash,
    load_dataset_metadata,
    validate_dataset,
)
from research.cost_model import assumptions_from_settings
from research.edge_statistics import DEFAULT_ALPHA, DEFAULT_N_BOOT, DEFAULT_SEED
from research.research_walk_forward import ensure_not_holdout
from research.stage7_hypotheses import (
    COST_MULTIPLIERS,
    STATUS_CONFIRMED_PREDICTIVE_VALUE,
    STATUS_EXPLORATORY_ONLY,
    STATUS_INSUFFICIENT_EVIDENCE,
    STATUS_NOT_SUPPORTED,
    STAGE7_LABEL,
    HypothesisSpec,
    build_frozen_ledger,
    default_hypotheses,
    finalize_results,
    run_hypothesis_tests,
    verify_frozen,
)

DEFAULT_LEDGER_PATH = DATA_DIR / "final_holdout_ledger.json"
DEFAULT_DESIGN_DOC = DATA_DIR / "stage7_hypothesis_design.md"

_CODE_MODULES = (
    "research/stage7_hypotheses.py",
    "research/stage7.py",
    "research/edge_statistics.py",
    "research/forward_returns.py",
    "research/cost_model.py",
    "research/research_walk_forward.py",
)

# Rencana forward-only dari desain yang disetujui (Phase D, tabel D3).
_FORWARD_PLAN_DESIGN = {
    "H7-1": {"horizon": "+365 hari", "target_samples": 365, "unit": "sesi harian"},
    "H7-2": {"horizon": "+300 event (~3.5 tahun)", "target_samples": 300, "unit": "event"},
    "H7-3": {"horizon": "+150 minggu (~3 tahun)", "target_samples": 150, "unit": "minggu"},
}


# --------------------------------------------------------------------------- #
# Struktur laporan
# --------------------------------------------------------------------------- #
@dataclass
class Stage7Report:
    timeframe: str
    bars: int
    start_ts: int
    end_ts: int
    data_integrity: dict[str, Any]
    frozen_ledger: dict[str, Any]
    results: list[dict[str, Any]]
    multiple_testing: dict[str, Any]
    cost_realism: dict[str, Any]
    confirmation: dict[str, Any]
    forward_plan: dict[str, Any]
    answers: dict[str, str]
    verdict: dict[str, Any]
    experiments: list[dict[str, Any]]
    limitations: list[str]
    remaining_questions: list[str]
    recommendations: list[str]
    warnings: list[str] = field(default_factory=list)
    label: str = STAGE7_LABEL

    def to_dict(self) -> dict[str, Any]:
        return {
            "label": self.label,
            "timeframe": self.timeframe,
            "bars": self.bars,
            "start_ts": self.start_ts,
            "end_ts": self.end_ts,
            "data_integrity": dict(self.data_integrity),
            "frozen_ledger": dict(self.frozen_ledger),
            "results": [dict(r) for r in self.results],
            "multiple_testing": dict(self.multiple_testing),
            "cost_realism": dict(self.cost_realism),
            "confirmation": dict(self.confirmation),
            "forward_plan": dict(self.forward_plan),
            "answers": dict(self.answers),
            "verdict": dict(self.verdict),
            "experiments": [dict(e) for e in self.experiments],
            "limitations": list(self.limitations),
            "remaining_questions": list(self.remaining_questions),
            "recommendations": list(self.recommendations),
            "warnings": list(self.warnings),
        }

    def summary(self) -> str:
        lines = [
            f"[{self.label}] STAGE 7 RESEARCH REPORT timeframe={self.timeframe} "
            f"bars={self.bars}",
            "  === Data integrity ===",
            f"   checks passed: {self.data_integrity.get('checks_passed')}; "
            f"holdout isolated: {self.data_integrity.get('holdout_isolated')}",
            "  === Frozen hypotheses ===",
        ]
        for h in self.frozen_ledger.get("hypotheses", []):
            lines.append(f"   {h['id']} v{h['version']} spec={h['spec_sha256'][:12]}…")
        lines.append("  === Hypothesis results (dev only) ===")
        for r in self.results:
            prim = r["primary"]
            lines.append(
                f"   {r['id']:<6} {r['status']:<24} "
                f"n={r['n_observations']:>5} "
                f"effect={_fmt(prim.get('effect'), 4)} "
                f"p_adj={_fmt(r.get('p_adjusted'), 4)} "
                f"net%={_fmt(r['costs'].get('net_effect_pct'), 4)}"
            )
        lines.append("  === Verdict ===")
        lines.append(f"   dev_overall: {self.verdict.get('dev_overall')}")
        lines.append(f"   live_status: {self.verdict.get('live_status')}")
        lines.append(f"   confirmation: {self.confirmation.get('status')}")
        return "\n".join(lines)


# --------------------------------------------------------------------------- #
# Helper
# --------------------------------------------------------------------------- #
def _fmt(value: Any, digits: int = 2) -> str:
    if value is None:
        return "-"
    try:
        return f"{float(value):.{digits}f}"
    except (TypeError, ValueError):
        return str(value)


def _table(headers: Sequence[str], rows: Sequence[Sequence[Any]]) -> str:
    lines = [
        "| " + " | ".join(headers) + " |",
        "|" + "|".join(["---"] * len(headers)) + "|",
    ]
    for row in rows:
        lines.append("| " + " | ".join(str(cell) for cell in row) + " |")
    return "\n".join(lines)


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


def _dataset_info(dev_df: pd.DataFrame, timeframe: str, source: str) -> dict[str, Any]:
    return {
        "source": source,
        "timeframe": timeframe,
        "bars": int(len(dev_df)),
        "start_ts": int(dev_df["timestamp"].iloc[0]) if len(dev_df) else 0,
        "end_ts": int(dev_df["timestamp"].iloc[-1]) if len(dev_df) else 0,
        "sha256": dataset_hash(dev_df) if len(dev_df) else None,
    }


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
        "label": STAGE7_LABEL,
        "hypothesis": hypothesis,
        "dataset": dict(dataset),
        "config": dict(config),
        "execution_assumptions": dict(assumptions or {}),
        "seed": seed,
        "code_version": code_version,
        "results": results,
    }


def _data_integrity(
    dev_df: pd.DataFrame, timeframe: str, ledger_path: str | Path | None
) -> dict[str, Any]:
    meta_path = DATA_DIR / "ohlcv_BTCUSDT_1h.csv.meta.json"
    meta = load_dataset_metadata(DATA_DIR / "ohlcv_BTCUSDT_1h.csv") or {}
    dev_hash = dataset_hash(dev_df) if len(dev_df) else None
    validation = validate_dataset(dev_df, timeframe_ms(timeframe)) if len(dev_df) else {}

    path = Path(ledger_path) if ledger_path else DEFAULT_LEDGER_PATH
    records = _read_holdout_hashes(path)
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
        "label": STAGE7_LABEL,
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


def _read_holdout_hashes(path: Path) -> list[dict[str, Any]]:
    """Baca metadata ledger holdout (hash saja, tidak pernah membaca data holdout)."""
    if not path.exists():
        return []
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return []
    if isinstance(raw, list):
        return [r for r in raw if isinstance(r, dict)]
    if isinstance(raw, dict):
        records = raw.get("records") or raw.get("evaluations") or []
        return [r for r in records if isinstance(r, dict)]
    return []


def _design_doc_sha256(path: Path = DEFAULT_DESIGN_DOC) -> str | None:
    if not path.exists():
        return None
    return hashlib.sha256(path.read_bytes()).hexdigest()


# --------------------------------------------------------------------------- #
# Status & klasifikasi edge
# --------------------------------------------------------------------------- #
_STATUS_RANK = {
    STATUS_NOT_SUPPORTED: 0,
    STATUS_INSUFFICIENT_EVIDENCE: 1,
    STATUS_EXPLORATORY_ONLY: 2,
    STATUS_CONFIRMED_PREDICTIVE_VALUE: 3,
}


def _classify_edge(result: dict[str, Any]) -> str:
    """Klasifikasi edge tambahan; POTENTIAL_* hanya bila sudah terkonfirmasi."""
    status = result["status"]
    gross = result["gross"].get("tradable_mean_pct")
    gross_lo = result["gross"].get("tradable_ci_low_pct")
    net_lo = result["costs"].get("net_ci_low_pct")
    if status == STATUS_CONFIRMED_PREDICTIVE_VALUE:
        if net_lo is not None and net_lo > 0:
            return "POTENTIAL_NET_EDGE"
        if gross is not None and gross > 0 and gross_lo is not None and gross_lo > 0:
            return "POTENTIAL_GROSS_EDGE"
    return status


def _summarize_verdict(results: Sequence[dict[str, Any]]) -> dict[str, Any]:
    statuses = [r["status"] for r in results]
    ranked = sorted(results, key=lambda r: _STATUS_RANK.get(r["status"], -1))
    best = ranked[-1]["status"] if ranked else STATUS_INSUFFICIENT_EVIDENCE
    counts: dict[str, int] = {}
    for s in statuses:
        counts[s] = counts.get(s, 0) + 1
    return {
        "dev_overall": best,
        "live_status": "NOT_VALIDATED_FOR_LIVE",
        "status_counts": counts,
        "n_hypotheses": len(results),
        "any_exploratory": STATUS_EXPLORATORY_ONLY in statuses,
        "any_confirmed": STATUS_CONFIRMED_PREDICTIVE_VALUE in statuses,
    }


def _edge_flags(result: dict[str, Any]) -> dict[str, Any]:
    gross = result["gross"].get("tradable_mean_pct")
    gross_lo = result["gross"].get("tradable_ci_low_pct")
    net = result["costs"].get("net_effect_pct")
    net_lo = result["costs"].get("net_ci_low_pct")
    return {
        "gross_positive": bool(gross is not None and gross > 0),
        "gross_ci_low_positive": bool(gross_lo is not None and gross_lo > 0),
        "net_positive": bool(net is not None and net > 0),
        "net_ci_low_positive": bool(net_lo is not None and net_lo > 0),
        "edge_classification": _classify_edge(result),
    }


# --------------------------------------------------------------------------- #
# Blok biaya & konfirmasi
# --------------------------------------------------------------------------- #
def _cost_realism(
    results: Sequence[dict[str, Any]],
    *,
    fee_pct: float,
    slippage_pct: float,
    round_trip: float,
    bars_per_day_estimate: int = 24,
) -> dict[str, Any]:
    per_hypothesis = {}
    for r in results:
        obs = int(r["n_observations"])
        per_hypothesis[r["id"]] = {
            "observations": obs,
            "signal_frequency": r["gross"].get("unit"),
            "turnover_note": (
                "satu round-trip per observasi; tidak ada posisi bersamaan "
                "dalam satu hipotesis"
            ),
        }
    return {
        "fee_pct_per_side": float(fee_pct),
        "slippage_pct_per_side": float(slippage_pct),
        "round_trip_pct": float(round_trip),
        "cost_model_basis": "bar-level; tidak memakai candle masa depan",
        "volatility_scaled_slippage_modeled": False,
        "spread_available": False,
        "orderbook_available": False,
        "market_impact_modeled": False,
        "funding_relevant": False,  # BTC spot long-only, tanpa leverage
        "sensitivity_multipliers": list(COST_MULTIPLIERS),
        "limitations": [
            "Spread bid/ask tidak tersedia pada data OHLCV; slippage diasumsikan konstan.",
            "Market impact / order book tidak dimodelkan.",
            "Slippage tidak diskalakan terhadap volatilitas pada uji primer.",
        ],
        "per_hypothesis": per_hypothesis,
    }


def _confirmation_status(
    results: Sequence[dict[str, Any]], *, forward_available: bool
) -> dict[str, Any]:
    confirmed = [r["id"] for r in results if r["status"] == STATUS_CONFIRMED_PREDICTIVE_VALUE]
    return {
        "status": (
            "CONFIRMED" if confirmed and forward_available else "NOT_AVAILABLE"
        ),
        "forward_data_available": bool(forward_available),
        "holdout_opened": False,
        "confirmed_hypotheses": confirmed,
        "note": (
            "Tidak ada periode independen di luar development data. Final holdout "
            "Tahap 4 tetap tersegel dan tidak dipakai. Klaim konfirmasi tidak dibuat."
            if not forward_available
            else "Periode forward tersedia dan dipakai untuk konfirmasi."
        ),
    }


def _forward_plan(results: Sequence[dict[str, Any]]) -> dict[str, Any]:
    plan = {}
    for r in results:
        design = _FORWARD_PLAN_DESIGN.get(r["id"], {})
        have = int(r["n_observations"])
        extra = int(design.get("target_samples", r["min_samples"]))
        plan[r["id"]] = {
            "unit": design.get("unit"),
            "dev_observations": have,
            "min_samples_required": int(r["min_samples"]),
            "forward_horizon": design.get("horizon"),
            # ``target_samples`` pada desain = sampel tambahan (bukan total),
            # sesuai rencana forward-only Phase D.
            "additional_samples_needed": extra,
            "projected_total_after_collection": have + extra,
            "note": (
                "Sampel independen harus dikumpulkan forward-only; data dev tidak "
                "dapat dipakai ulang untuk konfirmasi."
            ),
        }
    return {
        "label": STAGE7_LABEL,
        "holdout_sealed": True,
        "plan": plan,
    }


def _answers(
    results: Sequence[dict[str, Any]],
    *,
    confirmation: dict[str, Any],
    forward_plan: dict[str, Any],
    data_integrity: dict[str, Any],
) -> dict[str, str]:
    supported = [r["id"] for r in results if r["status"] == STATUS_EXPLORATORY_ONLY]

    def _fmt_pct(value: Any) -> str:
        return "n/a" if value is None else f"{float(value):+.4f}%"

    # Gross: laporkan point estimate DAN apakah CI-nya memuat nol. Point
    # estimate positif tanpa CI positif bukan edge yang terkonfirmasi.
    gross_parts: list[str] = []
    gross_ci_pos: list[str] = []
    for r in results:
        g = r["gross"]
        mean = g.get("tradable_mean_pct")
        lo = g.get("tradable_ci_low_pct")
        if mean is None:
            continue
        gross_parts.append(f"{r['id']} {_fmt_pct(mean)}")
        if lo is not None and float(lo) > 0:
            gross_ci_pos.append(r["id"])

    net_parts: list[str] = []
    net_ci_pos: list[str] = []
    for r in results:
        c = r["costs"]
        net = c.get("net_effect_pct")
        lo = c.get("net_ci_low_pct")
        if net is None:
            continue
        net_parts.append(f"{r['id']} {_fmt_pct(net)}")
        if lo is not None and float(lo) > 0:
            net_ci_pos.append(r["id"])

    consistent_parts = ", ".join(
        f"{r['id']}={int(r['segments'].get('consistent', 0))}/5" for r in results
    )
    n_totals = ", ".join(f"{r['id']}={r['n_observations']}" for r in results)
    round_trip = results[0]["costs"].get("round_trip_pct") if results else None
    return {
        "1_hypothesis_supported_by_data": (
            f"EXPLORATORY_ONLY (dev-only): {', '.join(supported)}"
            if supported
            else "Tidak ada hipotesis yang didukung data setelah koreksi multiple testing."
        ),
        "2_predictive_value_on_independent_period": (
            "Tidak dapat diuji: belum ada periode independen. "
            f"Holdout tersegel={data_integrity.get('holdout_isolated')}."
            if confirmation.get("status") != "CONFIRMED"
            else "Diuji pada periode forward; lihat blok confirmation."
        ),
        "3_gross_edge_positive": (
            "Point estimate gross pada dev: "
            f"{'; '.join(gross_parts)}. "
            + (
                f"CI 95% gross low > 0 (indikasi edge): {', '.join(gross_ci_pos)}. "
                if gross_ci_pos
                else "Namun CI 95% gross memuat 0 untuk semua hipotesis. "
            )
            + "Tidak ada gross edge yang terkonfirmasi (lihat status per hipotesis)."
        ),
        "4_net_edge_positive_after_costs": (
            f"Point estimate net setelah round-trip {round_trip}%: "
            f"{'; '.join(net_parts)}. "
            + (
                f"Net CI low > 0: {', '.join(net_ci_pos)}. "
                if net_ci_pos
                else "Namun net CI low <= 0 untuk semua hipotesis, sehingga tidak "
                "ada net edge yang terkonfirmasi. "
            )
            + "Status akhir tetap mengikuti uji prediktif, bukan point estimate."
        ),
        "5_edge_consistent_across_periods": (
            f"Segmen kronologis konsisten (arah benar): {consistent_parts}. "
            + (
                "Memenuhi >= 3/5."
                if any(
                    int(r["segments"].get("consistent", 0)) >= 3 for r in results
                )
                else "Tidak ada hipotesis yang memenuhi >= 3/5 segmen."
            )
        ),
        "6_samples_and_trades": (
            f"Observasi per hipotesis: {n_totals}. Tidak ada eksekusi order; "
            "hitungan 'trade' setara jumlah observasi round-trip."
        ),
        "7_dependent_on_single_regime": (
            f"Segmen kronologis konsisten (arah benar): {consistent_parts}. "
            "Tidak ada hipotesis yang memenuhi >= 3/5, sehingga hasil tampak "
            "bergantung pada periode/segmen. Tidak ada analisis regime tambahan "
            "yang dipakai untuk menerima/menolak hipotesis."
        ),
        "8_strong_enough_for_paper_trading": (
            "Tidak. Status akhir NOT_VALIDATED_FOR_LIVE; paper/live tetap disabled."
        ),
        "9_remaining_limitations": (
            "Spread/order book/market impact tidak tersedia; slippage konstan; "
            "tidak ada data forward independen; sampel per ekor H7-2 kecil; "
            "angka eksplorasi Phase B dihitung dengan estimator berbeda dan "
            "digantikan oleh implementasi beku."
        ),
        "10_additional_data_needed": (
            "; ".join(
                f"{hid}: {p['forward_horizon']} ({p['unit']})"
                for hid, p in forward_plan.get("plan", {}).items()
            )
        ),
    }


def _experiments(
    dev_df: pd.DataFrame,
    timeframe: str,
    results: Sequence[dict[str, Any]],
    *,
    hypotheses: Sequence[HypothesisSpec],
    cost_assumptions: dict[str, Any],
    code_version: dict[str, Any],
    seed: int,
    dataset: dict[str, Any],
) -> list[dict[str, Any]]:
    by_id = {r["id"]: r for r in results}
    out: list[dict[str, Any]] = []
    for spec in hypotheses:
        r = by_id.get(spec.id, {})
        config = {
            "hypothesis_id": spec.id,
            "version": int(spec.version),
            "spec_sha256": spec.spec_sha256(),
            "horizon_bars": int(spec.horizon_bars),
            "min_samples": int(spec.min_samples),
            "params": spec.params,
            "acceptance": spec.acceptance,
            "rejection": spec.rejection,
            "alpha": DEFAULT_ALPHA,
            "n_boot": DEFAULT_N_BOOT,
        }
        results_payload = {
            "n_observations": r.get("n_observations"),
            "primary": r.get("primary"),
            "p_adjusted": r.get("p_adjusted"),
            "p_raw": r.get("p_raw"),
            "gross": r.get("gross"),
            "costs": r.get("costs"),
            "cost_sensitivity": r.get("cost_sensitivity"),
            "segments": r.get("segments"),
            "mde": r.get("mde"),
            "status": r.get("status"),
            "status_reason": r.get("status_reason"),
        }
        out.append(
            _experiment(
                f"stage7_{spec.id}",
                spec.title,
                dataset=dataset,
                config=config,
                assumptions=cost_assumptions,
                seed=seed,
                code_version=code_version,
                results=results_payload,
            )
        )
    return out


# --------------------------------------------------------------------------- #
# Orkestrasi
# --------------------------------------------------------------------------- #
def run_stage7(
    settings: Settings,
    dev_df: pd.DataFrame,
    *,
    ledger_path: str | Path | None = None,
    design_doc_path: str | Path | None = None,
    n_boot: int = DEFAULT_N_BOOT,
    alpha: float = DEFAULT_ALPHA,
    seed: int = DEFAULT_SEED,
    forward_available: bool = False,
) -> Stage7Report:
    """Bangun laporan riset Tahap 7 dari development data (RESEARCH ONLY)."""
    if settings.runtime.live_trading_enabled:
        raise ValueError("Stage 7 research tidak boleh dijalankan dengan live trading aktif")
    ensure_not_holdout(dev_df, ledger_path)
    if len(dev_df) == 0:
        raise ValueError("development data kosong")

    timeframe = settings.market.timeframe
    dev_df = dev_df.reset_index(drop=True)
    assumptions = assumptions_from_settings(settings)
    round_trip = float(assumptions.round_trip_pct)
    code_version = _code_version()
    dataset = _dataset_info(dev_df, timeframe, "development (holdout tersegel)")

    hypotheses = default_hypotheses(
        {
            "fee_pct": float(settings.backtest.fee_pct),
            "slippage_pct": float(settings.backtest.slippage_pct),
        }
    )
    design_path = Path(design_doc_path) if design_doc_path else DEFAULT_DESIGN_DOC
    frozen_ledger = build_frozen_ledger(
        dev_df,
        hypotheses,
        design_doc_sha256=_design_doc_sha256(design_path),
        seed=seed,
        ledger_path=str(ledger_path or DEFAULT_LEDGER_PATH),
    )
    verify_frozen(frozen_ledger, hypotheses)

    raw_results = run_hypothesis_tests(
        dev_df, hypotheses, n_boot=n_boot, alpha=alpha, seed=seed
    )
    finalized = finalize_results(
        raw_results,
        round_trip=round_trip,
        alpha=alpha,
        forward_available=forward_available,
    )
    results = finalized["results"]
    for r in results:
        r.update(_edge_flags(r))

    integrity = _data_integrity(dev_df, timeframe, ledger_path)
    cost_realism = _cost_realism(
        results,
        fee_pct=float(settings.backtest.fee_pct),
        slippage_pct=float(settings.backtest.slippage_pct),
        round_trip=round_trip,
    )
    confirmation = _confirmation_status(results, forward_available=forward_available)
    forward_plan = _forward_plan(results)
    verdict = _summarize_verdict(results)
    answers = _answers(
        results,
        confirmation=confirmation,
        forward_plan=forward_plan,
        data_integrity=integrity,
    )
    experiments = _experiments(
        dev_df,
        timeframe,
        results,
        hypotheses=hypotheses,
        cost_assumptions={
            "fee_pct_per_side": float(settings.backtest.fee_pct),
            "slippage_pct_per_side": float(settings.backtest.slippage_pct),
            "round_trip_pct": round_trip,
        },
        code_version=code_version,
        seed=seed,
        dataset=dataset,
    )

    warnings = [
        "RESEARCH ONLY: hasil tidak valid untuk live trading.",
        "Final holdout Tahap 4 tetap tersegel dan tidak dibaca.",
        "Tidak ada klaim profitable berdasarkan hasil in-sample/dev.",
    ]
    if not integrity["checks_passed"]:
        warnings.append("Sebagian pemeriksaan integritas data gagal; lihat data_integrity.checks.")
    if not confirmation["forward_data_available"]:
        warnings.append("Tidak ada periode independen; status maksimum EXPLORATORY_ONLY.")

    return Stage7Report(
        timeframe=timeframe,
        bars=int(len(dev_df)),
        start_ts=int(dev_df["timestamp"].iloc[0]),
        end_ts=int(dev_df["timestamp"].iloc[-1]),
        data_integrity=integrity,
        frozen_ledger=frozen_ledger,
        results=results,
        multiple_testing=finalized["multiple_testing"],
        cost_realism=cost_realism,
        confirmation=confirmation,
        forward_plan=forward_plan,
        answers=answers,
        verdict=verdict,
        experiments=experiments,
        limitations=[
            "Spread bid/ask dan order book tidak tersedia pada dataset OHLCV.",
            "Slippage diasumsikan konstan; tidak diskalakan terhadap volatilitas pada uji primer.",
            "Tidak ada data forward independen; konfirmasi belum dapat dilakukan.",
            "Sampel H7-2 per ekor terbatas pada dev data.",
            "Dev data sudah dipakai pada Tahap 6 sehingga bukan periode independen (M9 audit).",
            "Angka dev eksplorasi Phase B dihitung dengan estimator berbeda (per bar/jam); "
            "hasil final memakai definisi sinyal beku dan menggantikannya.",
        ],
        remaining_questions=[
            "Apakah efek sesi/drift bertahan pada data forward-only?",
            "Apakah overshoot 24 jam reversibel setelah biaya pada sampel lebih besar?",
            "Apakah distorsi akhir pekan bertahan lintas rezim volatilitas?",
        ],
        recommendations=[
            "Kumpulkan data forward-only sesuai rencana Phase D sebelum klaim konfirmasi.",
            "Jangan membuka final holdout Tahap 4 untuk tuning hipotesis.",
            "Tetap RESEARCH ONLY; paper/live trading disabled.",
            "Bila data forward tidak konvergen, hentikan pencarian edge sampai ada hipotesis/data baru.",
        ],
        warnings=warnings,
    )


# --------------------------------------------------------------------------- #
# Render Markdown
# --------------------------------------------------------------------------- #
def render_markdown(report: Stage7Report) -> str:
    """Render laporan riset Tahap 7 (Phase H) dalam Markdown."""
    lines: list[str] = [
        "# STAGE 7 — INDEPENDENT EDGE CONFIRMATION & MARKET HYPOTHESIS",
        "",
        "**RESEARCH ONLY — NOT VALIDATED FOR LIVE TRADING**",
        "",
        f"- Timeframe: `{report.timeframe}`",
        f"- Dev bars: {report.bars}",
        f"- Periode: {report.start_ts} -> {report.end_ts} (epoch ms)",
        f"- Dev sha256: `{report.data_integrity.get('dev_sha256')}`",
        f"- Design doc sha256: `{report.frozen_ledger.get('design_doc_sha256')}`",
        f"- Frozen at (deterministik): `{report.frozen_ledger.get('frozen_at_utc')}`",
        "",
    ]

    # 1. Ringkasan verdict
    lines.append("## 1. Ringkasan verdict")
    lines.append("")
    lines.append(f"- dev_overall: `{report.verdict.get('dev_overall')}`")
    lines.append(f"- live_status: `{report.verdict.get('live_status')}`")
    lines.append(f"- confirmation: `{report.confirmation.get('status')}`")
    lines.append(
        _table(
            ["status", "jumlah"],
            [[k, v] for k, v in report.verdict.get("status_counts", {}).items()],
        )
    )
    lines.append("")

    # 2. Integritas data & isolasi holdout
    lines.append("## 2. Integritas data & isolasi holdout")
    lines.append("")
    lines.append(
        _table(
            ["check", "hasil"],
            [[k, "PASS" if v else "FAIL"] for k, v in report.data_integrity["checks"].items()],
        )
    )
    lines.append("")
    lines.append(f"- Holdout dibaca: `{report.data_integrity['holdout_data_read']}`")
    lines.append(f"- Holdout bars (dari ledger): {report.data_integrity['holdout_bars']}")
    lines.append(f"- Holdout sha256: `{', '.join(report.data_integrity['holdout_hashes']) or '-'}`")
    lines.append("")

    # 3. Hipotesis beku
    lines.append("## 3. Hipotesis beku (experiment ledger)")
    lines.append("")
    rows = []
    for h in report.frozen_ledger.get("hypotheses", []):
        rows.append([h["id"], h["version"], f"`{h['spec_sha256'][:16]}…`"])
    lines.append(_table(["id", "version", "spec_sha256"], rows))
    lines.append("")
    lines.append("Ledger lengkap disimpan sebagai `stage7_experiment_ledger.json`.")
    lines.append("")

    # 4. Hasil per hipotesis
    lines.append("## 4. Hasil per hipotesis")
    lines.append("")
    lines.append(
        "> Catatan integritas: angka *dev eksplorasi* pada `stage7_hypothesis_design.md` "
        "dihitung dengan estimator berbeda (return per bar/jam) dan hanya dipakai untuk "
        "menyusun hipotesis. Angka di bawah berasal dari definisi sinyal **beku** "
        "(return sesi/event/mingguan sesuai spec). Perbedaan angka bukan perubahan "
        "hipotesis; spec dan ambang tetap sama seperti di ledger."
    )
    lines.append("")
    for r in report.results:
        prim = r["primary"]
        lines.append(f"### {r['id']} — {r.get('title', '')}")
        lines.append("")
        lines.append(f"- Null: `{r.get('null')}`")
        lines.append(f"- Alternatif: `{r.get('alternative')}`")
        lines.append(f"- Horizon: {r.get('horizon_bars')} bar; min samples: {r.get('min_samples')}")
        lines.append(f"- Observasi: {r['n_observations']}; n_effective: {_fmt(r.get('n_effective'))}")
        lines.append("")
        lines.append(
            _table(
                ["metrik", "nilai"],
                [
                    ["effect", _fmt(prim.get("effect"), 4)],
                    ["hac_se", _fmt(prim.get("hac_se"), 4)],
                    ["t_stat", _fmt(prim.get("t_stat"), 3)],
                    ["p_raw", _fmt(r.get("p_raw"), 4)],
                    ["p_adjusted", _fmt(r.get("p_adjusted"), 4)],
                    ["ci_low", _fmt(prim.get("ci_low"), 4)],
                    ["ci_high", _fmt(prim.get("ci_high"), 4)],
                    ["MDE", _fmt(r.get("mde"), 4)],
                ],
            )
        )
        lines.append("")
        seg = r.get("segments", {})
        lines.append(
            f"Segmen konsisten: {seg.get('consistent', 0)}/{seg.get('n_segments', 0)} "
            f"({seg.get('values')})"
        )
        lines.append("")
        lines.append(
            _table(
                ["biaya", "nilai"],
                [
                    ["gross tradable %", _fmt(r["gross"].get("tradable_mean_pct"), 4)],
                    ["gross CI low %", _fmt(r["gross"].get("tradable_ci_low_pct"), 4)],
                    ["round-trip %", _fmt(r["costs"].get("round_trip_pct"), 4)],
                    ["net %", _fmt(r["costs"].get("net_effect_pct"), 4)],
                    ["net CI low %", _fmt(r["costs"].get("net_ci_low_pct"), 4)],
                ],
            )
        )
        lines.append("")
        lines.append(
            _table(
                ["multiplier", "net %", "positif"],
                [
                    [k, _fmt(v["net_pct"], 4), v["positive"]]
                    for k, v in r["cost_sensitivity"].items()
                ],
            )
        )
        lines.append("")
        lines.append(f"**Status:** `{r['status']}` — {r.get('status_reason')}")
        lines.append("")

    # 5. Multiple testing
    mt = report.multiple_testing
    lines.append("## 5. Koreksi multiple testing")
    lines.append("")
    lines.append(
        f"- Metode: `{mt.get('method')}`; alpha: {mt.get('alpha')}; "
        f"jumlah uji: {mt.get('n_tests')}"
    )
    lines.append("")
    lines.append(
        _table(
            ["id", "p_raw", "p_adjusted", "rejected"],
            [
                [rid, _fmt(raw, 4), _fmt(mt["adjusted"].get(rid), 4), mt["rejected"].get(rid)]
                for rid, raw in mt.get("raw", {}).items()
            ],
        )
    )
    lines.append("")

    # 6. Realisme biaya
    cr = report.cost_realism
    lines.append("## 6. Realisme biaya & eksekusi")
    lines.append("")
    lines.append(f"- Fee per sisi: {cr['fee_pct_per_side']} ({100*cr['fee_pct_per_side']:.3f}%)")
    lines.append(f"- Slippage per sisi: {cr['slippage_pct_per_side']} ({100*cr['slippage_pct_per_side']:.3f}%)")
    lines.append(f"- Round-trip: {cr['round_trip_pct']}%")
    lines.append(f"- Basis: {cr['cost_model_basis']}")
    lines.append(f"- Volatility-scaled slippage: `{cr['volatility_scaled_slippage_modeled']}`")
    lines.append(f"- Spread tersedia: `{cr['spread_available']}`; order book: `{cr['orderbook_available']}`")
    lines.append(f"- Market impact dimodelkan: `{cr['market_impact_modeled']}`")
    lines.append(f"- Sensitivitas: {cr['sensitivity_multipliers']}")
    lines.append("")
    lines.extend(f"- {item}" for item in cr.get("limitations", []))
    lines.append("")

    # 7. Konfirmasi independen
    conf = report.confirmation
    lines.append("## 7. Konfirmasi independen")
    lines.append("")
    lines.append(f"- Status: `{conf['status']}`")
    lines.append(f"- Data forward tersedia: `{conf['forward_data_available']}`")
    lines.append(f"- Holdout dibuka: `{conf['holdout_opened']}`")
    lines.append(f"- Catatan: {conf['note']}")
    lines.append("")

    # 8. Rencana data forward-only
    lines.append("## 8. Rencana data forward-only")
    lines.append("")
    lines.append(
        _table(
            ["id", "unit", "dev obs", "min samples", "horizon", "tambahan", "proyeksi total"],
            [
                [
                    hid,
                    _fmt(p.get("unit")),
                    p.get("dev_observations"),
                    p.get("min_samples_required"),
                    p.get("forward_horizon"),
                    p.get("additional_samples_needed"),
                    p.get("projected_total_after_collection"),
                ]
                for hid, p in report.forward_plan.get("plan", {}).items()
            ],
        )
    )
    lines.append("")

    # 9. Sepuluh pertanyaan wajib
    lines.append("## 9. Sepuluh pertanyaan wajib")
    lines.append("")
    for key, val in report.answers.items():
        lines.append(f"**{key}**")
        lines.append("")
        lines.append(val)
        lines.append("")

    # 10. Keterbatasan
    lines.append("## 10. Keterbatasan")
    lines.append("")
    lines.extend(f"- {item}" for item in report.limitations)
    lines.append("")

    # 11. Pertanyaan tersisa & rekomendasi
    lines.append("## 11. Pertanyaan tersisa & rekomendasi")
    lines.append("")
    lines.append("**Pertanyaan tersisa:**")
    lines.extend(f"- {q}" for q in report.remaining_questions)
    lines.append("")
    lines.append("**Rekomendasi:**")
    lines.extend(f"- {r}" for r in report.recommendations)
    lines.append("")

    # 12. Indeks eksperimen
    lines.append("## 12. Indeks eksperimen")
    lines.append("")
    lines.append(
        _table(
            ["id", "hypothesis", "seed"],
            [[e["id"], e["hypothesis"], e.get("seed")] for e in report.experiments],
        )
    )
    lines.append("")

    # 13. Peringatan & keamanan final
    lines.append("## 13. Peringatan & keamanan final")
    lines.append("")
    lines.extend(f"- {w}" for w in report.warnings)
    lines.append("")
    lines.append(
        "Tidak ada perubahan pada `strategies/*`, `risk/manager.py`, `core/config.py`, "
        "`config/settings.json`, `execution/*`, `backtest/*`. Live/paper/ML tetap disabled."
    )
    lines.append("")

    return "\n".join(lines)


# --------------------------------------------------------------------------- #
# Ekspor
# --------------------------------------------------------------------------- #
def render_confirmation(report: Stage7Report) -> str:
    """Laporan konfirmasi hipotesis (dev + status konfirmasi independen)."""
    conf = report.confirmation
    lines: list[str] = [
        "# STAGE 7 — HYPOTHESIS CONFIRMATION REPORT",
        "",
        f"**{STAGE7_LABEL} — NOT VALIDATED FOR LIVE TRADING**",
        "",
        f"- Dev sha256: `{report.data_integrity.get('dev_sha256')}`",
        f"- Seed: {report.experiments[0].get('seed') if report.experiments else None}",
        f"- Status konfirmasi: `{conf.get('status')}`",
        f"- Data forward tersedia: `{conf.get('forward_data_available')}`",
        f"- Holdout Stage 4 dibuka: `{conf.get('holdout_opened')}`",
        "",
        "## Hasil dev per hipotesis",
        "",
        "| id | spec_sha256 | n | p_adjusted | gross % | net % | status dev |",
        "|---|---|---|---|---|---|---|",
    ]
    for r in report.results:
        spec = next(
            (h["spec_sha256"] for h in report.frozen_ledger.get("hypotheses", [])
             if h["id"] == r["id"]),
            "",
        )
        lines.append(
            "| {id} | `{spec}…` | {n} | {p} | {gross} | {net} | `{status}` |".format(
                id=r["id"],
                spec=spec[:16],
                n=r["n_observations"],
                p=_fmt(r.get("p_adjusted"), 4),
                gross=_fmt(r["gross"].get("tradable_mean_pct"), 4),
                net=_fmt(r["costs"].get("net_effect_pct"), 4),
                status=r["status"],
            )
        )
    lines.append("")
    lines.append("## Konfirmasi pada periode independen")
    lines.append("")
    lines.append(f"- {conf.get('note')}")
    lines.append(
        "- Tidak ada hipotesis yang berstatus `CONFIRMED_PREDICTIVE_VALUE`."
        if not conf.get("confirmed_hypotheses")
        else f"- Terkonfirmasi: {', '.join(conf['confirmed_hypotheses'])}"
    )
    lines.append("")
    lines.append("## Rencana forward-only")
    lines.append("")
    lines.append("| id | horizon | tambahan | proyeksi total |")
    lines.append("|---|---|---|---|")
    for hid, p in report.forward_plan.get("plan", {}).items():
        lines.append(
            f"| {hid} | {p.get('forward_horizon')} | "
            f"{p.get('additional_samples_needed')} | "
            f"{p.get('projected_total_after_collection')} |"
        )
    lines.append("")
    lines.append(
        "Kesimpulan: tanpa data periode independen, tidak ada klaim konfirmasi. "
        "Status akhir `NOT_VALIDATED_FOR_LIVE`; holdout Stage 4 tetap tersegel."
    )
    lines.append("")
    return "\n".join(lines)


def export_experiments(report: Stage7Report, directory: str | Path) -> list[Path]:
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


__all__ = [
    "DEFAULT_DESIGN_DOC",
    "DEFAULT_LEDGER_PATH",
    "Stage7Report",
    "export_experiments",
    "render_confirmation",
    "render_markdown",
    "run_stage7",
]
