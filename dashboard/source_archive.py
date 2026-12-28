"""Append-only SQLite archive for BTCUSD/XAUUSD source comparisons."""

import json
from pathlib import Path
import sqlite3


def append_observation(path, observation):
    """Persist one comparison payload; repeated cached timestamps are ignored."""
    path = Path(path)
    generated_at = observation.get("generated_at_utc")
    if not isinstance(generated_at, str) or not generated_at:
        raise ValueError("Perbandingan tidak memiliki timestamp UTC.")
    payload = json.dumps(observation, allow_nan=False, sort_keys=True, separators=(",", ":"))
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with sqlite3.connect(path, timeout=5) as connection:
        connection.execute(
            "CREATE TABLE IF NOT EXISTS source_observations ("
            "id INTEGER PRIMARY KEY, generated_at_utc TEXT NOT NULL UNIQUE, "
            "payload_json TEXT NOT NULL)"
        )
        cursor = connection.execute(
            "INSERT OR IGNORE INTO source_observations (generated_at_utc, payload_json) "
            "VALUES (?, ?)", (generated_at, payload)
        )
        return cursor.rowcount == 1
