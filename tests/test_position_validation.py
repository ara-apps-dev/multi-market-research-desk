import sqlite3
import unittest
from unittest.mock import patch

from analysis import forward_validation as validation
from analysis.position_sim import Candle, MINUTE, simulate_position
from analysis.trade_plan import PlanningInputs


def plan(short=False):
    return {
        "decision": "HYPOTHETICAL_PLAN", "open_trade_command": False,
        "entry_zone": {"lower": 99, "upper": 101}, "reference_entry": 99 if short else 101,
        "stop_price": 105 if short else 95, "estimated_total_loss_at_stop": 14,
        "allocations": [
            {"label": "TP1", "target": 93 if short else 107, "lots": 1},
            {"label": "TP2", "target": 89 if short else 111, "lots": 1},
        ],
        "break_even": {"price": 98 if short else 102},
    }


def inputs():
    values = validation.inputs_at({"lower": 99, "upper": 101}, "UP")
    values.update(spread_price="1", round_trip_commission_per_lot="0")
    return PlanningInputs.from_mapping(values)


def bar(minute, op, hi, lo, cl):
    return Candle(minute * MINUTE, op, hi, lo, cl)


class PositionSimulationTests(unittest.TestCase):
    def evaluate(self, bars, *, short=False, through=3, hold=60, expiry=4):
        return simulate_position(plan(short), "DOWN" if short else "UP", MINUTE, expiry * MINUTE,
                                 bars, through * MINUTE, inputs(), hold_minutes=hold)

    def test_ignores_signal_bar_and_open_bar(self):
        result = self.evaluate([bar(0, 100, 111, 99, 110), bar(1, 103, 104, 100, 101),
                                bar(2, 100, 110, 96, 104)], through=2)
        self.assertEqual(result["status"], "PENDING")
        self.assertIsNone(result["entry_ms"])

    def test_stop_wins_ambiguous_candle_and_gap_fills_worse(self):
        result = self.evaluate([bar(1, 100, 112, 95, 110)], through=2)
        self.assertEqual([x["kind"] for x in result["fills"]], ["STOP"])
        self.assertEqual(result["net_pnl"], "-12")
        result = self.evaluate([bar(1, 100, 101, 99, 100), bar(2, 91, 94, 89, 92)])
        self.assertEqual(result["fills"][0]["price"], "91")

    def test_partial_exit_and_next_bar_break_even(self):
        result = self.evaluate([bar(1, 100, 107, 96, 103), bar(2, 103, 105, 102, 103)])
        self.assertEqual([x["kind"] for x in result["fills"]], ["TP1", "BREAK_EVEN_STOP"])
        self.assertEqual(result["net_pnl"], "7")
        self.assertLess(result["stress_r"], result["net_r"])
        self.assertFalse(result["orders_emitted"])

    def test_short_direction_and_time_exit(self):
        result = self.evaluate([bar(1, 100, 104, 93, 99), bar(2, 99, 101, 96, 97)], short=True)
        self.assertEqual([x["kind"] for x in result["fills"]], ["TP1", "BREAK_EVEN_STOP"])
        timed = self.evaluate([bar(1, 100, 104, 97, 104)], through=2, hold=1)
        self.assertEqual(timed["fills"][0]["kind"], "TIME_EXIT")
        self.assertEqual(timed["resolved_ms"], 2 * MINUTE)

    def test_missing_evidence_and_expiry(self):
        result = self.evaluate([bar(2, 100, 106, 95, 100)])
        self.assertEqual(result["status"], "EVIDENCE_GAP")
        result = self.evaluate([bar(1, 102, 105, 100, 101), bar(2, 103, 104, 99, 102)], expiry=3)
        self.assertEqual(result["status"], "EXPIRED_UNFILLED")
        self.assertIsNone(result["entry_ms"])


class ProspectiveValidationTests(unittest.TestCase):
    def test_freeze_fails_closed_when_any_relevant_source_changes(self):
        with sqlite3.connect(":memory:") as conn, patch.object(validation, "stamp", return_value=1000):
            self.assertEqual(validation.initialize(conn, {"source.py": "a"}), 1000)
            self.assertEqual(validation.check_protocol(conn, {"source.py": "a"}), 1000)
            with self.assertRaises(RuntimeError):
                validation.check_protocol(conn, {"source.py": "b"})
            report = validation.report(conn, 1000)
        self.assertFalse(report["strategy_gate_passed"])
        self.assertFalse(report["demo_order_ready"])
        self.assertFalse(report["orders_emitted"])
        self.assertEqual(report["real_orders"], "OFF")

    def test_positive_stress_lower_bound_only_after_required_days(self):
        self.assertIsNone(validation._lower_bound([1.0] * 29))
        self.assertEqual(validation._lower_bound([1.0] * 30), 1.0)

    def test_replay_deduplicates_and_prevents_overlapping_positions(self):
        import json
        from dataclasses import asdict

        with sqlite3.connect(":memory:") as conn, patch.object(validation, "stamp", return_value=0):
            validation.initialize(conn, {})
            config = {k: str(v) for k, v in asdict(inputs()).items()}
            for cutoff, key, earliest in [(1, "first", 1), (2, "first", 2), (3, "overlap", 2),
                                          (4, "new", 3)]:
                conn.execute("INSERT INTO observations VALUES (?,?,?,?,?,?,?,?,?,?)", (
                    cutoff, cutoff, "HYPOTHETICAL_PLAN", "[]", key, "UP", earliest * MINUTE,
                    4 * MINUTE, json.dumps(plan()), json.dumps(config),
                ))
            conn.executemany("INSERT INTO candles VALUES (?,?,?,?,?)", [
                (MINUTE, 100, 101, 99, 100), (2 * MINUTE, 99, 101, 94, 96),
                (3 * MINUTE, 100, 111, 99, 110),
            ])
            positions = validation.outcomes(conn, 4 * MINUTE)
        self.assertEqual([pos["entry_ms"] for pos in positions], [MINUTE, 3 * MINUTE])
        self.assertEqual([pos["status"] for pos in positions], ["CLOSED", "CLOSED"])
