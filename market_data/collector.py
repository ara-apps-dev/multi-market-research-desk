"""Kolektor market data BTC memakai CCXT public API.

Tidak memakai API key dan tidak pernah mengirim order. Untuk exchange yang
memblokir wilayah tertentu, collector mencoba fallback exchange publik.
"""

from __future__ import annotations

import logging
import time
from datetime import datetime, timezone
from pathlib import Path

import ccxt
import pandas as pd

from core.config import MarketConfig
from market_data.storage import (
    OHLCV_COLUMNS,
    build_dataset_metadata,
    load_ohlcv,
    ohlcv_path,
    upsert_ohlcv,
    write_dataset_metadata,
)

logger = logging.getLogger(__name__)


class MarketDataError(RuntimeError):
    """Gagal mengambil data market dari seluruh exchange yang dicoba."""


class MarketDataCollector:
    """Wrapper tipis CCXT untuk OHLCV publik (tanpa API key)."""

    def __init__(self, config: MarketConfig, data_dir: Path | None = None) -> None:
        self.config = config
        self.data_dir = data_dir
        self.exchange_ids = [config.exchange_id, *config.fallback_exchange_ids]
        self._exchange: ccxt.Exchange | None = None
        self._active_id: str | None = None

    # ------------------------------------------------------------------ #
    # Exchange lifecycle
    # ------------------------------------------------------------------ #
    def _create_exchange(self, exchange_id: str) -> ccxt.Exchange:
        if not hasattr(ccxt, exchange_id):
            raise MarketDataError(f"Exchange '{exchange_id}' tidak dikenal CCXT")
        exchange = getattr(ccxt, exchange_id)(
            {
                "enableRateLimit": True,
                "timeout": self.config.request_timeout_ms,
            }
        )
        exchange.load_markets()
        return exchange

    def connect(self) -> ccxt.Exchange:
        """Hubungkan ke exchange publik pertama yang bisa dipakai."""
        if self._exchange is not None:
            return self._exchange
        errors: list[str] = []
        for exchange_id in self.exchange_ids:
            try:
                exchange = self._create_exchange(exchange_id)
                if not exchange.has.get("fetchOHLCV"):
                    raise MarketDataError("fetchOHLCV tidak didukung")
                self._exchange = exchange
                self._active_id = exchange_id
                logger.info("Terhubung ke %s (public API)", exchange_id)
                return exchange
            except Exception as exc:  # noqa: BLE001 - lanjut ke fallback
                errors.append(f"{exchange_id}: {exc}")
                logger.warning("Exchange %s gagal: %s", exchange_id, exc)
        raise MarketDataError("Semua exchange gagal: " + "; ".join(errors))

    @property
    def active_exchange_id(self) -> str | None:
        return self._active_id

    def close(self) -> None:
        self._exchange = None
        self._active_id = None

    # ------------------------------------------------------------------ #
    # Fetching
    # ------------------------------------------------------------------ #
    def fetch_ohlcv(
        self, since_ms: int | None = None, limit: int | None = None
    ) -> pd.DataFrame:
        """Ambil satu batch OHLCV. Mengembalikan DataFrame kolom standar."""
        exchange = self.connect()
        limit = limit or self.config.fetch_limit
        last_error: Exception | None = None
        for attempt in range(1, self.config.max_retries + 1):
            try:
                rows = exchange.fetch_ohlcv(
                    self.config.symbol, timeframe=self.config.timeframe, since=since_ms, limit=limit
                )
                return _rows_to_frame(rows)
            except (ccxt.NetworkError, ccxt.ExchangeNotAvailable) as exc:
                last_error = exc
                wait = min(2**attempt, 10)
                logger.warning("Fetch OHLCV gagal (percobaan %d/%d): %s. Retry %ss", attempt, self.config.max_retries, exc, wait)
                time.sleep(wait)
        raise MarketDataError(f"Gagal fetch OHLCV setelah {self.config.max_retries} percobaan: {last_error}")

    def fetch_history(
        self,
        days: int | None = None,
        now_ms: int | None = None,
        since_ms: int | None = None,
    ) -> pd.DataFrame:
        """Ambil riwayat OHLCV dengan pagination ke belakang.

        ``since_ms`` (opsional) memaksa titik awal eksplisit agar eksperimen
        dapat direproduksi tanpa bergantung pada jam saat ini.
        """
        days = days or self.config.history_days
        now_ms = now_ms if now_ms is not None else int(time.time() * 1000)
        start_ms = since_ms if since_ms is not None else now_ms - days * 24 * 3600 * 1000

        frames: list[pd.DataFrame] = []
        cursor = start_ms
        while cursor < now_ms:
            batch = self.fetch_ohlcv(since_ms=cursor, limit=self.config.fetch_limit)
            if batch.empty:
                break
            frames.append(batch)
            next_cursor = int(batch["timestamp"].iloc[-1]) + 1
            if next_cursor <= cursor:
                break
            cursor = next_cursor
        if not frames:
            return pd.DataFrame(columns=OHLCV_COLUMNS)
        history = pd.concat(frames, ignore_index=True)
        history = history[history["timestamp"] <= now_ms]
        return history.drop_duplicates("timestamp", keep="last").sort_values("timestamp").reset_index(drop=True)

    def update_cache(self, days: int | None = None, full_refresh: bool = False) -> pd.DataFrame:
        """Perbarui cache CSV lokal, incremental bila memungkinkan."""
        path = self.local_path()
        if full_refresh or not path.exists():
            history = self.fetch_history(days=days)
        else:
            existing = load_ohlcv(path)
            last_ts = int(existing["timestamp"].iloc[-1])
            # Mulai satu bar sebelum bar terakhir agar bar yang belum closed ter-update.
            timeframe_ms = _timeframe_to_ms(self.config.timeframe)
            since = max(last_ts - timeframe_ms, 0)
            fresh = self.fetch_ohlcv(since_ms=since, limit=self.config.fetch_limit)
            # Buang candle yang belum selesai (open time + timeframe > sekarang).
            now_ms = int(time.time() * 1000)
            fresh = fresh[fresh["timestamp"] + timeframe_ms <= now_ms]
            history = pd.concat([existing, fresh], ignore_index=True)
        merged = upsert_ohlcv(history, path)

        # Simpan metadata sumber/rentang/hash agar eksperimen reproducible.
        source = f"ccxt:{self.active_exchange_id or self.config.exchange_id}"
        metadata = build_dataset_metadata(
            merged,
            symbol=self.config.symbol,
            timeframe=self.config.timeframe,
            timeframe_ms=_timeframe_to_ms(self.config.timeframe),
            source=source,
            extra={
                "days_requested": days,
                "full_refresh": bool(full_refresh),
                "generated_at_utc": datetime.now(timezone.utc).isoformat(),
            },
        )
        write_dataset_metadata(path, metadata)
        logger.info(
            "Metadata dataset %s: %d bar, sumber=%s, hash=%s",
            path.name,
            len(merged),
            source,
            str(metadata.get("sha256"))[:12],
        )
        return merged

    def local_path(self) -> Path:
        return ohlcv_path(self.config.symbol, self.config.timeframe, self.data_dir)


def _rows_to_frame(rows: list[list[float]]) -> pd.DataFrame:
    if not rows:
        return pd.DataFrame(columns=OHLCV_COLUMNS)
    df = pd.DataFrame(rows, columns=OHLCV_COLUMNS)
    df["timestamp"] = df["timestamp"].astype("int64")
    return df


_TIMEFRAME_MS = {
    "1m": 60_000,
    "3m": 180_000,
    "5m": 300_000,
    "15m": 900_000,
    "30m": 1_800_000,
    "1h": 3_600_000,
    "2h": 7_200_000,
    "4h": 14_400_000,
    "6h": 21_600_000,
    "8h": 28_800_000,
    "12h": 43_200_000,
    "1d": 86_400_000,
    "1w": 604_800_000,
}


def _timeframe_to_ms(timeframe: str) -> int:
    if timeframe not in _TIMEFRAME_MS:
        raise ValueError(f"Timeframe tidak didukung: {timeframe}")
    return _TIMEFRAME_MS[timeframe]


def timeframe_to_ms(timeframe: str) -> int:
    return _timeframe_to_ms(timeframe)


def to_datetime(ts_ms: int) -> datetime:
    return datetime.fromtimestamp(ts_ms / 1000, tz=timezone.utc)
