"""Signal decay & profil MFE/MAE (RESEARCH ONLY — NOT VALIDATED FOR LIVE TRADING).

Definisi event: sinyal entry True pada close bar ``t``; entry pada open bar
``t+1``; horizon ``h`` berakhir di close bar ``t+h``. MFE/MAE dihitung dari
high/low bar ``t+1..t+h`` relatif terhadap harga entry. Semua besaran hanya
memakai data setelah event (untuk evaluasi), bukan untuk keputusan.

Klasifikasi decay memakai p-value yang dikoreksi Benjamini-Hochberg across
horizon. Karena pemilihan horizon "terbaik" memakai observasi yang sama,
modul menyediakan :func:`split_events` agar klasifikasi dilakukan pada subset
discovery dan diverifikasi pada subset konfirmasi kronologis.
"""

from __future__ import annotations

from typing import Any, Mapping, Sequence

import numpy as np
import pandas as pd

from research.edge_statistics import (
    DEFAULT_MIN_SAMPLES,
    DEFAULT_N_BOOT,
    DEFAULT_SEED,
    describe_values,
    multiple_comparisons,
)

DECAY_HORIZONS = (1, 3, 6, 12, 24, 48, 72, 168)

DECAY_IMMEDIATE = "immediate_predictive"
DECAY_IMPROVES = "improves_with_longer_holding"
DECAY_NOT_SIGNIFICANT = "not_significant"


def _mean(values: pd.Series) -> float | None:
    clean = values.dropna().to_numpy(dtype="float64")
    clean = clean[np.isfinite(clean)]
    if len(clean) == 0:
        return None
    return float(clean.mean())


def build_event_profiles(
    df: pd.DataFrame,
    signal_col: str,
    horizons: Sequence[int] = DECAY_HORIZONS,
    regime_col: str | None = "regime_label",
) -> pd.DataFrame:
    """Satu baris per event sinyal dengan forward return, MFE/MAE, persistence."""
    if signal_col not in df.columns:
        raise KeyError(f"kolom sinyal '{signal_col}' tidak ada")
    horizon_list = sorted({int(h) for h in horizons})
    if not horizon_list or horizon_list[0] < 1:
        raise ValueError("horizon harus berisi bilangan bulat >= 1")
    hmax = horizon_list[-1]

    opens = df["open"].to_numpy(dtype="float64")
    highs = df["high"].to_numpy(dtype="float64")
    lows = df["low"].to_numpy(dtype="float64")
    closes = df["close"].to_numpy(dtype="float64")
    signals = df[signal_col].fillna(False).to_numpy(dtype="bool")
    valid = (
        df["regime_valid"].astype(bool).to_numpy()
        if "regime_valid" in df.columns
        else np.ones(len(df), dtype="bool")
    )
    regime_values = (
        df[regime_col].astype(str).to_numpy()
        if regime_col and regime_col in df.columns
        else np.full(len(df), "unknown", dtype=object)
    )
    timestamps = (
        df["timestamp"].to_numpy() if "timestamp" in df.columns else np.arange(len(df))
    )

    n = len(df)
    indices = np.where(signals & valid)[0]
    indices = indices[(indices + 1) < n]

    rows: list[dict[str, Any]] = []
    horizon_set = set(horizon_list)
    for i in indices:
        entry = opens[i + 1]
        if not np.isfinite(entry) or entry <= 0.0:
            continue
        row: dict[str, Any] = {
            "event_index": int(i),
            "decision_ts": int(timestamps[i]),
            "entry_ts": int(timestamps[i + 1]),
            "entry_price": float(entry),
            "regime_label": str(regime_values[i]),
        }
        run_max = -np.inf
        run_min = np.inf
        t_max = t_min = 0
        for j in range(1, hmax + 1):
            k = i + j
            if k >= n:
                break
            hi = float(highs[k])
            lo = float(lows[k])
            if np.isfinite(hi) and hi > run_max:
                run_max = hi
                t_max = j
            if np.isfinite(lo) and lo < run_min:
                run_min = lo
                t_min = j
            if j in horizon_set:
                row[f"fwd_ret_{j}_pct"] = (closes[k] / entry - 1.0) * 100.0
                row[f"mfe_{j}_pct"] = (run_max / entry - 1.0) * 100.0
                row[f"mae_{j}_pct"] = (run_min / entry - 1.0) * 100.0
                row[f"time_to_mfe_{j}"] = int(t_max)
                row[f"time_to_mae_{j}"] = int(t_min)
                row[f"signal_persistence_{j}"] = float(signals[i + 1 : k + 1].mean())
        rows.append(row)

    return pd.DataFrame(rows)


