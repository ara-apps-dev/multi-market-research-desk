"""Stage 12 prospective validation. Public data and hypothetical positions only."""

import argparse
from collections import defaultdict
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
from random import Random
import sqlite3
import statistics
import sys
import time

from analysis.fresh_market import FreshMarket, MarketDataUnavailable, SOURCE
from analysis.position_sim import Candle, MINUTE, simulate_position
from analysis.stage8 import analyze_context, build_diagnostic
from analysis.trade_plan import PlanningInputs, build_trade_plan, structural_targets

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DB = ROOT / "data" / "validation_stage12_prospective" / "observations.sqlite3"
DAY = 1440 * MINUTE
RULES = {
    "version": "stage12-prospective-1",
    "symbol": "BTC/USDT",
    "source": SOURCE,
    "min_complete_days": 30,
    "min_closed_trades": 100,
    "min_observation_coverage": .95,
    "min_profit_factor": 1.10,
    "max_closed_drawdown_r": 10,
    "max_signal_age_ms": 45_000,
    "max_hold_minutes": 60,
    "baseline_price_cost_bps": 8,
    "baseline_commission_bps": 20,
    "stress_cost_multiplier": 2,
    "bootstrap_block_days": 3,
    "bootstrap_samples": 2000,
    "bootstrap_lower_quantile": .025,
}


def stamp():
    return time.time_ns() // 1_000_000


def utc(timestamp):
    return datetime.fromtimestamp(timestamp / 1000, timezone.utc).isoformat()


def frozen_code():
    files = sorted((ROOT / "analysis").glob("*.py")) + [
        ROOT / "forward/collector.py", ROOT / "market_data/storage.py", ROOT / "requirements.txt",
    ]
    return {str(path.relative_to(ROOT)): sha256(path.read_bytes()).hexdigest() for path in files}


