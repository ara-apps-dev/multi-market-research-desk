import sqlite3
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase

from analysis.forward_validation import frozen_code, initialize
from dashboard.mt5_bridge import BRIDGE_NAME, SnapshotPublisher
from dashboard.validation_progress import read_progress


class DashboardBridgeTests(TestCase):
    def test_only_fresh_safe_snapshots_are_written(self):
        with TemporaryDirectory() as directory:
            target = Path(directory) / "MQL5" / "Files"
            target.mkdir(parents=True)
            publisher = SnapshotPublisher(target)
            old = datetime.now(timezone.utc) - timedelta(days=1)
            current = datetime.now(timezone.utc)
            result = SimpleNamespace(
                snapshot={"asof_utc": old.isoformat(), "data_status": "OK"},
                opportunity={"open_trade_command": False},
                lines=lambda: "STAGE8_SNAPSHOT|test\n",
            )
            with self.assertRaises(ValueError):
                publisher.publish(result)
            self.assertFalse((target / BRIDGE_NAME).exists())
            result.snapshot["asof_utc"] = current.isoformat()
            result.opportunity["open_trade_command"] = True
            with self.assertRaises(ValueError):
                publisher.publish(result)
            result.opportunity["open_trade_command"] = False
            publisher.publish(result)
            self.assertEqual((target / BRIDGE_NAME).read_text(), result.lines())
            self.assertEqual(publisher.status()["state"], "WRITTEN")
            publisher.fail("feed stalled")
            status = publisher.status()
            self.assertEqual(status["state"], "ERROR")
            self.assertEqual(status["asof_utc"], current.isoformat())

    def test_unrelated_directory_is_rejected(self):
        with TemporaryDirectory() as directory, self.assertRaises(ValueError):
            SnapshotPublisher(directory)


class ValidationProgressTests(TestCase):
    def test_display_empty_cohort_with_no_orders_without_changing_ledger(self):
        with TemporaryDirectory() as directory:
            ledger = Path(directory) / "test.sqlite3"
            with closing(sqlite3.connect(ledger)) as conn:
                initialize(conn, frozen_code())
            original = ledger.read_bytes()
            progress = read_progress(ledger)
            self.assertEqual(ledger.read_bytes(), original)
            self.assertEqual(progress["positions"]["closed"], 0)
            self.assertEqual(progress["positions"]["net_usdt"], "0")
            self.assertFalse(progress["gates"]["closed_trades"])
            self.assertEqual(progress["demo_orders"], "OFF")
            self.assertEqual(progress["real_orders"], "OFF")