def classify_decay(
    horizon_rows: Sequence[Mapping[str, Any]], alpha: float = 0.05
) -> tuple[str, str]:
    """Klasifikasi eksplisit berdasarkan signifikansi terkoreksi & bentuk kurva."""
    rows = [r for r in horizon_rows if r.get("mean") is not None]
    if not rows:
        return DECAY_NOT_SIGNIFICANT, "tidak ada observasi valid"
    significant_positive = [
        r
        for r in rows
        if r.get("p_value_adjusted") is not None
        and r["p_value_adjusted"] < alpha
        and float(r["mean"]) > 0.0
    ]
    if not significant_positive:
        return DECAY_NOT_SIGNIFICANT, (
            "tidak ada horizon dengan rata-rata forward return positif dan "
            "p terkoreksi < alpha"
        )

    best = max(significant_positive, key=lambda r: float(r["mean"]))
    first = rows[0]
    last = rows[-1]
    best_h = int(best["horizon"])
    first_mean = float(first["mean"]) if first.get("mean") is not None else None
    first_sig = bool(
        first.get("p_value_adjusted") is not None
        and first["p_value_adjusted"] < alpha
        and first_mean is not None
        and first_mean > 0.0
    )
    if best_h == int(first["horizon"]) or (
        first_sig and first_mean is not None and first_mean >= 0.9 * float(best["mean"])
    ):
        return DECAY_IMMEDIATE, (
            f"horizon terpendek ({first['horizon']}) sudah signifikan dan mendekati "
            "puncak; sinyal bersifat segera"
        )

    last_mean = float(last["mean"]) if last.get("mean") is not None else None
    last_sig = bool(
        last.get("p_value_adjusted") is not None and last["p_value_adjusted"] < alpha
    )
    if int(last["horizon"]) > best_h and (
        not last_sig or (last_mean is not None and last_mean < 0.5 * float(best["mean"]))
    ):
        return f"fades_after_{best_h}h", (
            f"puncak di {best_h} bar lalu melemah; edge tidak bertahan sampai "
            f"{last['horizon']} bar"
        )

    return DECAY_IMPROVES, (
        f"rata-rata forward return memuncak di {best_h} bar dan tetap lebih baik "
        "daripada horizon terpendek"
    )


def summarize_decay(
    events: pd.DataFrame,
    horizons: Sequence[int] = DECAY_HORIZONS,
    *,
    alpha: float = 0.05,
    n_boot: int = DEFAULT_N_BOOT,
    seed: int = DEFAULT_SEED,
    min_samples: int = DEFAULT_MIN_SAMPLES,
) -> dict[str, Any]:
    """Ringkasan per horizon + koreksi multiple comparisons + klasifikasi."""
    horizon_list = [int(h) for h in horizons]
    if events is None or len(events) == 0:
        return {
            "n_events": 0,
            "horizons": [],
            "classification": DECAY_NOT_SIGNIFICANT,
            "explanation": "tidak ada event sinyal",
            "multiple_comparisons": {"method": "bh", "n_tests": 0},
            "insufficient_evidence": True,
        }

    rows: list[dict[str, Any]] = []
    previous_mean: float | None = None
    for horizon in horizon_list:
        col = f"fwd_ret_{horizon}_pct"
        if col not in events.columns:
            continue
        stats = describe_values(
            events[col].dropna(),
            block_size=max(1, horizon),
            n_boot=n_boot,
            seed=seed,
            min_samples=min_samples,
        )
        mean = stats["mean"]
        row = {
            "horizon": horizon,
            **stats,
            "mean_delta_vs_prev": None
            if mean is None or previous_mean is None
            else round(float(mean) - previous_mean, 6),
            "mfe_pct_mean": _safe_mean(events.get(f"mfe_{horizon}_pct")),
            "mae_pct_mean": _safe_mean(events.get(f"mae_{horizon}_pct")),
            "time_to_mfe_bars_mean": _safe_mean(events.get(f"time_to_mfe_{horizon}")),
            "time_to_mae_bars_mean": _safe_mean(events.get(f"time_to_mae_{horizon}")),
            "signal_persistence_mean": _safe_mean(
                events.get(f"signal_persistence_{horizon}")
            ),
        }
        rows.append(row)
        previous_mean = float(mean) if mean is not None else None

    pvalues = {
        f"h{row['horizon']}": row["p_value"]
        for row in rows
        if row.get("p_value") is not None
    }
    mc = multiple_comparisons(pvalues, method="bh", alpha=alpha)
    for row in rows:
        key = f"h{row['horizon']}"
        row["p_value_adjusted"] = mc["adjusted"].get(key)
        row["significant_adjusted"] = bool(mc["rejected"].get(key, False))

    classification, explanation = classify_decay(rows, alpha=alpha)
    usable = [r for r in rows if not r.get("insufficient_evidence")]
    return {
        "n_events": int(len(events)),
        "horizons": rows,
        "classification": classification,
        "explanation": explanation,
        "multiple_comparisons": mc,
        "best_horizon": max(
            (r for r in usable if r.get("mean") is not None),
            key=lambda r: float(r["mean"]),
            default={},
        ).get("horizon"),
        "insufficient_evidence": len(usable) == 0,
    }


