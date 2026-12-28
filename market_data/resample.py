"""Resampling OHLCV kronologis untuk riset multi-timeframe.

Aturan agregasi (tanpa lookahead):
- open   = open bar pertama dalam bucket
- high   = high maksimum
- low    = low minimum
- close  = close bar terakhir
- volume = jumlah volume

Bucket yang tidak tercakup penuh oleh data sumber (candle belum selesai,
mis. bucket terakhir yang sedang berjalan atau bucket awal yang terpotong)
DIBUANG. Dengan demikian tidak ada candle in-progress yang dipakai.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from core.timeframes import TIMEFRAME_MS, timeframe_ms
from market_data.storage import OHLCV_COLUMNS, normalize_ohlcv

_KNOWN_MS = set(TIMEFRAME_MS.values())


def infer_source_timeframe_ms(df: pd.DataFrame) -> int:
    """Infer periode bar sumber dari selisih timestamp minimum yang positif."""
    if len(df) < 2:
        raise ValueError("Butuh minimal 2 bar untuk menginfer source timeframe")
    ts = np.sort(df["timestamp"].to_numpy(dtype="int64"))
    diffs = np.diff(ts)
    positive = diffs[diffs > 0]
    if len(positive) == 0:
        raise ValueError("Timestamp sumber tidak monoton / duplikat total")
    step = int(positive.min())
    if step not in _KNOWN_MS:
        raise ValueError(
            f"Source timeframe tidak dikenal ({step} ms); berikan source_timeframe eksplisit"
        )
    return step


def resample_ohlcv(
    df: pd.DataFrame,
    target_timeframe: str,
    source_timeframe: str | None = None,
) -> pd.DataFrame:
    """Resample OHLCV ke ``target_timeframe`` secara kronologis.

    Args:
        df: DataFrame dengan kolom OHLCV_COLUMNS (timestamp epoch milidetik).
        target_timeframe: timeframe tujuan ("4h", "1d", ...).
        source_timeframe: timeframe sumber; bila None diinfer dari data.

    Returns:
        DataFrame OHLCV dengan timestamp = awal bucket (epoch ms). Bucket yang
        belum lengkap dibuang. ``df.attrs`` memuat ringkasan resampling.

    Raises:
        ValueError: bila target lebih kecil/tidak kelipatan, atau data invalid.
    """
    if target_timeframe not in TIMEFRAME_MS:
        raise ValueError(f"Timeframe target tidak dikenal: {target_timeframe}")

    missing = set(OHLCV_COLUMNS) - set(df.columns)
    if missing:
        raise ValueError(f"Kolom OHLCV tidak lengkap: {sorted(missing)}")

    norm = normalize_ohlcv(df)
    if norm.empty:
        empty = pd.DataFrame(columns=OHLCV_COLUMNS)
        empty["timestamp"] = empty["timestamp"].astype("int64")
        return empty

    src_step = (
        timeframe_ms(source_timeframe)
        if source_timeframe is not None
        else infer_source_timeframe_ms(norm)
    )
    tgt_step = timeframe_ms(target_timeframe)
    if tgt_step < src_step or tgt_step % src_step != 0:
        raise ValueError(
            f"Target {target_timeframe} harus kelipatan >= source ({src_step} ms)"
        )
    bars_per_bucket = tgt_step // src_step

    ts = norm["timestamp"].to_numpy(dtype="int64")
    # Deteksi bucket tidak lengkap dari coverage data.
    data_start = int(ts.min())
    data_end = int(ts.max()) + src_step
    if data_start % src_step != 0:
        raise ValueError("Timestamp sumber tidak sejajar dengan grid timeframe")

    bucket = ts // tgt_step
    bucket_start = bucket * tgt_step

    grouped = norm.assign(_bucket=bucket_start).groupby("_bucket", sort=True)
    agg = grouped.agg(
        open=("open", "first"),
        high=("high", "max"),
        low=("low", "min"),
        close=("close", "last"),
        volume=("volume", "sum"),
    )
    counts = grouped.size()

    out = pd.DataFrame(
        {
            "timestamp": agg.index.to_numpy(dtype="int64"),
            "open": agg["open"].to_numpy(dtype="float64"),
            "high": agg["high"].to_numpy(dtype="float64"),
            "low": agg["low"].to_numpy(dtype="float64"),
            "close": agg["close"].to_numpy(dtype="float64"),
            "volume": agg["volume"].to_numpy(dtype="float64"),
        }
    )

    starts = out["timestamp"].to_numpy(dtype="int64")
    full_cover = (starts >= data_start) & ((starts + tgt_step) <= data_end)
    full_bars = counts.to_numpy(dtype="int64") == bars_per_bucket
    keep = full_cover & full_bars
    dropped = int((~keep).sum())
    out = out.loc[keep].reset_index(drop=True)

    out.attrs = {
        "source_timeframe_ms": int(src_step),
        "target_timeframe": target_timeframe,
        "target_timeframe_ms": int(tgt_step),
        "bars_per_bucket": int(bars_per_bucket),
        "dropped_partial_buckets": dropped,
        "source_bars": int(len(norm)),
        "resampled_bars": int(len(out)),
    }
    return out
