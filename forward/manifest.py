"""Manifest forward dataset: hash chain, log gap, log koleksi, guard path.

Track B menyimpan data forward secara terpisah dari dataset development/holdout
Stage 4. Modul ini hanya mengelola metadata dan log; tidak mengubah file OHLCV.

Struktur direktori::

    data/forward/
    ├── manifest.json
    ├── gaps.log
    ├── collection_log.jsonl
    └── {timeframe}/ohlcv_BTCUSDT_{timeframe}_{YYYYMM}.csv[.meta.json]
"""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

from analysis.mtf import MTF_TIMEFRAMES, safe_symbol
from market_data.storage import OHLCV_COLUMNS, load_ohlcv
from research.research_walk_forward import ensure_not_holdout

SCHEMA_VERSION = "stage8-forward-1.0"
MANIFEST_NAME = "manifest.json"
GAPS_LOG = "gaps.log"
COLLECTION_LOG = "collection_log.jsonl"
GENESIS_HASH = "0" * 64


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def forward_root(data_dir: str | Path) -> Path:
    return Path(data_dir) / "forward"


def timeframe_dir(data_dir: str | Path, timeframe: str) -> Path:
    return forward_root(data_dir) / timeframe


def partition_name(symbol: str, timeframe: str, ts_ms: int) -> str:
    month = pd.to_datetime(int(ts_ms), unit="ms", utc=True).strftime("%Y%m")
    return f"ohlcv_{safe_symbol(symbol)}_{timeframe}_{month}.csv"


def partition_path(data_dir: str | Path, symbol: str, timeframe: str, ts_ms: int) -> Path:
    return timeframe_dir(data_dir, timeframe) / partition_name(symbol, timeframe, ts_ms)


def ensure_forward_path(path: str | Path, data_dir: str | Path) -> Path:
    """Tolak path di luar ``data/forward/`` (proteksi dataset dev/holdout)."""
    target = Path(path).resolve()
    root = Path(data_dir).resolve() / "forward"
    if root != target and root not in target.parents:
        raise ValueError(
            f"Path di luar data/forward/ ditolak (proteksi dataset): {target}"
        )
    return target


def load_manifest(data_dir: str | Path, symbol: str = "BTC/USDT") -> dict[str, object]:
    path = ensure_forward_path(forward_root(data_dir) / MANIFEST_NAME, data_dir)
    if not path.exists():
        return {
            "schema_version": SCHEMA_VERSION,
            "symbol": symbol,
            "updated_at_utc": None,
            "timeframes": {},
            "hash_chain": {"algo": "sha256(prev_chain + file_sha256)", "entries": []},
        }
    payload = json.loads(path.read_text(encoding="utf-8"))
    payload.setdefault("timeframes", {})
    payload.setdefault(
        "hash_chain", {"algo": "sha256(prev_chain + file_sha256)", "entries": []}
    )
    return payload


def save_manifest(data_dir: str | Path, manifest: dict[str, object]) -> Path:
    target = ensure_forward_path(forward_root(data_dir) / MANIFEST_NAME, data_dir)
    write_json(target, manifest)
    return target


def write_json(target: Path, payload: dict[str, object]) -> None:
    _atomic_write(target, json.dumps(payload, indent=2, sort_keys=True, ensure_ascii=False) + "\n")


