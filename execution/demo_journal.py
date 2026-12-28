"""Append-only DEMO event journal with optional local Qwen post-close notes."""
from __future__ import annotations

import argparse
import csv
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import sqlite3
import time

from analysis.local_qwen import LocalOllama

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DB = ROOT / "data" / "demo_pilot_journal.sqlite3"
EVENT_FIELDS = {"schema", "event_type", "utc_epoch", "account_login", "server", "symbol",
                "intent_id", "ticket", "magic", "volume", "price", "profit", "commission",
                "swap", "retcode", "detail"}


def _connect(path: Path):
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, timeout=10)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS intents (
            intent_id TEXT PRIMARY KEY, recorded_utc TEXT NOT NULL,
            symbol TEXT NOT NULL, candidate_id TEXT NOT NULL,
            review_json TEXT NOT NULL, plan_json TEXT NOT NULL, evidence_sha256 TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS events (
            event_key TEXT PRIMARY KEY, event_type TEXT NOT NULL, utc_epoch INTEGER NOT NULL,
            account_login INTEGER NOT NULL, server TEXT NOT NULL, symbol TEXT NOT NULL,
            intent_id TEXT NOT NULL, ticket INTEGER NOT NULL, magic INTEGER NOT NULL,
            volume REAL NOT NULL, price REAL NOT NULL, profit REAL NOT NULL,
            commission REAL NOT NULL, swap REAL NOT NULL, retcode INTEGER NOT NULL,
            detail TEXT NOT NULL, raw_json TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS annotations (
            intent_id TEXT PRIMARY KEY, annotated_utc TEXT NOT NULL, model TEXT NOT NULL,
            outcome TEXT NOT NULL, annotation_json TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS annotation_attempts (
            intent_id TEXT PRIMARY KEY, attempted_epoch INTEGER NOT NULL, attempt_count INTEGER NOT NULL
        );
    """)
    return conn


def record_intent(intent: dict, db_path: Path = DEFAULT_DB) -> None:
    if intent.get("state") != "PLAN" or not intent.get("intent_id"):
        return
    facts = {k: v for k, v in intent.items() if k not in ("review", "plan")}
    evidence = json.dumps({"review": intent.get("review"), "plan": intent.get("plan")},
                          sort_keys=True, separators=(",", ":"))
    digest = hashlib.sha256(evidence.encode()).hexdigest()
    with _connect(db_path) as conn:
        conn.execute("INSERT OR IGNORE INTO intents VALUES (?,?,?,?,?,?,?)",
                     (intent["intent_id"], datetime.now(timezone.utc).isoformat(),
                      intent["symbol"], intent["candidate_id"],
                      json.dumps(intent.get("review"), sort_keys=True),
                      json.dumps(intent.get("plan"), sort_keys=True), digest))


def ingest_events(event_file: Path, db_path: Path = DEFAULT_DB) -> int:
    if not event_file.is_file():
        return 0
    with event_file.open("r", encoding="utf-8", newline="") as stream:
        reader = csv.DictReader(stream)
        if set(reader.fieldnames or ()) != EVENT_FIELDS:
            raise ValueError("Format jurnal EA tidak cocok.")
        rows = list(reader)
    inserted = 0
    with _connect(db_path) as conn:
        for row in rows:
            if row.get("schema") != "demo-pilot-event-v1":
                continue
            if not row.get("intent_id"):
                continue
            try:
                ticket = int(row.get("ticket") or 0)
                utc_epoch = int(row["utc_epoch"])
            except (KeyError, TypeError, ValueError):
                continue
            if ticket < 0:
                continue
            event_type = row.get("event_type", "")
            if ticket == 0 and event_type in {"FILL_IN", "FILL_OUT", "CLOSED"}:
                continue
            if ticket:
                # Keep the existing key format for already-ingested broker tickets.
                key = f"{event_type}:{ticket}"
            else:
                # The EA uses ticket 0 before a broker ticket exists. Hash the
                # complete CSV row so repeated watcher scans stay idempotent.
                raw_event = json.dumps(row, sort_keys=True, separators=(",", ":"))
                key = "TICKETLESS:" + hashlib.sha256(raw_event.encode("utf-8")).hexdigest()
            cur = conn.execute("INSERT OR IGNORE INTO events VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (key, event_type, utc_epoch, int(row["account_login"]),
                 row["server"], row["symbol"], row["intent_id"], ticket,
                 int(row["magic"]), float(row["volume"]), float(row["price"]),
                 float(row["profit"]), float(row["commission"]), float(row["swap"]),
                 int(row["retcode"]), row["detail"], json.dumps(row, sort_keys=True)))
            inserted += cur.rowcount
    return inserted


def _annotation(trade: dict, model: str, port: int) -> dict:
    agent = LocalOllama(model, port=port, timeout=45)
    tags = agent._request("/api/tags").get("models", [])
    if not any(isinstance(item, dict) and item.get("name") == agent.model
               and isinstance(item.get("size"), int) and item["size"] > 0
               and not item.get("remote_model") and not item.get("remote_host") for item in tags):
        raise RuntimeError("Model Qwen tidak tersedia sebagai model lokal.")
    schema = {"type": "object", "required": ["category", "summary", "followup"],
              "additionalProperties": False, "properties": {
                  "category": {"type": "string", "enum": ["SETUP_REVIEW", "EXECUTION_REVIEW", "NORMAL_VARIANCE", "INSUFFICIENT_EVIDENCE"]},
                  "summary": {"type": "string", "maxLength": 400},
                  "followup": {"type": "string", "maxLength": 240}}}
    response = agent._request("/api/chat", {"model": agent.model, "stream": False,
        "think": False, "format": schema, "options": {"temperature": 0, "num_predict": 220},
        "messages": [
            {"role": "system", "content": "Anda hanya memberi anotasi riset pascatrade DEMO berdasarkan fakta jurnal yang diberikan. P&L/outcome deterministik adalah kebenaran dan tidak boleh diubah. Jangan menyarankan order, mengubah risiko, atau mengklaim bahwa satu trade membuktikan strategi. Jika bukti kurang, pilih INSUFFICIENT_EVIDENCE. Balas JSON sesuai skema."},
            {"role": "user", "content": json.dumps(trade, ensure_ascii=False)},
        ]})
    content = response.get("message", {}).get("content", "")
    result = json.loads(content)
    if set(result) != {"category", "summary", "followup"} or result["category"] not in {
        "SETUP_REVIEW", "EXECUTION_REVIEW", "NORMAL_VARIANCE", "INSUFFICIENT_EVIDENCE"}:
        raise ValueError("Anotasi Qwen di luar skema.")
    return result


def annotate_closed(db_path: Path = DEFAULT_DB, model="qwen3:4b", port=11434) -> int:
    count = 0
    with _connect(db_path) as conn:
        closed = conn.execute("SELECT DISTINCT intent_id FROM events WHERE event_type='CLOSED'").fetchall()
        for (intent_id,) in closed:
            if conn.execute("SELECT 1 FROM annotations WHERE intent_id=?", (intent_id,)).fetchone():
                continue
            attempted = conn.execute("SELECT attempted_epoch, attempt_count FROM annotation_attempts WHERE intent_id=?", (intent_id,)).fetchone()
            now_epoch = int(time.time())
            if attempted and now_epoch - attempted[0] < 60:
                continue
            with conn:
                conn.execute("INSERT INTO annotation_attempts VALUES (?,?,1) "
                             "ON CONFLICT(intent_id) DO UPDATE SET attempted_epoch=excluded.attempted_epoch, "
                             "attempt_count=annotation_attempts.attempt_count+1", (intent_id, now_epoch))
            rows = conn.execute("SELECT event_type, utc_epoch, volume, price, profit, commission, swap, retcode, detail FROM events WHERE intent_id=? ORDER BY utc_epoch, ticket", (intent_id,)).fetchall()
            if not rows:
                continue
            entry = next((row for row in rows if row[0] == "FILL_IN"), None)
            exit_row = next((row for row in reversed(rows) if row[0] == "CLOSED"), None)
            if entry is None or exit_row is None:
                continue
            net = sum(float(row[4]) + float(row[5]) + float(row[6]) for row in rows)
            outcome = "WIN" if net > 1e-8 else "LOSS" if net < -1e-8 else "FLAT"
            facts = {"intent_id": intent_id, "symbol": conn.execute(
                     "SELECT symbol FROM events WHERE intent_id=? LIMIT 1", (intent_id,)).fetchone()[0],
                     "entry_utc": datetime.fromtimestamp(entry[1], timezone.utc).isoformat(),
                     "exit_utc": datetime.fromtimestamp(exit_row[1], timezone.utc).isoformat(),
                     "entry_volume": entry[2], "entry_price": entry[3], "exit_price": exit_row[3],
                     "deterministic_outcome": outcome, "net_pnl": round(net, 8),
                     "total_costs": round(-sum(float(row[5]) + float(row[6]) for row in rows), 8),
                     "exit_detail": exit_row[8], "event_count": len(rows)}
            try:
                note = _annotation(facts, model, port)
            except (RuntimeError, ValueError, OSError, KeyError, TypeError):
                continue
            with conn:
                conn.execute("INSERT OR IGNORE INTO annotations VALUES (?,?,?,?,?)",
                             (intent_id, datetime.now(timezone.utc).isoformat(), model,
                              outcome, json.dumps(note, ensure_ascii=False, sort_keys=True)))
                count += 1
    return count


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mt5-files", type=Path, required=True)
    parser.add_argument("--db", type=Path, default=DEFAULT_DB)
    parser.add_argument("--watch", action="store_true")
    parser.add_argument("--interval", type=int, default=5)
    parser.add_argument("--model", default="qwen3:4b")
    parser.add_argument("--port", type=int, default=11434)
    args = parser.parse_args(argv)
    if not 1 <= args.interval <= 60:
        parser.error("--interval di luar batas")
    while True:
        inserted = ingest_events(args.mt5_files / "demo_pilot_events.csv", args.db)
        annotated = annotate_closed(args.db, args.model, args.port)
        print(json.dumps({"new_events": inserted, "qwen_annotations": annotated,
                          "orders_emitted": False}), flush=True)
        if not args.watch:
            return 0
        time.sleep(args.interval)


if __name__ == "__main__":
    raise SystemExit(main())
