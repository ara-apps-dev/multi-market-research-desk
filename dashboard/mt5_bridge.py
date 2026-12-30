"""Publish fresh research snapshots to one explicitly selected MT5 folder."""

from datetime import datetime, timezone
from math import isfinite
from pathlib import Path
from threading import Lock

from analysis.entry_review import TRIGGER_LIFETIME_MS
from analysis.snapshot import write_lines
from dashboard.indicator_plan import indicator_plan_lines

BRIDGE_NAME = "stage8_mtf_snapshot.txt"
MAX_AGE_SECONDS = 120
REVERSAL_EVIDENCE = (
    ("htf_aoi", "Zona HTF"), ("liquidity_sweep", "Sweep H1"),
    ("failed_breakout", "Gagal tembus"), ("rejection", "Rejection"),
    ("choch", "CHoCH H1"), ("opposite_bos", "BOS H1"),
    ("trend_weakening", "Tren melemah"), ("momentum_shift", "Momentum beralih"),
)


def reversal_watch_line(analysis, asof):
    """Expose the existing reversal tier and mark nearby confirmed H1 swing levels."""
    reversal = analysis.reversal
    tier = reversal.get("tier") or 0
    direction = reversal.get("direction")
    if not reversal.get("available") or direction not in {"UP", "DOWN"}:
        tier, direction = 0, "NONE"
    checklist = reversal.get("checklist") or {}
    evidence = ", ".join(label for key, label in REVERSAL_EVIDENCE if tier and checklist.get(key))
    confirmation, boundary = 0.0, 0.0
    h1 = analysis.structures.get("1h")
    m1 = analysis.structures.get("1m")
    price = m1.last_price if m1 is not None else None
    if tier >= 2 and h1 is not None and price is not None and isfinite(price) and price > 0:
        swings = [swing for swing in h1.swings if isfinite(swing.price) and swing.price > 0]
        highs = [swing.price for swing in swings if swing.kind == "HIGH" and swing.price > price]
        lows = [swing.price for swing in swings if swing.kind == "LOW" and swing.price < price]
        above, below = min(highs, default=0.0), max(lows, default=0.0)
        confirmation, boundary = (above, below) if direction == "UP" else (below, above)
    ttl = int(asof.timestamp()) + MAX_AGE_SECONDS
    return f"reversal_watch|{tier}|{direction}|{confirmation}|{boundary}|{ttl}|{evidence or '-'}\n"


def watch_zone_line(review, asof):
    """Optional indicator row for the exact M5 zone chosen by the entry review."""
    zone = review.get("entry_zone") or {}
    decision = review.get("decision")
    fresh_until = int(asof.timestamp()) + MAX_AGE_SECONDS
    if decision not in {"WAIT", "CANDIDATE", "SKIP"} or zone.get("timeframe") != "5m":
        return f"watch_m5|NONE||0|0|{fresh_until}|0|0\n"
    low, high = zone["lower"], zone["upper"]
    direction = review.get("direction")
    if not all(isfinite(value) for value in (low, high)) or not 0 < low < high:
        return ""
    if direction not in {"UP", "DOWN"}:
        return ""
    expires = review.get("expires_utc")
    expires_at = int(datetime.fromisoformat(expires).timestamp()) if expires else 0
    reasons = review.get("reason_codes", [])
    cancelled = {
        "ZONE_INVALIDATED", "INVALIDATION_BREACHED", "SETUP_EXPIRED",
        "M1_EVIDENCE_GAP", "INVALID_ZONE_GEOMETRY",
    }
    if decision == "SKIP" and cancelled.intersection(reasons):
        status = "CANCELLED"
        trigger_expires = 0
        expires_at = 0
    elif decision == "CANDIDATE":
        status = "CANDIDATE"
        # A candidate becomes WAIT as soon as its three-minute trigger expires.
        trigger_at = int(datetime.fromisoformat(review["trigger"]["confirmed_at_utc"]).timestamp())
        trigger_expires = trigger_at + TRIGGER_LIFETIME_MS // 1000
    else:
        trigger_expires = 0
        if "PRICE_OUTSIDE_ENTRY_ZONE" in reasons:
            status = "WAIT_PRICE"
        elif "M1_CONFIRMATION_REQUIRED" in reasons or "M1_TRIGGER_STALE" in reasons:
            status = "WAIT_M1"
        else:
            status = "WAIT_M5"
    return f"watch_m5|{status}|{direction}|{low}|{high}|{fresh_until}|{expires_at}|{trigger_expires}\n"


class SnapshotPublisher:
    def __init__(self, files_dir, filename=BRIDGE_NAME):
        files = Path(files_dir).resolve(strict=True)
        if not files.is_dir() or files.name != "Files" or files.parent.name != "MQL5":
            raise ValueError("Pilih folder MQL5/Files terminal MT5 yang aktif.")
        if (not isinstance(filename, str) or not filename.endswith(".txt")
                or Path(filename).name != filename):
            raise ValueError("Nama bridge harus berupa satu nama file .txt.")
        self.path = files / filename
        if self.path.is_symlink():
            raise ValueError("File bridge MT5 tidak boleh berupa symlink.")
        self._lock = Lock()
        self._asof = None
        self._error = None

    def fail(self, message):
        with self._lock:
            self._error = message

    def publish(self, analysis, extra_panel=None, *, entry_review=None):
        asof = datetime.fromisoformat(analysis.snapshot["asof_utc"])
        age = (datetime.now(timezone.utc) - asof).total_seconds()
        if (analysis.snapshot["data_status"] != "OK" or not 0 <= age < MAX_AGE_SECONDS
                or analysis.opportunity["open_trade_command"] is not False):
            raise ValueError("Snapshot MT5 tidak memenuhi syarat data segar untuk riset.")
        with self._lock:
            if self.path.is_symlink():
                raise ValueError("File bridge MT5 tidak boleh berupa symlink.")
            if self._asof is None or asof > self._asof or not self.path.is_file():
                lines = analysis.lines()
                if extra_panel:
                    for key, value in extra_panel.items():
                        key = str(key).replace("|", "/").replace("\n", " ")
                        value = str(value).replace("|", "/").replace("\n", " ")
                        lines += f"\npanel|{key}|{value}"
                if entry_review:
                    lines = lines.rstrip("\n") + "\n" + watch_zone_line(entry_review, asof)
                    lines += indicator_plan_lines(analysis, entry_review, self.path.parent)
                    lines += reversal_watch_line(analysis, asof)
                write_lines(lines, self.path)
                if self.path.read_text(encoding="utf-8") != lines:
                    raise OSError("Isi file bridge MT5 tidak cocok setelah ditulis.")
                self._asof = asof
            self._error = None

    def status(self):
        with self._lock:
            age = (datetime.now(timezone.utc) - self._asof).total_seconds() if self._asof else None
            ready = age is not None and age < MAX_AGE_SECONDS and self.path.is_file()
            return {
                "state": "ERROR" if self._error else "WRITTEN" if ready else "STALE" if self._asof else "WAITING",
                "asof_utc": self._asof.isoformat() if self._asof else None,
                "error": self._error,
            }