def file_sha256(path: str | Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def update_partition_entry(
    manifest: dict[str, object],
    *,
    timeframe: str,
    filename: str,
    content_sha256: str,
    file_sha256_value: str,
    bars: int,
    start_utc: str | None,
    end_utc: str | None,
    source: str,
    collected_at_utc: str,
) -> None:
    """Catat/segarkan entri manifest untuk satu partisi."""
    bucket = manifest["timeframes"].setdefault(timeframe, {"files": []})
    files = bucket["files"]
    entry = {
        "name": filename,
        "sha256": str(content_sha256),
        "file_sha256": str(file_sha256_value),
        "bars": int(bars),
        "start_utc": start_utc,
        "end_utc": end_utc,
        "source": source,
        "collected_at_utc": collected_at_utc,
    }
    for idx, existing in enumerate(files):
        if existing.get("name") == filename:
            files[idx] = entry
            break
    else:
        files.append(entry)
    files.sort(key=lambda item: str(item.get("name")))


def rebuild_chain(manifest: dict[str, object]) -> dict[str, object]:
    """Hitung ulang hash chain global (urut timeframe, lalu nama file)."""
    entries: list[dict[str, object]] = []
    prev = GENESIS_HASH
    for timeframe in sorted(manifest["timeframes"]):
        files = sorted(
            manifest["timeframes"][timeframe].get("files", []),
            key=lambda item: str(item.get("name")),
        )
        for item in files:
            chain = hashlib.sha256(
                (prev + str(item.get("file_sha256", ""))).encode("ascii")
            ).hexdigest()
            entries.append(
                {
                    "timeframe": timeframe,
                    "name": item.get("name"),
                    "file_sha256": item.get("file_sha256"),
                    "prev_hash": prev,
                    "chain_hash": chain,
                }
            )
            prev = chain
    manifest["hash_chain"] = {
        "algo": "sha256(prev_chain + file_sha256)",
        "entries": entries,
        "root": prev,
    }
    return manifest


def verify_chain(manifest: dict[str, object]) -> dict[str, object]:
    """Verifikasi hash chain tanpa membaca ulang file (deteksi edit manifest)."""
    chain = manifest.get("hash_chain") or {}
    stored = chain.get("entries", [])
    clone = {
        "timeframes": {
            tf: {"files": list(bucket.get("files", []))}
            for tf, bucket in (manifest.get("timeframes") or {}).items()
        }
    }
    rebuild_chain(clone)
    expected = clone["hash_chain"]["entries"]
    root = clone["hash_chain"]["root"]
    ok = stored == expected and chain.get("root", GENESIS_HASH if not expected else None) == root
    return {
        "ok": ok,
        "entries": len(expected),
        "root": root,
        "stored_entries": len(stored),
    }


def verify_files(manifest: dict[str, object], data_dir: str | Path) -> dict[str, object]:
    """Bandingkan ``file_sha256`` manifest dengan isi file di disk."""
    mismatched: list[str] = []
    missing: list[str] = []
    invalid: list[str] = []
    listed: set[tuple[str, str]] = set()
    checked = 0
    for timeframe, bucket in (manifest.get("timeframes") or {}).items():
        for item in bucket.get("files", []):
            name = str(item.get("name"))
            key = timeframe, name
            if (
                timeframe not in MTF_TIMEFRAMES
                or Path(name).name != name
                or not name.endswith(".csv")
                or key in listed
            ):
                invalid.append(name)
                continue
            listed.add(key)
            try:
                path = ensure_forward_path(timeframe_dir(data_dir, timeframe) / name, data_dir)
            except ValueError:
                invalid.append(name)
                continue
            if not path.is_file():
                missing.append(name)
                continue
            checked += 1
            if file_sha256(path) != item.get("file_sha256"):
                mismatched.append(name)
    untracked = []
    for timeframe in MTF_TIMEFRAMES:
        try:
            directory = ensure_forward_path(timeframe_dir(data_dir, timeframe), data_dir)
        except ValueError:
            invalid.append(timeframe)
            continue
        untracked.extend(
            path.name for path in directory.glob("ohlcv_*.csv") if (timeframe, path.name) not in listed
        )
    return {
        "checked": checked,
        "mismatched": sorted(mismatched),
        "missing": sorted(missing),
        "invalid": sorted(invalid),
        "untracked": sorted(untracked),
        "ok": not (mismatched or missing or invalid or untracked),
    }


def append_gap_records(data_dir: str | Path, records: list[dict[str, object]]) -> Path | None:
    if not records:
        return None
    path = ensure_forward_path(forward_root(data_dir) / GAPS_LOG, data_dir)
    previous = path.read_text(encoding="utf-8") if path.exists() else ""
    seen = set(previous.splitlines())
    pending = [json.dumps(record, sort_keys=True) for record in records]
    new_lines = [line for line in dict.fromkeys(pending) if line not in seen]
    if new_lines:
        ending = "\n" if previous and not previous.endswith("\n") else ""
        _atomic_write(path, previous + ending + "\n".join(new_lines) + "\n")
    return path


def append_collection_log(data_dir: str | Path, record: dict[str, object]) -> Path:
    path = ensure_forward_path(forward_root(data_dir) / COLLECTION_LOG, data_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a", encoding="utf-8", newline="\n") as handle:
        handle.write(json.dumps(record, sort_keys=True) + "\n")
    return path


def count_gaps(
    frame: pd.DataFrame, timeframe_ms: int, *, after_ts: int | None = None
) -> list[dict[str, int]]:
    """Daftar gap (bar hilang) pada frame, opsional hanya setelah ``after_ts``."""
    if frame.empty or timeframe_ms <= 0:
        return []
    ts = frame["timestamp"].to_numpy(dtype="int64")
    gaps: list[dict[str, int]] = []
    for left, right in zip(ts[:-1], ts[1:]):
        diff = int(right) - int(left)
        if diff > timeframe_ms:
            if after_ts is not None and int(right) <= int(after_ts):
                continue
            gaps.append(
                {
                    "after_ms": int(left),
                    "before_ms": int(right),
                    "missing_bars": int(diff // timeframe_ms - 1),
                    "gap_ms": diff,
                }
            )
    return gaps


def load_partition(path: str | Path) -> pd.DataFrame:
    if not Path(path).exists():
        return pd.DataFrame(columns=OHLCV_COLUMNS)
    return load_ohlcv(path)


def assert_not_holdout(df: pd.DataFrame, ledger_path: str | Path | None = None) -> None:
    """Delegasi ke proteksi ledger Stage 4 (hash holdout ditolak)."""
    ensure_not_holdout(df, ledger_path)


def _atomic_write(target: Path, text: str) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    handle, temp_path = tempfile.mkstemp(dir=str(target.parent), prefix=".tmp_")
    try:
        with os.fdopen(handle, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text)
        os.replace(temp_path, target)
    except BaseException:
        if os.path.exists(temp_path):
            os.unlink(temp_path)
        raise
