"""Penyimpanan OHLCV lokal (CSV) tanpa database eksternal.

Format kolom: timestamp (epoch milidetik, UTC), open, high, low, close, volume.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
from pathlib import Path

import numpy as np
import pandas as pd

from core.paths import DATA_DIR, ensure_runtime_dirs

logger = logging.getLogger(__name__)

OHLCV_COLUMNS = ["timestamp", "open", "high", "low", "close", "volume"]

# Suffix metadata di samping CSV, mis. ohlcv_BTCUSDT_1h.csv.meta.json
META_SUFFIX = ".meta.json"


def ohlcv_path(symbol: str, timeframe: str, data_dir: Path | None = None) -> Path:
    """Path file CSV untuk simbol/timeframe tertentu."""
    base = Path(data_dir) if data_dir else DATA_DIR
    safe_symbol = symbol.replace("/", "").replace(":", "")
    return base / f"ohlcv_{safe_symbol}_{timeframe}.csv"


def load_ohlcv(path: str | Path) -> pd.DataFrame:
    """Muat CSV OHLCV dan normalisasi tipe data."""
    path = Path(path)
    if not path.exists():
        raise FileNotFoundError(f"Data OHLCV belum tersedia: {path}")
    df = pd.read_csv(path)
    missing = set(OHLCV_COLUMNS) - set(df.columns)
    if missing:
        raise ValueError(f"Kolom OHLCV tidak lengkap pada {path}: {sorted(missing)}")
    df = df[OHLCV_COLUMNS].copy()
    df["timestamp"] = df["timestamp"].astype("int64")
    for col in OHLCV_COLUMNS[1:]:
        df[col] = df[col].astype("float64")
    return normalize_ohlcv(df)


def normalize_ohlcv(df: pd.DataFrame) -> pd.DataFrame:
    """Urutkan, deduplikasi (keep last), dan reset index."""
    out = df.copy()
    out = out.sort_values("timestamp", kind="mergesort").drop_duplicates(
        "timestamp", keep="last"
    )
    return out.reset_index(drop=True)


def save_ohlcv(df: pd.DataFrame, path: str | Path) -> Path:
    """Tulis CSV secara atomik (tmp file lalu replace)."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_suffix(path.suffix + ".tmp")
    normalize_ohlcv(df)[OHLCV_COLUMNS].to_csv(tmp_path, index=False)
    os.replace(tmp_path, path)
    return path


def upsert_ohlcv(new_rows: pd.DataFrame, path: str | Path) -> pd.DataFrame:
    """Gabungkan data baru dengan cache lokal (timestamp sebagai kunci)."""
    path = Path(path)
    if new_rows.empty:
        return load_ohlcv(path) if path.exists() else normalize_ohlcv(new_rows)
    if path.exists():
        existing = load_ohlcv(path)
        merged = pd.concat([existing, new_rows[OHLCV_COLUMNS]], ignore_index=True)
    else:
        merged = normalize_ohlcv(new_rows[OHLCV_COLUMNS])
    merged = normalize_ohlcv(merged)
    save_ohlcv(merged, path)
    logger.info("Cache OHLCV %s: %d bar", path.name, len(merged))
    return merged


def last_timestamp(df: pd.DataFrame) -> int | None:
    if df.empty:
        return None
    return int(df["timestamp"].iloc[-1])


def metadata_path(csv_path: str | Path) -> Path:
    """Path file metadata JSON untuk sebuah CSV OHLCV."""
    path = Path(csv_path)
    return path.with_suffix(path.suffix + META_SUFFIX)


def dataset_hash(df: pd.DataFrame) -> str:
    """SHA-256 deterministik dari isi OHLCV (setelah normalisasi).

    Format baris difiksasi agar hash reproducible lintas mesin/versi pandas.
    """
    norm = normalize_ohlcv(df)
    digest = hashlib.sha256()
    for row in norm[OHLCV_COLUMNS].itertuples(index=False):
        line = (
            f"{int(row.timestamp)},"
            f"{float(row.open):.8f},{float(row.high):.8f},"
            f"{float(row.low):.8f},{float(row.close):.8f},"
            f"{float(row.volume):.8f}\n"
        )
        digest.update(line.encode("ascii"))
    return digest.hexdigest()


