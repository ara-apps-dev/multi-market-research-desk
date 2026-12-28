"""Append-only prospective archive of exact MT5 broker candles; no orders."""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import sqlite3
import time

from dashboard.multi_source import TIMEFRAMES, read_mt5_history

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DB = ROOT / "data" / "broker_forward_validation" / "market_archive_v2.sqlite3"
SYMBOLS = ("BTCUSD", "XAUUSD")
SCHEMA = "mt5-broker-feed-archive-v2"
POLL_SECONDS = 5


def utc_now():
    return datetime.now(timezone.utc).isoformat()


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def manifest():
    exporter = ROOT / "mt5" / "ResearchFeedExporter.mq5"
    return {
        "schema": SCHEMA,
        "symbols": list(SYMBOLS),
        "timeframes": dict(TIMEFRAMES),
        "backfill": False,
        "poll_seconds": POLL_SECONDS,
        "observer_sha256": sha(__file__),
        "exporter_sha256": sha(exporter),
    }


def initialize(conn):
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS protocol (
            id INTEGER PRIMARY KEY CHECK(id=1), frozen_at_utc TEXT NOT NULL,
            manifest_json TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS cycles (
            observed_epoch INTEGER NOT NULL, symbol TEXT NOT NULL,
            state TEXT NOT NULL, reason TEXT NOT NULL,
            PRIMARY KEY(observed_epoch, symbol)
        );
        CREATE TABLE IF NOT EXISTS candles (
            symbol TEXT NOT NULL, timeframe TEXT NOT NULL, open_epoch INTEGER NOT NULL,
            first_observed_epoch INTEGER NOT NULL, source TEXT NOT NULL,
            collected_utc TEXT NOT NULL, state TEXT NOT NULL,
            open REAL NOT NULL, high REAL NOT NULL, low REAL NOT NULL, close REAL NOT NULL,
            tick_volume INTEGER NOT NULL, spread_points INTEGER NOT NULL,
            PRIMARY KEY(symbol, timeframe, open_epoch)
        );
        CREATE TABLE IF NOT EXISTS gaps (
            symbol TEXT NOT NULL, timeframe TEXT NOT NULL, expected_open_epoch INTEGER NOT NULL,
            observed_open_epoch INTEGER NOT NULL, detected_epoch INTEGER NOT NULL,
            PRIMARY KEY(symbol, timeframe, expected_open_epoch)
        );
        CREATE TABLE IF NOT EXISTS revisions (
            symbol TEXT NOT NULL, timeframe TEXT NOT NULL, open_epoch INTEGER NOT NULL,
            detected_epoch INTEGER NOT NULL, original_json TEXT NOT NULL,
            revised_json TEXT NOT NULL,
            PRIMARY KEY(symbol, timeframe, open_epoch, detected_epoch)
        );
    """)
    frozen = conn.execute("SELECT frozen_at_utc, manifest_json FROM protocol WHERE id=1").fetchone()
    current = manifest()
    if frozen is None:
        with conn:
            conn.execute("INSERT INTO protocol VALUES (1, ?, ?)",
                         (utc_now(), json.dumps(current, sort_keys=True)))
        return
    if json.loads(frozen[1]) != current:
        raise RuntimeError("Observer/exporter berubah setelah arsip dimulai; arsip baru diperlukan.")


def _latest_rows(mt5_files, symbol):
    path = Path(mt5_files) / f"research_feed_{symbol}.csv"
    history = read_mt5_history(path)
    latest = {}
    for label, tf in (("M1", "M1"), ("M5", "M5"), ("M15", "M15"), ("H1", "H1")):
        rows = history.get(label, [])
        if rows:
            latest[tf] = rows[-1]
    if not latest:
        raise ValueError("Tidak ada candle tertutup dari MT5.")
    return latest


def capture_symbol(conn, mt5_files, symbol, observed_epoch=None):
    observed = int(observed_epoch or time.time())
    try:
        latest = _latest_rows(mt5_files, symbol)
    except (OSError, ValueError, KeyError, TypeError, IndexError) as exc:
        with conn:
            conn.execute("INSERT OR REPLACE INTO cycles VALUES (?, ?, ?, ?)",
                         (observed, symbol, "MISSING", str(exc)[:300]))
        return {"symbol": symbol, "state": "MISSING", "reason": str(exc)}

    inserted = 0
    states = []
    for timeframe, row in latest.items():
        period = TIMEFRAMES[timeframe]
        state = row["state"]
        states.append(state)
        open_epoch = int(row["open_epoch"])
        previous = conn.execute(
            "SELECT open_epoch, open, high, low, close FROM candles "
            "WHERE symbol=? AND timeframe=? ORDER BY open_epoch DESC LIMIT 1",
            (symbol, timeframe),
        ).fetchone()
        values = (float(row["open"]), float(row["high"]), float(row["low"]), float(row["close"]))
        if previous and open_epoch == previous[0]:
            old_values = tuple(float(value) for value in previous[1:])
            if old_values != values:
                with conn:
                    conn.execute("INSERT OR IGNORE INTO revisions VALUES (?, ?, ?, ?, ?, ?)",
                                 (symbol, timeframe, open_epoch, observed,
                                  json.dumps(old_values), json.dumps(values)))
        elif previous and open_epoch > previous[0] + period:
            with conn:
                conn.execute("INSERT OR IGNORE INTO gaps VALUES (?, ?, ?, ?, ?)",
                             (symbol, timeframe, previous[0] + period, open_epoch, observed))
        if previous is None or open_epoch > previous[0]:
            with conn:
                cur = conn.execute(
                    """INSERT OR IGNORE INTO candles VALUES
                    (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (symbol, timeframe, open_epoch, observed, row["source"], row["collected_utc"],
                     state, *values, int(row["tick_volume"]), int(row["spread_points"])),
                )
                inserted += cur.rowcount
    state = "OK" if states and all(value == "OK" for value in states) else "PARTIAL"
    reason = "" if state == "OK" else ",".join(sorted(set(states)))
    with conn:
        conn.execute("INSERT OR REPLACE INTO cycles VALUES (?, ?, ?, ?)",
                     (observed, symbol, state, reason))
    return {"symbol": symbol, "state": state, "new_candles": inserted,
            "latest_m1_utc": latest.get("M1", {}).get("open_utc"), "reason": reason}


def capture(conn, mt5_files):
    now = int(time.time())
    results = [capture_symbol(conn, mt5_files, symbol, now) for symbol in SYMBOLS]
    return {"observed_at_utc": datetime.fromtimestamp(now, timezone.utc).isoformat(),
            "results": results, "orders_emitted": False}


def report(conn):
    start = conn.execute("SELECT frozen_at_utc FROM protocol WHERE id=1").fetchone()[0]
    symbols = {}
    for symbol in SYMBOLS:
        candles = {}
        for timeframe, count, first, last in conn.execute(
            "SELECT timeframe, count(*), min(open_epoch), max(open_epoch) FROM candles "
            "WHERE symbol=? GROUP BY timeframe", (symbol,),
        ):
            candles[timeframe] = {
                "count": count,
                "first_open_utc": datetime.fromtimestamp(first, timezone.utc).isoformat(),
                "latest_open_utc": datetime.fromtimestamp(last, timezone.utc).isoformat(),
            }
        gaps = conn.execute("SELECT count(*) FROM gaps WHERE symbol=?", (symbol,)).fetchone()[0]
        revisions = conn.execute("SELECT count(*) FROM revisions WHERE symbol=?", (symbol,)).fetchone()[0]
        latest_cycle = conn.execute(
            "SELECT observed_epoch, state, reason FROM cycles WHERE symbol=? "
            "ORDER BY observed_epoch DESC LIMIT 1", (symbol,),
        ).fetchone()
        symbols[symbol] = {
            "candles": candles, "gaps": gaps, "revisions": revisions,
            "latest_cycle": None if not latest_cycle else {
                "observed_at_utc": datetime.fromtimestamp(latest_cycle[0], timezone.utc).isoformat(),
                "state": latest_cycle[1], "reason": latest_cycle[2],
            },
        }
    return {"schema": SCHEMA, "frozen_at_utc": start, "scope": "raw prospective broker data only",
            "strategy_gate_passed": False, "demo_orders": "OFF", "real_orders": "OFF",
            "symbols": symbols}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("once", "watch", "report"))
    parser.add_argument("--mt5-files", type=Path, required=True)
    parser.add_argument("--db", type=Path, default=DEFAULT_DB)
    parser.add_argument("--poll-seconds", type=int, default=POLL_SECONDS)
    args = parser.parse_args(argv)
    if args.poll_seconds < 2 or args.poll_seconds > 60:
        parser.error("--poll-seconds must be between 2 and 60")
    if args.command != "report":
        args.db.parent.mkdir(parents=True, exist_ok=True)
    if args.command == "report" and not args.db.is_file():
        parser.error("No prospective broker archive exists yet.")
    with sqlite3.connect(args.db, timeout=15) as conn:
        if args.command == "report":
            print(json.dumps(report(conn), indent=2))
            return 0
        initialize(conn)
        while True:
            try:
                print(json.dumps(capture(conn, args.mt5_files)), flush=True)
            except (OSError, ValueError, sqlite3.Error) as exc:
                print(json.dumps({"state": "ERROR", "reason": str(exc), "orders_emitted": False}), flush=True)
            if args.command == "once":
                return 0
            time.sleep(args.poll_seconds)


if __name__ == "__main__":
    raise SystemExit(main())
