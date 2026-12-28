"""Klasifikasi regime pasar deterministik & rule-based (RESEARCH ONLY).

Empat kondisi dihitung sebagai flag boolean independen:
A. ``trending``  — ADX tinggi + pergerakan persisten + EMA terpisah.
B. ``ranging``   — ADX rendah (ambang terpisah dari trending).
C. ``high_vol``  — persentil volatilitas realized rolling di atas ambang.
D. ``low_vol``   — persentil volatilitas realized rolling di bawah ambang.

Flag tidak dipaksa saling eksklusif. Untuk analisis yang membutuhkan satu
label, :func:`classify_regimes` menurunkan ``regime_label`` dengan precedence
eksplisit (didokumentasikan, bukan implisit):
1. trending > ranging > neutral;
2. high_vol > low_vol > normal.
Warm-up / gap data diberi label ``warmup`` dan tidak dihitung sebagai regime
apa pun. Transisi regime dan durasi rata-rata dilaporkan oleh
:func:`regime_transition_stats` dan :func:`regime_distribution`.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import numpy as np
import pandas as pd

from core.config import StrategyConfig
from research.regime_features import (
    FeatureConfig,
    compute_regime_features,
    drop_feature_warmup,
    feature_valid_mask,
)

TREND_STATES = ("trending", "ranging", "neutral")
VOL_STATES = ("high_vol", "low_vol", "normal_vol")
REGIME_LABELS = (
    "trending_high_vol",
    "trending_normal_vol",
    "trending_low_vol",
    "ranging_high_vol",
    "ranging_normal_vol",
    "ranging_low_vol",
    "neutral_high_vol",
    "neutral_normal_vol",
    "neutral_low_vol",
)
WARMUP_LABEL = "warmup"


@dataclass(frozen=True)
class RegimeConfig:
    """Ambang klasifikasi regime. Semua nilai dibaca dari fitur historis."""

    adx_trend_min: float = 25.0
    adx_range_max: float = 20.0
    trend_persistence_min: float = 0.60
    ema_separation_min_pct: float = 0.5
    vol_percentile_high: float = 75.0
    vol_percentile_low: float = 25.0

    def __post_init__(self) -> None:
        if not 0.0 <= self.adx_range_max <= 100.0:
            raise ValueError(f"adx_range_max harus 0..100, dapat {self.adx_range_max!r}")
        if not 0.0 <= self.adx_trend_min <= 100.0:
            raise ValueError(f"adx_trend_min harus 0..100, dapat {self.adx_trend_min!r}")
        if not 0.5 <= self.trend_persistence_min <= 1.0:
            raise ValueError(
                "trend_persistence_min harus 0.5..1.0, dapat "
                f"{self.trend_persistence_min!r}"
            )
        if self.ema_separation_min_pct < 0.0:
            raise ValueError("ema_separation_min_pct tidak boleh negatif")
        if not 0.0 <= self.vol_percentile_low < self.vol_percentile_high <= 100.0:
            raise ValueError(
                "butuh 0 <= vol_percentile_low < vol_percentile_high <= 100, dapat "
                f"{self.vol_percentile_low!r} / {self.vol_percentile_high!r}"
            )


def classify_regimes(
    features: pd.DataFrame, config: RegimeConfig | None = None
) -> pd.DataFrame:
    """Kembalikan salinan fitur + kolom flag, arah tren, dan label komposit."""
    cfg = config or RegimeConfig()
    out = features.copy()
    valid = feature_valid_mask(out)

    trending = (
        valid
        & (out["adx"] >= cfg.adx_trend_min)
        & (out["trend_persistence"] >= cfg.trend_persistence_min)
        & (out["ema_separation_pct"] >= cfg.ema_separation_min_pct)
    )
    ranging = valid & (out["adx"] <= cfg.adx_range_max)
    high_vol = valid & (out["vol_percentile"] >= cfg.vol_percentile_high)
    low_vol = valid & (out["vol_percentile"] <= cfg.vol_percentile_low)

    slope = out["ema_slope_pct"].to_numpy(dtype="float64")
    direction = np.where(
        ~valid.to_numpy(dtype="bool"),
        "unknown",
        np.where(
            trending.to_numpy(dtype="bool") & (slope > 0.0),
            "up",
            np.where(trending.to_numpy(dtype="bool") & (slope < 0.0), "down", "flat"),
        ),
    )

    trend_state = np.select(
        [trending.to_numpy(dtype="bool"), ranging.to_numpy(dtype="bool")],
        ["trending", "ranging"],
        default="neutral",
    )
    vol_state = np.select(
        [high_vol.to_numpy(dtype="bool"), low_vol.to_numpy(dtype="bool")],
        ["high_vol", "low_vol"],
        default="normal_vol",
    )
    labels = np.where(
        valid.to_numpy(dtype="bool"),
        np.char.add(np.char.add(trend_state.astype(str), "_"), vol_state.astype(str)),
        WARMUP_LABEL,
    )

    out["regime_valid"] = valid
    out["trending"] = trending
    out["ranging"] = ranging
    out["high_vol"] = high_vol
    out["low_vol"] = low_vol
    out["trend_direction"] = direction
    out["regime_label"] = labels
    return out


def add_regime_columns(
    df: pd.DataFrame,
    cfg: StrategyConfig,
    timeframe: str = "1h",
    features: FeatureConfig | None = None,
    regime: RegimeConfig | None = None,
) -> pd.DataFrame:
    """Hitung fitur regime lalu klasifikasikan dalam satu langkah."""
    enriched = compute_regime_features(df, cfg, timeframe=timeframe, features=features)
    return classify_regimes(enriched, regime)


def _pct(count: int, total: int) -> float:
    return round(100.0 * count / total, 4) if total else 0.0


def regime_distribution(
    labeled: pd.DataFrame, include_warmup: bool = False
) -> dict[str, Any]:
    """Distribusi bar per label, flag, dan arah tren (persen dari bar valid)."""
    if "regime_label" not in labeled.columns:
        raise KeyError("kolom 'regime_label' tidak ada; panggil classify_regimes dulu")
    labels = labeled["regime_label"].astype(str)
    valid = labeled["regime_valid"].astype(bool)

    labels_out: dict[str, Any] = {}
    all_labels = list(REGIME_LABELS) + ([WARMUP_LABEL] if include_warmup else [])
    for label in all_labels:
        count = int((labels == label).sum())
        labels_out[label] = {"bars": count, "pct": _pct(count, int(valid.sum()))}

    flags = {}
    for col in ("trending", "ranging", "high_vol", "low_vol"):
        count = int(labeled[col].astype(bool).sum())
        flags[col] = {"bars": count, "pct": _pct(count, int(valid.sum()))}

    direction = {}
    for value in ("up", "down", "flat", "unknown"):
        count = int((labeled["trend_direction"].astype(str) == value).sum())
        direction[value] = {"bars": count, "pct": _pct(count, int(valid.sum()))}

    warmup = int((~valid).sum())
    return {
        "total_bars": int(len(labeled)),
        "valid_bars": int(valid.sum()),
        "warmup_bars": warmup,
        "warmup_pct": _pct(warmup, int(len(labeled))),
        "labels": labels_out,
        "flags": flags,
        "trend_direction": direction,
    }


def regime_run_lengths(labeled: pd.DataFrame) -> dict[str, dict[str, float]]:
    """Durasi rata-rata/median/maksimum (bar) tiap label regime valid."""
    if "regime_label" not in labeled.columns:
        raise KeyError("kolom 'regime_label' tidak ada; panggil classify_regimes dulu")
    valid = labeled.loc[labeled["regime_valid"].astype(bool), "regime_label"].astype(str)
    if valid.empty:
        return {}
    run_id = valid.ne(valid.shift()).cumsum()
    runs = valid.groupby(run_id).agg(label="first", length="size")
    out: dict[str, dict[str, float]] = {}
    for label, group in runs.groupby("label"):
        lengths = group["length"].astype("float64")
        out[str(label)] = {
            "runs": int(len(lengths)),
            "mean_bars": round(float(lengths.mean()), 4),
            "median_bars": round(float(lengths.median()), 4),
            "max_bars": int(lengths.max()),
        }
    return out


def regime_transition_stats(labeled: pd.DataFrame) -> dict[str, Any]:
    """Matriks transisi (count & probabilitas) antar label regime valid.

    Transisi hanya dihitung antar bar valid yang berurutan; label ``warmup``
    tidak pernah menjadi sumber/tujuan.
    """
    if "regime_label" not in labeled.columns:
        raise KeyError("kolom 'regime_label' tidak ada; panggil classify_regimes dulu")
    valid = labeled.loc[labeled["regime_valid"].astype(bool), "regime_label"].astype(str)
    if valid.empty:
        return {"counts": {}, "probabilities": {}, "n_transitions": 0}

    prev = valid.shift(1)
    changed = valid.ne(prev) & prev.notna()
    pairs = pd.DataFrame({"from": prev[changed], "to": valid[changed]})
    present = sorted(valid.unique().tolist())

    counts: dict[str, dict[str, int]] = {
        src: {dst: 0 for dst in present} for src in present
    }
    for (src, dst), n in pairs.groupby(["from", "to"]).size().items():
        counts[str(src)][str(dst)] = int(n)

    probabilities: dict[str, dict[str, float]] = {}
    for src, row in counts.items():
        total = sum(row.values())
        probabilities[src] = {
            dst: round(n / total, 4) if total else 0.0 for dst, n in row.items()
        }

    return {
        "counts": counts,
        "probabilities": probabilities,
        "n_transitions": int(len(pairs)),
    }


def regime_summary(labeled: pd.DataFrame) -> dict[str, Any]:
    """Ringkasan lengkap siap-JSON: distribusi, durasi, transisi."""
    return {
        "distribution": regime_distribution(labeled),
        "run_lengths": regime_run_lengths(labeled),
        "transitions": regime_transition_stats(labeled),
    }


def regime_frame_only(labeled: pd.DataFrame) -> pd.DataFrame:
    """Bar dengan fitur & regime valid (warm-up dibuang)."""
    return drop_feature_warmup(labeled)
