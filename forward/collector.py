"""Forward-only OHLCV collector (Track B Stage 8).

Aturan keras:

- Hanya candle **closed** yang disimpan (``timestamp + timeframe_ms <= now``).
- Partisi bulanan immutable: ``data/forward/{tf}/ohlcv_BTCUSDT_{tf}_{YYYYMM}.csv``.
- Bar yang sudah ada tidak pernah ditimpa. Bila exchange mengembalikan nilai
  berbeda untuk timestamp yang sama, itu dicatat sebagai **anomali**, bukan
  ditulis ulang.
- Hanya append bar dengan timestamp lebih besar dari bar terakhir partisi.
- Gap dicatat ke ``gaps.log``; setiap run dicatat ke ``collection_log.jsonl``.
- Memakai CCXT public API tanpa API key; tidak ada order execution.
- Menolak path di luar ``data/forward/`` dan menolak data holdout Stage 4.
"""

from __future__ import annotations

import json
import logging
import math
import os
import time
from dataclasses import dataclass, field
from pathlib import Path

import ccxt
import numpy as np
import pandas as pd

from analysis.mtf import iso_utc, safe_symbol, timeframe_ms
from core.lockfile import FileLock, LockError
from forward import manifest as mf
from market_data.storage import (
    OHLCV_COLUMNS,
    build_dataset_metadata,
    metadata_path,
    save_ohlcv,
)

logger = logging.getLogger(__name__)

FORWARD_TIMEFRAMES = ("1h", "15m", "5m", "1m")
DEFAULT_EXCHANGES = ("binance", "kraken")
DEFAULT_DAYS = {"1h": 180, "15m": 180, "5m": 90, "1m": 90}
MAX_PAGES = 2000
FLOAT_TOLERANCE = 1e-9
PENDING_PARTITION = ".pending-partition.json"
STAGED_PARTITION = ".pending-partition.csv"
COLLECTION_LOCK = ".collector.lock"


class ForwardCollectorError(RuntimeError):
    """Gagal mengambil atau menyimpan data forward."""


@dataclass
class CollectionReport:
    """Ringkasan satu run koleksi untuk satu timeframe."""

    timeframe: str
    source: str
    started_utc: str
    finished_utc: str
    dry_run: bool = False
    requested_since_utc: str | None = None
    fetched_bars: int = 0
    accepted_bars: int = 0
    new_bars: int = 0
    ignored_existing: int = 0
    ignored_older: int = 0
    dropped_in_progress: int = 0
    partitions: list[str] = field(default_factory=list)
    gaps: list[dict[str, object]] = field(default_factory=list)
    anomalies: list[dict[str, object]] = field(default_factory=list)
    errors: list[dict[str, object]] = field(default_factory=list)
    first_bar_utc: str | None = None
    last_bar_utc: str | None = None

    @property
    def integrity_ok(self) -> bool:
        return not self.errors and not self.anomalies

    def as_dict(self) -> dict[str, object]:
        return {
            "timeframe": self.timeframe,
            "source": self.source,
            "started_utc": self.started_utc,
            "finished_utc": self.finished_utc,
            "dry_run": self.dry_run,
            "requested_since_utc": self.requested_since_utc,
            "fetched_bars": self.fetched_bars,
            "accepted_bars": self.accepted_bars,
            "new_bars": self.new_bars,
            "ignored_existing": self.ignored_existing,
            "ignored_older": self.ignored_older,
            "dropped_in_progress": self.dropped_in_progress,
            "partitions": list(self.partitions),
            "gap_count": len(self.gaps),
            "gaps": list(self.gaps),
            "anomaly_count": len(self.anomalies),
            "anomalies": list(self.anomalies),
            "error_count": len(self.errors),
            "errors": list(self.errors),
            "first_bar_utc": self.first_bar_utc,
            "last_bar_utc": self.last_bar_utc,
            "integrity_ok": self.integrity_ok,
        }