def initialize(conn, code):
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS protocol (
            id INTEGER PRIMARY KEY CHECK(id=1), frozen_ms INTEGER NOT NULL,
            rules TEXT NOT NULL, code TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS observations (
            cutoff_ms INTEGER PRIMARY KEY, observed_ms INTEGER NOT NULL,
            decision TEXT NOT NULL, reasons TEXT NOT NULL, candidate_id TEXT,
            direction TEXT, earliest_ms INTEGER, deadline_ms INTEGER, plan TEXT, inputs TEXT
        );
        CREATE TABLE IF NOT EXISTS candles (
            opened_ms INTEGER PRIMARY KEY, open REAL NOT NULL, high REAL NOT NULL,
            low REAL NOT NULL, close REAL NOT NULL
        );
        CREATE TABLE IF NOT EXISTS revisions (opened_ms INTEGER PRIMARY KEY);
    """)
    with conn:
        conn.execute("INSERT OR IGNORE INTO protocol VALUES (1, ?, ?, ?)",
                     (stamp(), json.dumps(RULES, sort_keys=True), json.dumps(code, sort_keys=True)))
    return check_protocol(conn, code)


def check_protocol(conn, code):
    frozen, rules, hashes = conn.execute(
        "SELECT frozen_ms, rules, code FROM protocol WHERE id=1"
    ).fetchone()
    if json.loads(rules) != RULES or json.loads(hashes) != code:
        raise RuntimeError("Source or protocol changed after freeze. This validation cohort cannot continue.")
    return frozen


def cohort_bounds(frozen):
    start = (frozen + DAY - 1) // DAY * DAY
    return start, start + RULES["min_complete_days"] * DAY


def inputs_at(zone, direction):
    # Fictional research instrument in quote units; never imports broker/account settings.
    price = zone["upper"] if direction == "UP" else zone["lower"]
    return {
        "equity": "10000", "risk_pct": "1", "free_margin": "10000",
        "margin_per_lot": str(price), "min_lots": ".0001", "max_lots": "1",
        "lot_step": ".0001", "tick_size": ".01", "tick_value_per_lot": ".01",
        "spread_price": str(price * RULES["baseline_price_cost_bps"] / 10_000),
        "round_trip_slippage_price": "0",
        "round_trip_commission_per_lot": str(price * RULES["baseline_commission_bps"] / 10_000),
        "min_stop_distance_price": ".01", "account_currency": "USDT", "account_mode": "NETTING",
    }


def observe(conn, frozen_ms, context):
    cutoff = context.cutoff_ms
    start, end = cohort_bounds(frozen_ms)
    if not frozen_ms < cutoff <= end or conn.execute(
        "SELECT 1 FROM observations WHERE cutoff_ms=?", (cutoff,)
    ).fetchone():
        return None
    result = analyze_context(context)
    review = build_diagnostic(result)["entry_review"]
    direction = review["direction"]
    plan = config = deadline = None
    decision = review["decision"]
    reasons = review["reason_codes"]
    if decision == "CANDIDATE":
        config = inputs_at(review["entry_zone"], direction)
        targets = structural_targets(result, review["entry_zone"], direction)
        plan = build_trade_plan(review, PlanningInputs.from_mapping(config), targets)
        decision = plan["decision"]
        reasons = plan["reason_codes"] or reasons
        if decision == "HYPOTHETICAL_PLAN":
            expiry = datetime.fromisoformat(review["expires_utc"])
            trigger = datetime.fromisoformat(review["trigger"]["confirmed_at_utc"])
            deadline = min(int(expiry.timestamp() * 1000), int(trigger.timestamp() * 1000) + 3 * MINUTE)
    observed = stamp()
    earliest = (observed // MINUTE + 1) * MINUTE
    if not 0 <= observed - cutoff <= RULES["max_signal_age_ms"]:
        decision, reasons = "LATE_OBSERVATION", ["SIGNAL_ARRIVED_TOO_LATE"]
    if decision == "HYPOTHETICAL_PLAN" and (
        cutoff <= start or earliest + RULES["max_hold_minutes"] * MINUTE > end
    ):
        decision, reasons = "OUTSIDE_ENTRY_WINDOW", ["COHORT_BOUNDARY"]
    if deadline is not None and earliest >= deadline and decision == "HYPOTHETICAL_PLAN":
        decision, reasons = "EXPIRED_BEFORE_ENTRY", ["SIGNAL_EXPIRES_BEFORE_NEXT_OPEN"]

    candles = context.frames["1m"].loc[
        context.frames["1m"]["timestamp"] >= frozen_ms,
        ["timestamp", "open", "high", "low", "close"],
    ]
    rows = [(int(ts), op, hi, lo, cl) for ts, op, hi, lo, cl in candles.itertuples(index=False, name=None)]
    with conn:
        existing = {}
        if rows:
            existing = {row[0]: tuple(row[1:]) for row in conn.execute(
                "SELECT * FROM candles WHERE opened_ms BETWEEN ? AND ?", (rows[0][0], rows[-1][0])
            )}
        conn.executemany("INSERT OR IGNORE INTO revisions VALUES (?)", [
            (row[0],) for row in rows if row[0] in existing and tuple(row[1:]) != existing[row[0]]
        ])
        conn.executemany("INSERT OR IGNORE INTO candles VALUES (?, ?, ?, ?, ?)", rows)
        conn.execute("INSERT OR IGNORE INTO observations VALUES (?,?,?,?,?,?,?,?,?,?)",
                     (cutoff, observed, decision, json.dumps(reasons), review["candidate_id"],
                      direction, earliest, deadline, json.dumps(plan), json.dumps(config)))
    return {"asof_utc": utc(cutoff), "decision": decision, "reasons": reasons, "orders_emitted": False}


def outcomes(conn, through):
    busy_until = 0
    seen = set()
    results = []
    for candidate, direction, earliest, deadline, packed_plan, packed_inputs in conn.execute(
        """SELECT candidate_id, direction, earliest_ms, deadline_ms, plan, inputs
           FROM observations WHERE decision='HYPOTHETICAL_PLAN' AND cutoff_ms<=?
           ORDER BY observed_ms, cutoff_ms""", (through,)
    ):
        if candidate in seen:
            continue
        seen.add(candidate)
        if earliest < busy_until:
            continue
        bars = (Candle(*row) for row in conn.execute(
            """SELECT * FROM candles WHERE opened_ms>=? AND opened_ms<?
               AND opened_ms<? ORDER BY opened_ms""",
            (earliest, through, deadline + RULES["max_hold_minutes"] * MINUTE)
        ))
        try:
            trade = simulate_position(
                json.loads(packed_plan), direction, earliest, deadline, bars, through,
                PlanningInputs.from_mapping(json.loads(packed_inputs)),
                hold_minutes=RULES["max_hold_minutes"],
            )
        finally:
            bars.close()
        results.append(trade)
        if trade["status"] in ("OPEN", "PENDING", "EVIDENCE_GAP"):
            # Do not invent an exit or open another position after an unknown outcome.
            break
        busy_until = trade["resolved_ms"]
    return results


def _lower_bound(days):
    if len(days) < RULES["min_complete_days"]:
        return None
    generator = Random(120026)
    width = RULES["bootstrap_block_days"]
    samples = []
    for _ in range(RULES["bootstrap_samples"]):
        replay = []
        while len(replay) < len(days):
            start = generator.randrange(len(days))
            replay.extend(days[(start + i) % len(days)] for i in range(width))
        samples.append(statistics.fmean(replay[:len(days)]))
    return sorted(samples)[int(len(samples) * RULES["bootstrap_lower_quantile"])]


def report(conn, frozen):
    latest = conn.execute("SELECT max(cutoff_ms) FROM observations").fetchone()[0]
    current = stamp()
    through = min(current // MINUTE * MINUTE, latest) if latest is not None else frozen // MINUTE * MINUTE
    start_day, end_day = cohort_bounds(frozen)
    through = min(through, end_day)
    finish_day = through // DAY * DAY
    day_count = max(0, (finish_day - start_day) // DAY)
    expected = max(0, (min(current - 5_000, end_day) - start_day) // MINUTE)
    observed = conn.execute(
        "SELECT count(*) FROM observations WHERE decision!='LATE_OBSERVATION'"
    ).fetchone()[0]
    cohort_observed = conn.execute(
        """SELECT count(*) FROM observations
           WHERE cutoff_ms>? AND cutoff_ms<=? AND decision!='LATE_OBSERVATION'""",
        (start_day, end_day),
    ).fetchone()[0]
    coverage = min(1.0, cohort_observed / expected) if expected else None
    results = outcomes(conn, through)
    closed = [row for row in results if row["status"] == "CLOSED"]
    complete = [row for row in closed if start_day < row["resolved_ms"] <= finish_day
                and row["entry_ms"] >= start_day]
    pnl = [row["net_r"] for row in complete]
    profit, loss = sum(max(0, x) for x in pnl), sum(max(0, -x) for x in pnl)
    pf = profit / loss if loss else None
    cumulative = peak = drawdown = 0.0
    daily = defaultdict(float)
    for row in complete:
        cumulative += row["net_r"]
        peak = max(peak, cumulative)
        drawdown = max(drawdown, peak - cumulative)
        daily[(row["resolved_ms"] - 1) // DAY * DAY] += row["stress_r"]
    days = [daily[day] for day in range(start_day, finish_day, DAY)]
    lower = _lower_bound(days)
    revisions = conn.execute("SELECT count(*) FROM revisions").fetchone()[0]
    split = len(days) // 2
    gates = {
        "fixed_evaluation_window_elapsed": current >= end_day,
        "complete_days": day_count >= RULES["min_complete_days"],
        "closed_trades": len(complete) >= RULES["min_closed_trades"],
        "coverage": coverage is not None and coverage >= RULES["min_observation_coverage"],
        "data_integrity": not revisions and all(x["status"] != "EVIDENCE_GAP" for x in results),
        "positive_net_and_profit_factor": profit > loss and (
            not loss or pf >= RULES["min_profit_factor"]
        ),
        "closed_drawdown": bool(pnl) and drawdown <= RULES["max_closed_drawdown_r"],
        "both_halves_positive_after_stress": sum(days[:split]) > 0 and sum(days[split:]) > 0,
        "stress_bootstrap_lower_bound_positive": lower is not None and lower > 0,
    }
    return {
        "frozen_at_utc": utc(frozen),
        "evaluation_start_utc": utc(start_day), "evaluation_end_utc": utc(end_day),
        "latest_observation_utc": utc(latest) if latest is not None else None,
        "symbol": RULES["symbol"], "source": RULES["source"],
        "complete_days": day_count, "observed_minutes_since_freeze": observed,
        "observed_minutes_in_cohort": cohort_observed, "cohort_coverage": coverage,
        "closed_trades": len(closed), "closed_trades_in_complete_days": len(complete),
        "net_r_in_complete_days": profit - loss, "profit_factor_in_complete_days": pf,
        "max_closed_drawdown_r": drawdown, "stress_95_lower_daily_r": lower,
        "revisions": revisions, "last_position_state": results[-1]["status"] if results else None,
        "strategy_gate_passed": all(gates.values()), "gates": gates,
        "demo_order_ready": False, "broker_validation": "NOT_RUN",
        "demo_orders": "OFF", "real_orders": "OFF", "orders_emitted": False,
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, default=DEFAULT_DB)
    parser.add_argument("command", choices=("start", "once", "watch", "report"))
    args = parser.parse_args(argv)
    code = frozen_code()
    if args.command == "start":
        args.db.parent.mkdir(parents=True, exist_ok=True)
    elif not args.db.is_file():
        parser.error("Freeze prospective validation first with start.")
    with sqlite3.connect(args.db, timeout=15) as conn:
        frozen = initialize(conn, code) if args.command == "start" else check_protocol(conn, code)
        if args.command in ("start", "report"):
            print(json.dumps(report(conn, frozen), indent=2))
            return 0
        market = FreshMarket()
        while True:
            if stamp() >= cohort_bounds(frozen)[1] + MINUTE:
                print(json.dumps(report(conn, frozen), indent=2), flush=True)
                return 0
            try:
                row = observe(conn, frozen, market.context(RULES["symbol"]))
                if row:
                    print(json.dumps(row), flush=True)
            except MarketDataUnavailable as exc:
                print(f"Public data unavailable: {exc}", file=sys.stderr, flush=True)
                if args.command == "once":
                    return 1
            if args.command == "once":
                return 0
            # Wake just beyond Kraken's settlement buffer for the next minute.
            seconds = time.time()
            time.sleep(max(.5, 60 - (seconds - 7) % 60))


if __name__ == "__main__":
    raise SystemExit(main())
