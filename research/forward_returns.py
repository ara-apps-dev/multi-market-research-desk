"""Forward return diagnostik (RESEARCH ONLY — NOT VALIDATED FOR LIVE TRADING).

Forward return adalah observasi diagnostik, bukan bukti return yang dapat
direalisasikan. Definisi default: keputusan dibuat pada close bar ``t``,
entry pada open bar ``t+1``, exit pada close bar ``t+h`` (h = horizon dalam
bar). Horizon panjang saling overlap, sehingga CI dihitung dengan moving-block
bootstrap (block = horizon) dan HAC/Newey-West, bukan standard error naif.

Tidak ada informasi masa depan yang dipakai untuk *keputusan*: kolom forward
return hanya dipakai untuk evaluasi statistik setelah sinyal/regime diketahui.
"""

from __future__ import annotations

from typing import Any, Sequence

import numpy as np
import pandas as pd

from research.edge_statistics import (
    DEFAULT_ALPHA,
    DEFAULT_MIN_SAMPLES,
    DEFAULT_N_BOOT,
    DEFAULT_SEED,
    describe_values,
)

FORWARD_HORIZONS = (1, 3, 6, 12, 24, 48, 72, 168)
BASE_MODES = ("next_open", "close")


def forward_return_frame(
    df: pd.DataFrame,
    horizons: Sequence[int] = FORWARD_HORIZONS,
    base: str = "next_open",
) -> pd.DataFrame:
    """Kolom ``fwd_ret_{h}_pct`` untuk tiap horizon (NaN di ekor data)."""
    if base not in BASE_MODES:
        raise ValueError(f"base tidak dikenal: {base!r} (pilihan: {BASE_MODES})")
    close = df["close"].astype("float64")
    if base == "next_open":
        if "open" not in df.columns:
            raise KeyError("kolom 'open' diperlukan untuk base='next_open'")
        entry = df["open"].astype("float64").shift(-1)
    else:
        entry = close

    out = pd.DataFrame(index=df.index)
    for horizon in horizons:
        h = int(horizon)
        if h < 1:
            raise ValueError(f"horizon harus >= 1, dapat {horizon!r}")
        out[f"fwd_ret_{h}_pct"] = (close.shift(-h) / entry - 1.0) * 100.0
    return out


def attach_forward_returns(
    df: pd.DataFrame,
    horizons: Sequence[int] = FORWARD_HORIZONS,
    base: str = "next_open",
) -> pd.DataFrame:
    """Gabungkan forward return ke salinan ``df`` tanpa mengubah baris."""
    fwd = forward_return_frame(df, horizons=horizons, base=base)
    return pd.concat([df, fwd], axis=1)


def forward_return_horizons(df: pd.DataFrame) -> list[int]:
    """Horizon yang tersedia dari kolom ``fwd_ret_*_pct`` pada ``df``."""
    horizons = []
    for col in df.columns:
        if col.startswith("fwd_ret_") and col.endswith("_pct"):
            try:
                horizons.append(int(col[len("fwd_ret_") : -len("_pct")]))
            except ValueError:
                continue
    return sorted(horizons)


def forward_return_stats(
    values: pd.Series | np.ndarray,
    horizon: int,
    *,
    n_boot: int = DEFAULT_N_BOOT,
    alpha: float = DEFAULT_ALPHA,
    seed: int = DEFAULT_SEED,
    min_samples: int = DEFAULT_MIN_SAMPLES,
) -> dict[str, Any]:
    """Statistik satu horizon; block bootstrap memakai block = horizon."""
    return describe_values(
        values,
        block_size=max(1, int(horizon)),
        n_boot=n_boot,
        alpha=alpha,
        seed=seed,
        min_samples=min_samples,
    )


def chronological_segments(n_bars: int, n_segments: int = 5) -> np.ndarray:
    """Label segmen kronologis berukuran mendekati sama (0..n_segments-1)."""
    if n_bars <= 0:
        return np.zeros(0, dtype="int64")
    if n_segments < 1:
        raise ValueError("n_segments harus >= 1")
    positions = np.arange(n_bars)
    return (positions * n_segments // n_bars).astype("int64")


def _group_rows(data: pd.DataFrame, group_cols: Sequence[str]) -> list[tuple[dict[str, Any], pd.DataFrame]]:
    if not group_cols:
        return [({}, data)]
    grouped = data.groupby(list(group_cols), dropna=False, observed=True)
    rows = []
    for key, sub in grouped:
        keys = key if isinstance(key, tuple) else (key,)
        rows.append(({col: str(val) for col, val in zip(group_cols, keys)}, sub))
    return rows


def forward_return_table(
    df: pd.DataFrame,
    horizons: Sequence[int] = FORWARD_HORIZONS,
    group_cols: Sequence[str] = ("regime_label",),
    *,
    mask: pd.Series | None = None,
    base: str = "next_open",
    n_boot: int = DEFAULT_N_BOOT,
    alpha: float = DEFAULT_ALPHA,
    seed: int = DEFAULT_SEED,
    min_samples: int = DEFAULT_MIN_SAMPLES,
    require_regime_valid: bool = True,
) -> list[dict[str, Any]]:
    """Tabel statistik forward return per grup (regime/sinyal/segmen/timeframe).

    ``mask`` membatasi observasi (mis. hanya bar dengan sinyal entry True).
    Bar dengan ``regime_valid=False`` (warm-up/gap) selalu dibuang bila kolomnya
    tersedia dan ``require_regime_valid`` aktif.
    """
    enriched = attach_forward_returns(df, horizons=horizons, base=base)
    data = enriched
    if require_regime_valid and "regime_valid" in data.columns:
        data = data.loc[data["regime_valid"].astype(bool)]
    if mask is not None:
        keep = mask.reindex(data.index).fillna(False).astype(bool)
        data = data.loc[keep]

    rows: list[dict[str, Any]] = []
    horizon_list = [int(h) for h in horizons]
    for group_key, sub in _group_rows(data, group_cols):
        for horizon in horizon_list:
            col = f"fwd_ret_{horizon}_pct"
            if col not in sub.columns:
                continue
            stats = forward_return_stats(
                sub[col].dropna(),
                horizon,
                n_boot=n_boot,
                alpha=alpha,
                seed=seed,
                min_samples=min_samples,
            )
            rows.append({"group": dict(group_key), "horizon": horizon, **stats})
    return rows


def forward_return_overall(
    df: pd.DataFrame,
    horizons: Sequence[int] = FORWARD_HORIZONS,
    *,
    mask: pd.Series | None = None,
    base: str = "next_open",
    n_boot: int = DEFAULT_N_BOOT,
    seed: int = DEFAULT_SEED,
    min_samples: int = DEFAULT_MIN_SAMPLES,
) -> list[dict[str, Any]]:
    """Statistik forward return seluruh observasi (tanpa grouping)."""
    return forward_return_table(
        df,
        horizons=horizons,
        group_cols=(),
        mask=mask,
        base=base,
        n_boot=n_boot,
        seed=seed,
        min_samples=min_samples,
    )