class ForwardCollector:
    """Kolektor CCXT publik khusus data forward (append-only)."""

    def __init__(
        self,
        data_dir: str | Path,
        *,
        symbol: str = "BTC/USDT",
        exchange_ids: tuple[str, ...] = DEFAULT_EXCHANGES,
        request_timeout_ms: int = 15_000,
        max_retries: int = 3,
        fetch_limit: int = 1000,
    ) -> None:
        self.data_dir = Path(data_dir)
        self.symbol = symbol
        self.exchange_ids = list(exchange_ids)
        self.request_timeout_ms = int(request_timeout_ms)
        self.max_retries = int(max_retries)
        self.fetch_limit = int(fetch_limit)
        self._exchange: ccxt.Exchange | None = None
        self._active_id: str | None = None

    # ------------------------------------------------------------------ #
    # Exchange lifecycle
    # ------------------------------------------------------------------ #
    def _create_exchange(self, exchange_id: str) -> ccxt.Exchange:
        if not hasattr(ccxt, exchange_id):
            raise ForwardCollectorError(f"Exchange '{exchange_id}' tidak dikenal CCXT")
        exchange = getattr(ccxt, exchange_id)(
            {"enableRateLimit": True, "timeout": self.request_timeout_ms}
        )
        exchange.load_markets()
        return exchange

    def connect(self) -> ccxt.Exchange:
        if self._exchange is not None:
            return self._exchange
        errors: list[str] = []
        for exchange_id in self.exchange_ids:
            try:
                exchange = self._create_exchange(exchange_id)
                if not exchange.has.get("fetchOHLCV"):
                    raise ForwardCollectorError("fetchOHLCV tidak didukung")
                self._exchange = exchange
                self._active_id = exchange_id
                logger.info("Forward collector terhubung ke %s (public API)", exchange_id)
                return exchange
            except Exception as exc:  # noqa: BLE001 - lanjut ke fallback
                errors.append(f"{exchange_id}: {exc}")
                logger.warning("Exchange %s gagal: %s", exchange_id, exc)
        raise ForwardCollectorError("Semua exchange gagal: " + "; ".join(errors))

    @property
    def active_exchange_id(self) -> str | None:
        return self._active_id

    @property
    def source(self) -> str:
        return f"ccxt:{self._active_id or self.exchange_ids[0]}"

    def close(self) -> None:
        self._exchange = None
        self._active_id = None

    def fetch_ohlcv(
        self, timeframe: str, since_ms: int | None = None, limit: int | None = None
    ) -> pd.DataFrame:
        """Ambil satu batch OHLCV publik dengan retry network."""
        exchange = self.connect()
        limit = limit or self.fetch_limit
        last_error: Exception | None = None
        for attempt in range(1, self.max_retries + 1):
            try:
                rows = exchange.fetch_ohlcv(
                    self.symbol, timeframe=timeframe, since=since_ms, limit=limit
                )
                return _rows_to_frame(rows)
            except (ccxt.NetworkError, ccxt.ExchangeNotAvailable) as exc:
                last_error = exc
                wait = min(2**attempt, 10)
                logger.warning(
                    "Fetch %s gagal (percobaan %d/%d): %s. Retry %ss",
                    timeframe,
                    attempt,
                    self.max_retries,
                    exc,
                    wait,
                )
                time.sleep(wait)
        raise ForwardCollectorError(
            f"Gagal fetch {timeframe} setelah {self.max_retries} percobaan: {last_error}"
        )

    # ------------------------------------------------------------------ #
    # Collection
    # ------------------------------------------------------------------ #
    def collect(
        self,
        timeframe: str,
        *,
        days: int | None = None,
        since_ms: int | None = None,
        now_ms: int | None = None,
        dry_run: bool = False,
    ) -> CollectionReport:
        if timeframe not in FORWARD_TIMEFRAMES:
            raise ValueError(f"Timeframe forward tidak didukung: {timeframe}")
        if dry_run:
            return self._collect(timeframe, days=days, since_ms=since_ms, now_ms=now_ms, dry_run=True)
        lock = mf.ensure_forward_path(mf.forward_root(self.data_dir) / COLLECTION_LOCK, self.data_dir)
        try:
            with FileLock(lock):
                self._complete_pending_partition()
                return self._collect(timeframe, days=days, since_ms=since_ms, now_ms=now_ms, dry_run=False)
        except LockError as exc:
            raise ForwardCollectorError("Forward store sedang terkunci atau tidak dapat dikunci") from exc

    def _collect(
        self,
        timeframe: str,
        *,
        days: int | None,
        since_ms: int | None,
        now_ms: int | None,
        dry_run: bool,
    ) -> CollectionReport:
        tf_ms = timeframe_ms(timeframe)
        now_ms = int(now_ms if now_ms is not None else time.time() * 1000)
        started = mf.utc_now()

        resume_ms = self._last_timestamp(timeframe)
        if since_ms is not None:
            start_ms = int(since_ms)
        elif resume_ms is not None:
            # Mulai tepat setelah bar terakhir; partisi immutable tidak diisi ulang.
            start_ms = int(resume_ms) + tf_ms
        else:
            window = int(days if days is not None else DEFAULT_DAYS[timeframe])
            start_ms = now_ms - window * 24 * 3600 * 1000

        report = CollectionReport(
            timeframe=timeframe,
            source=self.source if self._exchange else f"ccxt:{self.exchange_ids[0]}",
            started_utc=started,
            finished_utc=started,
            dry_run=bool(dry_run),
            requested_since_utc=iso_utc(start_ms),
        )
        if start_ms >= now_ms:
            report.finished_utc = mf.utc_now()
            return report

        try:
            raw = self._fetch_range(timeframe, start_ms, now_ms, tf_ms)
        except ForwardCollectorError as exc:
            report.errors.append({"type": "fetch", "message": str(exc)})
            report.finished_utc = mf.utc_now()
            return report

        report.source = self.source
        report.fetched_bars = int(len(raw))
        clean, problems, in_progress = validate_candles(raw, tf_ms, now_ms=now_ms)
        report.errors.extend(problems)
        report.dropped_in_progress = in_progress
        report.accepted_bars = int(len(clean))
        if clean.empty:
            report.finished_utc = mf.utc_now()
            if not dry_run:
                self._log_run(report)
            return report
        try:
            mf.assert_not_holdout(clean)
        except ValueError as exc:
            report.errors.append({"type": "holdout", "message": str(exc)})
            report.finished_utc = mf.utc_now()
            if not dry_run:
                self._log_run(report)
            return report
        report.first_bar_utc = iso_utc(int(clean["timestamp"].iloc[0]))
        report.last_bar_utc = iso_utc(int(clean["timestamp"].iloc[-1]))

        collected_at = mf.utc_now()
        for month, chunk in clean.groupby(
            pd.to_datetime(clean["timestamp"], unit="ms", utc=True).dt.strftime("%Y%m")
        ):
            part = self._store_partition(
                chunk, timeframe, tf_ms, report.source, collected_at,
                watermark=resume_ms, dry_run=dry_run, report=report,
            )
            if part is not None:
                report.partitions.append(part)
                resume_ms = int(chunk["timestamp"].iloc[-1])

        report.finished_utc = mf.utc_now()
        if not dry_run:
            self._log_run(report)
        return report

    def collect_all(
        self,
        *,
        days_by_timeframe: dict[str, int] | None = None,
        now_ms: int | None = None,
        dry_run: bool = False,
    ) -> list[CollectionReport]:
        days_map = dict(DEFAULT_DAYS)
        if days_by_timeframe:
            days_map.update({k: int(v) for k, v in days_by_timeframe.items()})
        reports: list[CollectionReport] = []
        try:
            for timeframe in FORWARD_TIMEFRAMES:
                reports.append(
                    self.collect(
                        timeframe,
                        days=days_map.get(timeframe),
                        now_ms=now_ms,
                        dry_run=dry_run,
                    )
                )
        finally:
            self.close()
        return reports

    # ------------------------------------------------------------------ #
    # Internal helpers
    # ------------------------------------------------------------------ #
    def _fetch_range(
        self, timeframe: str, start_ms: int, now_ms: int, tf_ms: int
    ) -> pd.DataFrame:
        frames: list[pd.DataFrame] = []
        cursor = int(start_ms)
        pages = 0
        while cursor < now_ms and pages < MAX_PAGES:
            batch = self.fetch_ohlcv(timeframe, since_ms=cursor)
            pages += 1
            if batch.empty:
                break
            timestamps = pd.to_numeric(batch["timestamp"], errors="coerce")
            valid = _valid_timestamps(timestamps)
            in_range = valid & timestamps.le(now_ms)
            # Keep malformed rows for validation, but never use them as a cursor.
            frames.append(batch[~valid | in_range])
            if not in_range.any():
                break
            next_cursor = int(timestamps[in_range].max()) + tf_ms
            if next_cursor <= cursor:
                break
            cursor = next_cursor
        if pages >= MAX_PAGES:
            logger.warning("Batas %d halaman tercapai untuk %s", MAX_PAGES, timeframe)
        if not frames:
            return pd.DataFrame(columns=OHLCV_COLUMNS)
        return pd.concat(frames, ignore_index=True)

    def _partition_paths(self, timeframe: str) -> list[Path]:
        directory = mf.ensure_forward_path(mf.timeframe_dir(self.data_dir, timeframe), self.data_dir)
        if not directory.exists():
            return []
        pattern = f"ohlcv_{safe_symbol(self.symbol)}_{timeframe}_*.csv"
        return sorted(directory.glob(pattern))

    def _last_timestamp(self, timeframe: str) -> int | None:
        paths = self._partition_paths(timeframe)
        if not paths:
            return None
        last = mf.load_partition(mf.ensure_forward_path(paths[-1], self.data_dir))
        if last.empty:
            return None
        return int(last["timestamp"].iloc[-1])

    def _store_partition(
        self,
        chunk: pd.DataFrame,
        timeframe: str,
        tf_ms: int,
        source: str,
        collected_at: str,
        *,
        watermark: int | None,
        dry_run: bool,
        report: CollectionReport,
    ) -> str | None:
        first_ts = int(chunk["timestamp"].iloc[0])
        path = mf.ensure_forward_path(
            mf.partition_path(self.data_dir, self.symbol, timeframe, first_ts),
            self.data_dir,
        )
        existing = mf.load_partition(path)
        if not existing.empty:
            mf.assert_not_holdout(existing)

        if existing.empty:
            new_rows = chunk
            prev_last = None
        else:
            prev_last = int(existing["timestamp"].iloc[-1])
            overlapping = chunk[chunk["timestamp"] <= prev_last]
            report.ignored_existing += int(len(overlapping))
            report.ignored_older += int(
                (overlapping["timestamp"] < int(existing["timestamp"].iloc[0])).sum()
            )
            report.anomalies.extend(
                _compare_overlap(existing, overlapping, timeframe, collected_at)
            )
            new_rows = chunk[chunk["timestamp"] > prev_last]

        if watermark is not None:
            historical = new_rows["timestamp"] <= watermark
            ignored = int(historical.sum())
            report.ignored_existing += ignored
            report.ignored_older += ignored
            new_rows = new_rows[~historical]

        if new_rows.empty:
            return None
        report.new_bars += int(len(new_rows))

        merged = pd.concat([existing, new_rows[OHLCV_COLUMNS]], ignore_index=True)
        merged = merged.sort_values("timestamp").drop_duplicates("timestamp", keep="last")
        merged = merged.reset_index(drop=True)

        gap_records = mf.count_gaps(merged, tf_ms, after_ts=prev_last)
        if prev_last is None and watermark is not None:
            boundary = pd.DataFrame({"timestamp": [watermark, int(new_rows["timestamp"].iloc[0])]})
            gap_records = mf.count_gaps(boundary, tf_ms) + gap_records
        for record in gap_records:
            record["timeframe"] = timeframe
            record["partition"] = path.name
            record["after_utc"] = iso_utc(record["after_ms"])
            record["before_utc"] = iso_utc(record["before_ms"])
            record["detected_at_utc"] = collected_at
        report.gaps.extend(gap_records)

        if dry_run:
            return path.name

        metadata = build_dataset_metadata(
            merged,
            symbol=self.symbol,
            timeframe=timeframe,
            timeframe_ms=tf_ms,
            source=source,
            extra={
                "forward_only": True,
                "partition": path.name,
                "collected_at_utc": collected_at,
                "schema_version": mf.SCHEMA_VERSION,
            },
        )
        staged = mf.ensure_forward_path(path.with_name(STAGED_PARTITION), self.data_dir)
        mf.ensure_forward_path(staged.with_suffix(staged.suffix + ".tmp"), self.data_dir)
        save_ohlcv(merged, staged)
        receipt = {
            "before": mf.file_sha256(path) if path.exists() else None,
            "after": mf.file_sha256(staged),
            "metadata": metadata,
            "gaps": gap_records,
        }
        mf.write_json(self._pending_path(), receipt)
        self._complete_pending_partition()
        return path.name

    def _pending_path(self) -> Path:
        return mf.ensure_forward_path(mf.forward_root(self.data_dir) / PENDING_PARTITION, self.data_dir)

    def _complete_pending_partition(self) -> None:
        """Replay a recorded partition commit while holding the collection lock."""
        receipt_path = self._pending_path()
        if not receipt_path.exists():
            return
        receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
        metadata = receipt["metadata"]
        timeframe = metadata["timeframe"]
        symbol = metadata["symbol"]
        filename = metadata["partition"]
        if timeframe not in FORWARD_TIMEFRAMES or filename != mf.partition_name(
            symbol, timeframe, metadata["start_ms"]
        ):
            raise ForwardCollectorError("Partisi tidak sesuai dengan jurnal koleksi")
        manifest = mf.load_manifest(self.data_dir, symbol)
        if not mf.verify_chain(manifest)["ok"]:
            raise ForwardCollectorError("Manifest forward tidak konsisten; commit partisi ditahan")
        path = mf.ensure_forward_path(mf.timeframe_dir(self.data_dir, timeframe) / filename, self.data_dir)
        staged = mf.ensure_forward_path(path.with_name(STAGED_PARTITION), self.data_dir)
        current = mf.file_sha256(path) if path.exists() else None
        if current != receipt["after"]:
            if (
                current != receipt["before"]
                or not staged.is_file()
                or mf.file_sha256(staged) != receipt["after"]
            ):
                raise ForwardCollectorError("File partisi tidak sesuai dengan jurnal koleksi")
            os.replace(staged, path)
        mf.write_json(mf.ensure_forward_path(metadata_path(path), self.data_dir), metadata)
        mf.update_partition_entry(
            manifest,
            timeframe=timeframe,
            filename=filename,
            content_sha256=metadata["sha256"],
            file_sha256_value=receipt["after"],
            bars=metadata["bars"],
            start_utc=metadata["start_utc"],
            end_utc=metadata["end_utc"],
            source=metadata["source"],
            collected_at_utc=metadata["collected_at_utc"],
        )
        manifest["symbol"] = symbol
        manifest["updated_at_utc"] = metadata["collected_at_utc"]
        mf.rebuild_chain(manifest)
        mf.save_manifest(self.data_dir, manifest)
        mf.append_gap_records(self.data_dir, receipt["gaps"])
        receipt_path.unlink()

    def _log_run(self, report: CollectionReport) -> None:
        record = {
            "schema_version": mf.SCHEMA_VERSION,
            "event": "collect",
            "symbol": self.symbol,
            **report.as_dict(),
        }
        mf.append_collection_log(self.data_dir, record)


