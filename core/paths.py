"""Lokasi direktori project.

Semua path diturunkan dari root project agar konsisten, sementara isi
direktori runtime (data/logs) bisa dipindah lewat environment variable
untuk keperluan test.
"""

from __future__ import annotations

import os
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent


def _path_from_env(env_name: str, default: str) -> Path:
    raw = os.environ.get(env_name)
    return Path(raw).expanduser().resolve() if raw else PROJECT_ROOT / default


DATA_DIR = _path_from_env("BTC_TRADER_DATA_DIR", "data")
LOG_DIR = _path_from_env("BTC_TRADER_LOG_DIR", "logs")
CONFIG_DIR = PROJECT_ROOT / "config"
MODEL_DIR = DATA_DIR / "models"

DEFAULT_CONFIG_PATH = CONFIG_DIR / "settings.json"


def ensure_runtime_dirs() -> None:
    """Buat direktori runtime bila belum ada."""
    for path in (DATA_DIR, LOG_DIR, MODEL_DIR):
        path.mkdir(parents=True, exist_ok=True)
