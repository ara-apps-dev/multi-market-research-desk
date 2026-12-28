"""Read the frozen prospective ledger without modifying the cohort."""

from contextlib import closing
from decimal import Decimal
import sqlite3

from analysis import forward_validation as validation


def read_progress(path=validation.DEFAULT_DB):
    if not path.is_file():
        raise FileNotFoundError("Arsip validasi independen belum tersedia.")
    uri = path.resolve().as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True, timeout=3)) as conn:
        conn.execute("BEGIN")
        frozen = validation.check_protocol(conn, validation.frozen_code())
        report = validation.report(conn, frozen)
        latest = conn.execute("SELECT max(cutoff_ms) FROM observations").fetchone()[0]
        trades = validation.outcomes(conn, latest) if latest is not None else []
        closed = [trade for trade in trades if trade["status"] == "CLOSED"]
        return {
            **report,
            "targets": {
                "days": validation.RULES["min_complete_days"],
                "closed_trades": validation.RULES["min_closed_trades"],
                "coverage": validation.RULES["min_observation_coverage"],
                "profit_factor": validation.RULES["min_profit_factor"],
                "drawdown_r": validation.RULES["max_closed_drawdown_r"],
            },
            "positions": {
                "opened": sum(trade["entry_ms"] is not None for trade in trades),
                "open": sum(trade["status"] == "OPEN" for trade in trades),
                "pending": sum(trade["status"] == "PENDING" for trade in trades),
                "closed": len(closed),
                "net_usdt": str(sum((Decimal(trade["net_pnl"]) for trade in closed), Decimal(0))),
                "net_r": sum(trade["net_r"] for trade in closed),
                "stress_r": sum(trade["stress_r"] for trade in closed),
                "costs_usdt": str(sum((Decimal(trade["costs"]) for trade in closed), Decimal(0))),
            },
        }