def _valid_timestamps(timestamps: pd.Series) -> pd.Series:
    in_bounds = timestamps.between(0, pd.Timestamp.max.value // 1_000_000)
    return in_bounds & timestamps.where(in_bounds).mod(1).eq(0)


def validate_candles(
    df: pd.DataFrame, tf_ms: int, *, now_ms: int | None = None
) -> tuple[pd.DataFrame, list[dict[str, object]], int]:
    """Validasi batch OHLCV: tipe, nilai invalid, candle in-progress, duplikat.

    Returns:
        ``(frame_bersih, daftar_problem, jumlah_in_progress)``.
    """
    problems: list[dict[str, object]] = []
    in_progress = 0
    if df.empty:
        return pd.DataFrame(columns=OHLCV_COLUMNS), problems, in_progress
    work = df[OHLCV_COLUMNS].copy()
    work["timestamp"] = pd.to_numeric(work["timestamp"], errors="coerce")
    for column in OHLCV_COLUMNS[1:]:
        work[column] = pd.to_numeric(work[column], errors="coerce")
    missing = work[OHLCV_COLUMNS].isna().any(axis=1)
    if missing.any():
        problems.append({"type": "nan_rows", "count": int(missing.sum())})
        work = work[~missing]
    nonfinite = ~np.isfinite(work[OHLCV_COLUMNS]).all(axis=1)
    if nonfinite.any():
        problems.append({"type": "non_finite_rows", "count": int(nonfinite.sum())})
        work = work[~nonfinite]
    invalid_ts = ~_valid_timestamps(work["timestamp"])
    if invalid_ts.any():
        problems.append({"type": "invalid_timestamp", "count": int(invalid_ts.sum())})
        work = work[~invalid_ts]
    if work.empty:
        return pd.DataFrame(columns=OHLCV_COLUMNS), problems, in_progress
    work["timestamp"] = work["timestamp"].astype("int64")
    price_cols = ["open", "high", "low", "close"]
    invalid = (
        (work[price_cols] <= 0).any(axis=1)
        | (work["high"] < work["low"])
        | (work["close"] > work["high"])
        | (work["close"] < work["low"])
        | (work["open"] > work["high"])
        | (work["open"] < work["low"])
        | (work["volume"] < 0)
    )
    if invalid.any():
        problems.append({"type": "invalid_ohlcv", "count": int(invalid.sum())})
        work = work[~invalid]
    if now_ms is not None and not work.empty:
        forming = work["timestamp"] + tf_ms > now_ms
        in_progress = int(forming.sum())
        if in_progress:
            work = work[~forming]
    work = work.sort_values("timestamp", kind="stable").drop_duplicates("timestamp", keep="last")
    return work.reset_index(drop=True), problems, in_progress


def _compare_overlap(
    existing: pd.DataFrame, incoming: pd.DataFrame, timeframe: str, detected_at: str
) -> list[dict[str, object]]:
    """Deteksi timestamp sama dengan nilai OHLCV berbeda (tanpa menimpa)."""
    if incoming.empty:
        return []
    reference = existing.set_index("timestamp")
    anomalies: list[dict[str, object]] = []
    for row in incoming.itertuples(index=False):
        ts = int(row.timestamp)
        if ts not in reference.index:
            continue
        old = reference.loc[ts]
        values = {
            "open": row.open,
            "high": row.high,
            "low": row.low,
            "close": row.close,
            "volume": row.volume,
        }
        for column in OHLCV_COLUMNS[1:]:
            old_value = float(old[column])
            new_value = float(values[column])
            if not math.isclose(old_value, new_value, rel_tol=FLOAT_TOLERANCE, abs_tol=FLOAT_TOLERANCE):
                anomalies.append(
                    {
                        "timeframe": timeframe,
                        "timestamp": ts,
                        "timestamp_utc": iso_utc(ts),
                        "field": column,
                        "stored": old_value,
                        "incoming": new_value,
                        "action": "KEEP_STORED",
                        "detected_at_utc": detected_at,
                    }
                )
    return anomalies


def verify_forward_store(data_dir: str | Path, symbol: str = "BTC/USDT") -> dict[str, object]:
    """Verifikasi hash chain manifest + integritas file partisi."""
    manifest = mf.load_manifest(data_dir, symbol)
    chain = mf.verify_chain(manifest)
    files = mf.verify_files(manifest, data_dir)
    pending = mf.ensure_forward_path(mf.forward_root(data_dir) / PENDING_PARTITION, data_dir).exists()
    return {
        "chain": chain,
        "files": files,
        "pending_write": pending,
        "ok": bool(chain.get("ok") and files.get("ok") and not pending),
        "timeframes": sorted(manifest.get("timeframes") or {}),
    }


def store_summary(data_dir: str | Path, symbol: str = "BTC/USDT") -> dict[str, object]:
    """Ringkasan isi forward store (tanpa fetch jaringan)."""
    manifest = mf.load_manifest(data_dir, symbol)
    timeframes: dict[str, object] = {}
    for timeframe, bucket in (manifest.get("timeframes") or {}).items():
        files = list(bucket.get("files", []))
        starts = [f.get("start_utc") for f in files if f.get("start_utc")]
        ends = [f.get("end_utc") for f in files if f.get("end_utc")]
        timeframes[timeframe] = {
            "partitions": len(files),
            "bars": int(sum(int(f.get("bars", 0)) for f in files)),
            "start_utc": min(starts) if starts else None,
            "end_utc": max(ends) if ends else None,
            "sources": sorted({str(f.get("source")) for f in files if f.get("source")}),
            "files": [str(f.get("name")) for f in files],
        }
    files = mf.verify_files(manifest, data_dir)
    return {
        "schema_version": manifest.get("schema_version"),
        "symbol": manifest.get("symbol"),
        "updated_at_utc": manifest.get("updated_at_utc"),
        "timeframes": timeframes,
        "chain": mf.verify_chain(manifest),
        "verification": {"files": files, "ok": bool(files.get("ok"))},
    }


def render_report(
    summary: dict[str, object],
    *,
    reports: list[CollectionReport] | None = None,
    disclaimer: str = "",
) -> str:
    """Laporan markdown Track B (deliverable riset)."""
    lines: list[str] = []
    lines.append("# Stage 8 — Forward Data Collection (Track B)")
    lines.append("")
    if disclaimer:
        lines.append(f"> {disclaimer}")
        lines.append("")
    chain = summary.get("chain") or {}
    timeframes = summary.get("timeframes") or {}

    lines.append("## 1. Ringkasan")
    lines.append("")
    lines.append(f"- Schema: `{summary.get('schema_version')}`")
    lines.append(f"- Symbol: `{summary.get('symbol')}`")
    lines.append(f"- Manifest diperbarui (UTC): `{summary.get('updated_at_utc')}`")
    lines.append(f"- Hash chain: {'OK' if chain.get('ok') else 'TIDAK VALID'} "
                 f"({chain.get('entries')} entri, root `{str(chain.get('root'))[:16]}`)")
    lines.append(f"- Timeframe tersedia: {', '.join(sorted(timeframes)) or 'belum ada'}")
    lines.append("")

    lines.append("## 2. Status per timeframe")
    lines.append("")
    lines.append("| TF | Partisi | Bar | Mulai (UTC) | Terakhir (UTC) | Sumber |")
    lines.append("|---|---|---|---|---|---|")
    for timeframe in FORWARD_TIMEFRAMES:
        info = timeframes.get(timeframe)
        if not info:
            lines.append(f"| {timeframe} | 0 | 0 | - | - | - |")
            continue
        sources = ", ".join(info.get("sources") or [])
        lines.append(
            f"| {timeframe} | {info.get('partitions')} | {info.get('bars')} | "
            f"{info.get('start_utc') or '-'} | {info.get('end_utc') or '-'} | {sources or '-'} |"
        )
    lines.append("")

    verification = summary.get("verification") or {}
    if verification:
        files = verification.get("files") or {}
        lines.append("## 3. Verifikasi integritas file")
        lines.append("")
        lines.append(f"- File diperiksa: {files.get('checked')}")
        lines.append(f"- Mismatch sha256: {len(files.get('mismatched') or [])}")
        lines.append(f"- File hilang: {len(files.get('missing') or [])}")
        lines.append(f"- Hasil: {'OK' if verification.get('ok') else 'PERLU DIPERIKSA'}")
        lines.append("")

    if reports:
        lines.append("## 4. Run koleksi")
        lines.append("")
        lines.append("| TF | Fetch | Diterima | Baru | Existing | Lebih tua | In-progress | Gap | Anomali | Error |")
        lines.append("|---|---|---|---|---|---|---|---|---|---|")
        for report in reports:
            lines.append(
                f"| {report.timeframe} | {report.fetched_bars} | {report.accepted_bars} | "
                f"{report.new_bars} | {report.ignored_existing} | {report.ignored_older} | "
                f"{report.dropped_in_progress} | {len(report.gaps)} | "
                f"{len(report.anomalies)} | {len(report.errors)} |"
            )
        lines.append("")
        anomalies = [a for report in reports for a in report.anomalies]
        if anomalies:
            lines.append("### Anomali (stored dipertahankan, tidak ditimpa)")
            lines.append("")
            lines.append("| TF | Waktu (UTC) | Field | Stored | Incoming |")
            lines.append("|---|---|---|---|---|")
            for anomaly in anomalies[:20]:
                lines.append(
                    f"| {anomaly.get('timeframe')} | {anomaly.get('timestamp_utc')} | "
                    f"{anomaly.get('field')} | {anomaly.get('stored')} | "
                    f"{anomaly.get('incoming')} |"
                )
            lines.append("")
        gaps = [g for report in reports for g in report.gaps]
        if gaps:
            lines.append("### Gap baru")
            lines.append("")
            lines.append("| TF | Setelah (UTC) | Sebelum (UTC) | Bar hilang |")
            lines.append("|---|---|---|---|")
            for gap in gaps[:20]:
                lines.append(
                    f"| {gap.get('timeframe')} | {gap.get('after_utc')} | "
                    f"{gap.get('before_utc')} | {gap.get('missing_bars')} |"
                )
            lines.append("")

    lines.append("## 5. Aturan & batasan")
    lines.append("")
    lines.append("- Hanya candle **closed** disimpan (`timestamp + timeframe_ms <= now`).")
    lines.append("- Partisi bulanan immutable di `data/forward/{tf}/`; append-only untuk "
                 "timestamp yang lebih besar dari bar terakhir.")
    lines.append("- Nilai OHLCV yang berbeda untuk timestamp tersimpan dicatat sebagai anomali "
                 "dan **tidak** menimpa data lama.")
    lines.append("- Gap dicatat ke `gaps.log`; setiap run ke `collection_log.jsonl`.")
    lines.append("- Hash chain manifest (`sha256(prev + file_sha256)`) mendeteksi perubahan file "
                 "di luar collector.")
    lines.append("- Data forward terpisah dari dataset development/holdout Stage 4; proteksi "
                 "holdout tetap aktif.")
    lines.append("- Hanya public API CCXT tanpa API key. Tidak ada order execution.")
    lines.append("")

    lines.append("## 6. Reproduksi")
    lines.append("")
    lines.append("```bash")
    lines.append(".venv/bin/python main.py stage8-collect")
    lines.append(".venv/bin/python main.py stage8-collect --verify")
    lines.append(".venv/bin/python main.py stage8-collect --export")
    lines.append("```")
    lines.append("")
    return "\n".join(lines)


def _rows_to_frame(rows: list[list[float]]) -> pd.DataFrame:
    return pd.DataFrame(rows, columns=OHLCV_COLUMNS)