def validate_dataset(df: pd.DataFrame, timeframe_ms: int) -> dict[str, object]:
    """Periksa kualitas dataset OHLCV tanpa memodifikasi data.

    Returns:
        Dict berisi jumlah duplikat, gap, bar tidak monoton, bar invalid,
        serta flag ``complete`` (True bila semua pemeriksaan lolos).
    """
    if timeframe_ms <= 0:
        raise ValueError("timeframe_ms harus positif")
    n = int(len(df))
    if n == 0:
        return {
            "bars": 0,
            "duplicates": 0,
            "gaps": 0,
            "missing_bars": 0,
            "max_gap_ms": 0,
            "non_monotonic": 0,
            "invalid_ohlcv": 0,
            "complete": False,
            "start_ms": None,
            "end_ms": None,
        }

    ts = df["timestamp"].to_numpy(dtype="int64")
    duplicates = int(n - len(np.unique(ts)))
    diffs = np.diff(ts)
    non_monotonic = int((diffs <= 0).sum())
    gaps = int((diffs > timeframe_ms).sum())
    missing_bars = int(np.maximum(diffs // timeframe_ms - 1, 0).sum())
    max_gap = int(diffs.max()) if len(diffs) else 0

    prices = df[["open", "high", "low", "close"]].to_numpy(dtype="float64")
    volume = df["volume"].to_numpy(dtype="float64")
    invalid_price = int(
        ((~np.isfinite(prices)).any(axis=1) | (prices <= 0).any(axis=1)).sum()
    )
    invalid_high_low = int((prices[:, 1] < prices[:, 2]).sum())
    invalid_volume = int((~np.isfinite(volume) | (volume < 0)).sum())
    invalid_ohlcv = invalid_price + invalid_high_low + invalid_volume

    complete = (
        duplicates == 0
        and gaps == 0
        and non_monotonic == 0
        and invalid_ohlcv == 0
    )
    return {
        "bars": n,
        "duplicates": duplicates,
        "gaps": gaps,
        "missing_bars": missing_bars,
        "max_gap_ms": max_gap,
        "non_monotonic": non_monotonic,
        "invalid_ohlcv": invalid_ohlcv,
        "complete": bool(complete),
        "start_ms": int(ts[0]),
        "end_ms": int(ts[-1]),
    }


def build_dataset_metadata(
    df: pd.DataFrame,
    *,
    symbol: str,
    timeframe: str,
    timeframe_ms: int,
    source: str,
    extra: dict[str, object] | None = None,
) -> dict[str, object]:
    """Bangun metadata dataset (sumber, rentang UTC, jumlah bar, hash)."""
    validation = validate_dataset(df, timeframe_ms)
    start_ms = validation.get("start_ms")
    end_ms = validation.get("end_ms")

    def _iso(value: object) -> str | None:
        if value is None:
            return None
        return pd.to_datetime(int(value), unit="ms", utc=True).isoformat()

    meta: dict[str, object] = {
        "symbol": symbol,
        "timeframe": timeframe,
        "source": source,
        "bars": int(len(df)),
        "start_ms": start_ms,
        "end_ms": end_ms,
        "start_utc": _iso(start_ms),
        "end_utc": _iso(end_ms),
        "sha256": dataset_hash(df) if len(df) else None,
        "validation": validation,
    }
    if extra:
        meta.update(extra)
    return meta


def write_dataset_metadata(csv_path: str | Path, metadata: dict[str, object]) -> Path:
    """Tulis metadata dataset secara atomik di samping CSV."""
    path = metadata_path(csv_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_suffix(path.suffix + ".tmp")
    tmp_path.write_text(json.dumps(metadata, indent=2, sort_keys=True), encoding="utf-8")
    os.replace(tmp_path, path)
    return path


def load_dataset_metadata(csv_path: str | Path) -> dict[str, object] | None:
    """Muat metadata dataset bila tersedia."""
    path = metadata_path(csv_path)
    if not path.exists():
        return None
    return json.loads(path.read_text(encoding="utf-8"))


def ensure_data_dir() -> None:
    ensure_runtime_dirs()
