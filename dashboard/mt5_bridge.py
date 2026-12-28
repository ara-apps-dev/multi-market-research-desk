"""Publish fresh research snapshots to one explicitly selected MT5 folder."""

from datetime import datetime, timezone
from pathlib import Path
from threading import Lock

from analysis.snapshot import write_lines

BRIDGE_NAME = "stage8_mtf_snapshot.txt"
MAX_AGE_SECONDS = 120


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

    def publish(self, analysis, extra_panel=None):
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
