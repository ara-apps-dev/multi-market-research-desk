"""Sinkronisasi multi-timeframe H1/M15/M5/M1 (read-only, closed candles only).

Sumber data: ``data/forward/{timeframe}/`` (Track B). Tidak pernah membaca
dataset development/holdout Stage 4 dan tidak pernah menulis ke sana.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import pandas as pd

from market_data.storage import OHLCV_COLUMNS, dataset_hash, load_ohlcv, normalize_ohlcv

MTF_TIMEFRAMES = ("1h", "15m", "5m", "1m")
TF_MS = {"1m": 60_000, "5m": 300_000, "15m": 900_000, "1h": 3_600_000}
STALENESS_MS = {"1m": 600_000, "5m": 1_800_000, "15m": 3_600_000, "1h": 9_000_000}
DISPLAY = {"1h": "H1", "15m": "M15", "5m": "M5", "1m": "M1"}
FORWARD_DIRNAME = "forward"


def timeframe_ms(timeframe: str) -> int:
    if timeframe not in TF_MS:
        raise ValueError(f"Timeframe tidak didukung Stage 8: {timeframe}")
    return TF_MS[timeframe]


def safe_symbol(symbol: str) -> str:
    return symbol.replace("/", "").replace(":", "")


def forward_root(data_dir: str | Path) -> Path:
    return Path(data_dir) / FORWARD_DIRNAME


def timeframe_dir(data_dir: str | Path, timeframe: str) -> Path:
    return forward_root(data_dir) / timeframe


def list_partitions(data_dir: str | Path, symbol: str, timeframe: str) -> list[Path]:
    directory = timeframe_dir(data_dir, timeframe)
    if not directory.exists():
        return []
    return sorted(directory.glob(f"ohlcv_{safe_symbol(symbol)}_{timeframe}_*.csv"))


def empty_frame() -> pd.DataFrame:
    return pd.DataFrame(
        {
            "timestamp": pd.Series(dtype="int64"),
            "open": pd.Series(dtype="float64"),
            "high": pd.Series(dtype="float64"),
            "low": pd.Series(dtype="float64"),
            "close": pd.Series(dtype="float64"),
            "volume": pd.Series(dtype="float64"),
        }
    )


def load_timeframe(data_dir: str | Path, symbol: str, timeframe: str) -> pd.DataFrame:
    """Gabungkan seluruh partisi forward untuk satu timeframe."""
    frames = [load_ohlcv(path) for path in list_partitions(data_dir, symbol, timeframe)]
    if not frames:
        return empty_frame()
    merged = pd.concat([f[OHLCV_COLUMNS] for f in frames], ignore_index=True)
    return normalize_ohlcv(merged)


def iso_utc(ms: int | None) -> str | None:
    if ms is None:
        return None
    return pd.to_datetime(int(ms), unit="ms", utc=True).isoformat()


def resolve_cutoff(frames: dict[str, pd.DataFrame], asof: str | None) -> int:
    """Tentukan cutoff epoch-ms; hanya candle yang sudah closed yang dipakai."""
    if asof and asof.lower() != "last":
        stamp = pd.Timestamp(asof)
        if stamp.tzinfo is None:
            stamp = stamp.tz_localize("UTC")
        return int(stamp.tz_convert("UTC").value // 1_000_000)
    latest = [
        int(df["timestamp"].iloc[-1]) + timeframe_ms(tf)
        for tf, df in frames.items()
        if not df.empty
    ]
    if not latest:
        raise FileNotFoundError(
            "Tidak ada data forward. Jalankan 'stage8-collect' terlebih dahulu."
        )
    return max(latest)


def closed_frame(df: pd.DataFrame, timeframe: str, cutoff_ms: int) -> pd.DataFrame:
    """Buang candle yang belum closed pada cutoff (anti lookahead)."""
    if df.empty:
        return df
    limit = cutoff_ms - timeframe_ms(timeframe)
    return df[df["timestamp"] <= limit].reset_index(drop=True)


@dataclass
class MTFContext:
    symbol: str
    cutoff_ms: int
    data_dir: str
    frames: dict[str, pd.DataFrame]

    @property
    def asof_utc(self) -> str | None:
        return iso_utc(self.cutoff_ms)

    def last_ts(self, timeframe: str) -> int | None:
        df = self.frames.get(timeframe)
        if df is None or df.empty:
            return None
        return int(df["timestamp"].iloc[-1])

    def last_close(self, timeframe: str) -> float | None:
        df = self.frames.get(timeframe)
        if df is None or df.empty:
            return None
        return float(df["close"].iloc[-1])

    def closed_through_ms(self, timeframe: str) -> int | None:
        ts = self.last_ts(timeframe)
        if ts is None:
            return None
        return ts + timeframe_ms(timeframe)

    def age_ms(self, timeframe: str) -> int | None:
        closed_through = self.closed_through_ms(timeframe)
        if closed_through is None:
            return None
        return self.cutoff_ms - closed_through

    def stale(self, timeframe: str) -> bool:
        age = self.age_ms(timeframe)
        if age is None:
            return True
        return age > STALENESS_MS[timeframe]

    def data_hash(self, timeframe: str) -> str | None:
        df = self.frames.get(timeframe)
        if df is None or df.empty:
            return None
        return dataset_hash(df)

    def info(self) -> dict[str, dict[str, object]]:
        out: dict[str, dict[str, object]] = {}
        for tf in MTF_TIMEFRAMES:
            df = self.frames.get(tf, empty_frame())
            out[tf] = {
                "display": DISPLAY[tf],
                "bars": int(len(df)),
                "last_ts": self.last_ts(tf),
                "last_ts_utc": iso_utc(self.last_ts(tf)),
                "last_close": self.last_close(tf),
                "closed_through_utc": iso_utc(self.closed_through_ms(tf)),
                "age_ms": self.age_ms(tf),
                "stale": self.stale(tf),
                "sha256": self.data_hash(tf),
            }
        return out

    def is_partial(self) -> bool:
        return any(self.stale(tf) for tf in MTF_TIMEFRAMES)

    def price(self) -> float | None:
        """Harga acuan: close M1 terakhir bila ada, selain itu H1."""
        return self.last_close("1m") or self.last_close("1h")


def build_context(
    data_dir: str | Path,
    symbol: str = "BTC/USDT",
    asof: str | None = None,
) -> MTFContext:
    frames = {
        tf: load_timeframe(data_dir, symbol, tf)
        for tf in MTF_TIMEFRAMES
    }
    if all(df.empty for df in frames.values()):
        raise FileNotFoundError(
            "Data forward kosong. Jalankan 'stage8-collect' untuk mengunduh "
            "OHLCV publik 1m/5m/15m/1h."
        )
    cutoff = resolve_cutoff(frames, asof)
    clipped = {tf: closed_frame(df, tf, cutoff) for tf, df in frames.items()}
    return MTFContext(
        symbol=symbol,
        cutoff_ms=cutoff,
        data_dir=str(Path(data_dir)),
        frames=clipped,
    )


def bucket_floor(ts_ms: int, timeframe: str) -> int:
    step = timeframe_ms(timeframe)
    return int(ts_ms // step * step)
