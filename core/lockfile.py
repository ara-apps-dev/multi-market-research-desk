"""File lock eksklusif lintas proses memakai ``fcntl.flock``.

Dipakai paper trading agar dua proses tidak menulis state yang sama secara
bersamaan. Lock bersifat advisory dan otomatis dilepas oleh OS ketika proses
berhenti (termasuk crash / SIGKILL), sehingga crash recovery tetap aman.

Tidak ada dependensi eksternal; ``fcntl`` tersedia di macOS/Linux.
"""

from __future__ import annotations

import errno
import json
import logging
import os
import time
from pathlib import Path

logger = logging.getLogger(__name__)

try:  # pragma: no cover - platform guard
    import fcntl
except ImportError:  # pragma: no cover
    fcntl = None  # type: ignore[assignment]


class LockError(RuntimeError):
    """Gagal memperoleh file lock (mis. sudah dipegang proses lain)."""


class FileLock:
    """Lock eksklusif pada satu file.

    ``timeout=0`` berarti gagal cepat bila lock sudah dipegang proses lain.
    ``timeout>0`` akan mencoba ulang sampai batas waktu (polling).
    """

    def __init__(
        self,
        path: str | Path,
        timeout: float = 0.0,
        poll_interval: float = 0.05,
    ) -> None:
        if fcntl is None:  # pragma: no cover
            raise LockError("fcntl tidak tersedia pada platform ini")
        self.path = Path(path)
        self.timeout = max(float(timeout), 0.0)
        self.poll_interval = max(float(poll_interval), 0.01)
        self._handle = None
        self._acquired = False

    @property
    def acquired(self) -> bool:
        return self._acquired

    def acquire(self) -> "FileLock":
        if self._acquired:
            return self
        self.path.parent.mkdir(parents=True, exist_ok=True)
        handle = self.path.open("a+", encoding="utf-8")
        deadline = time.monotonic() + self.timeout
        while True:
            try:
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                self._handle = handle
                self._acquired = True
                self._write_metadata()
                return self
            except OSError as exc:
                if exc.errno not in (errno.EACCES, errno.EAGAIN):
                    handle.close()
                    raise LockError(f"Gagal mengunci {self.path}: {exc}") from exc
                if time.monotonic() >= deadline:
                    handle.close()
                    raise LockError(
                        f"Paper state sedang dipakai proses lain: {self.path}"
                    ) from exc
                time.sleep(self.poll_interval)

    def release(self) -> None:
        if self._handle is None:
            self._acquired = False
            return
        try:
            fcntl.flock(self._handle.fileno(), fcntl.LOCK_UN)
        finally:
            self._handle.close()
            self._handle = None
            self._acquired = False

    def _write_metadata(self) -> None:
        if self._handle is None:
            return
        try:
            self._handle.seek(0)
            self._handle.truncate()
            self._handle.write(
                json.dumps({"pid": os.getpid(), "acquired_at": time.time()})
            )
            self._handle.flush()
        except OSError as exc:  # metadata bersifat informatif saja
            logger.debug("Gagal menulis metadata lock %s: %s", self.path, exc)

    def __enter__(self) -> "FileLock":
        return self.acquire()

    def __exit__(self, exc_type, exc, tb) -> None:
        self.release()