def _safe_mean(values: pd.Series | None) -> float | None:
    if values is None:
        return None
    mean = _mean(values)
    return round(mean, 6) if mean is not None else None


def split_events(
    events: pd.DataFrame, discovery_ratio: float = 0.6
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Split kronologis event → (discovery, confirmation) tanpa overlap."""
    if not 0.0 < discovery_ratio < 1.0:
        raise ValueError("discovery_ratio harus di antara 0 dan 1")
    if events is None or len(events) == 0:
        return events, events
    ordered = events.sort_values("event_index", kind="mergesort").reset_index(drop=True)
    cut = max(1, int(round(len(ordered) * discovery_ratio)))
    cut = min(cut, len(ordered) - 1) if len(ordered) > 1 else 1
    return ordered.iloc[:cut].copy(), ordered.iloc[cut:].copy()


def signal_decay_profile(
    df: pd.DataFrame,
    signal_cols: str | Sequence[str],
    horizons: Sequence[int] = DECAY_HORIZONS,
    *,
    regime_col: str | None = "regime_label",
    n_boot: int = DEFAULT_N_BOOT,
    seed: int = DEFAULT_SEED,
    min_samples: int = DEFAULT_MIN_SAMPLES,
    per_regime: bool = True,
    discovery_ratio: float = 0.6,
) -> dict[str, Any]:
    """Profil decay untuk satu atau beberapa kolom sinyal entry.

    Bila ``per_regime`` aktif, ringkasan juga dipecah per label regime; jumlah
    event dan klasifikasi per regime dilaporkan apa adanya, termasuk regimen
    yang tidak signifikan.
    """
    columns = [signal_cols] if isinstance(signal_cols, str) else list(signal_cols)
    results: dict[str, Any] = {}
    for col in columns:
        events = build_event_profiles(df, col, horizons=horizons, regime_col=regime_col)
        discovery, confirmation = split_events(events, discovery_ratio=discovery_ratio)
        summary = summarize_decay(
            events, horizons, n_boot=n_boot, seed=seed, min_samples=min_samples
        )
        discovery_summary = summarize_decay(
            discovery, horizons, n_boot=n_boot, seed=seed, min_samples=min_samples
        )
        chosen = discovery_summary.get("best_horizon")
        confirmation_stats = None
        if chosen is not None and len(confirmation):
            confirmation_stats = next(
                (r for r in summarize_decay(
                    confirmation,
                    horizons,
                    n_boot=n_boot,
                    seed=seed,
                    min_samples=min_samples,
                )["horizons"] if r["horizon"] == chosen),
                None,
            )
        summary.update(
            {
                "signal": col,
                "discovery": {
                    "n_events": int(len(discovery)),
                    "best_horizon": chosen,
                    "classification": discovery_summary["classification"],
                },
                "confirmation": {
                    "n_events": int(len(confirmation)),
                    "horizon": chosen,
                    "stats": confirmation_stats,
                },
            }
        )
        if per_regime and regime_col and regime_col in events.columns:
            per_label: dict[str, Any] = {}
            for label, sub in events.groupby(regime_col, observed=True):
                per_label[str(label)] = summarize_decay(
                    sub, horizons, n_boot=n_boot, seed=seed, min_samples=min_samples
                )
            summary["per_regime"] = per_label
        results[col] = summary
    return results
