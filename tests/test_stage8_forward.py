"""Stage 8 Forward Collector contracts using only temporary synthetic stores."""

from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

import pandas as pd

from forward import manifest
from core.lockfile import FileLock
from forward.collector import (
    COLLECTION_LOCK, STAGED_PARTITION, ForwardCollector, ForwardCollectorError,
    validate_candles, verify_forward_store,
)
from market_data.storage import OHLCV_COLUMNS, dataset_hash, load_dataset_metadata
from tests.helpers import START_MS

HOUR = 3_600_000
FEB = int(pd.Timestamp("2024-02-01T00:00:00Z").timestamp() * 1000)


def _frame(*timestamps, close=100.0):
    return pd.DataFrame(
        [(ts, 100.0, 105.0, 95.0, close, 10.0) for ts in timestamps], columns=OHLCV_COLUMNS
    )


class Stage8ForwardCollectorTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.ledger = self.root / "synthetic_ledger.json"
        self.enterContext(patch("research.research_walk_forward.DEFAULT_LEDGER_PATH", self.ledger))
        self.collector = ForwardCollector(self.root)

    def _collect(self, rows, *, since=None, now=None, dry_run=False):
        with patch.object(self.collector, "fetch_ohlcv", side_effect=[rows, _frame()]):
            return self.collector.collect("1h", since_ms=since, now_ms=now, dry_run=dry_run)

    def test_only_fully_closed_candles_and_valid_ohlcv_survive(self):
        rows = _frame(START_MS, START_MS + HOUR, START_MS + 2 * HOUR, START_MS + HOUR)
        rows.loc[1, "high"] = 90.0
        clean, problems, forming = validate_candles(rows, HOUR, now_ms=START_MS + 2 * HOUR)
        self.assertEqual(list(clean["timestamp"]), [START_MS, START_MS + HOUR])
        self.assertEqual(problems, [{"type": "invalid_ohlcv", "count": 1}])
        self.assertEqual(forming, 1)

    def test_nonfinite_values_and_fractional_timestamp_are_rejected(self):
        rows = _frame(float(START_MS), START_MS + HOUR + 0.5, START_MS + 2 * HOUR, float("inf"))
        rows.loc[2, "volume"] = float("inf")
        clean, problems, _ = validate_candles(rows, HOUR)
        self.assertEqual(list(clean["timestamp"]), [START_MS])
        self.assertEqual(sum(problem["count"] for problem in problems), 3)

    def test_dry_run_previews_partitions_without_writing(self):
        result = self._collect(_frame(FEB - HOUR, FEB), since=FEB - HOUR, now=FEB + HOUR, dry_run=True)
        self.assertEqual(result.new_bars, 2)
        self.assertEqual(len(result.partitions), 2)
        self.assertFalse(manifest.forward_root(self.root).exists())

    def test_overlap_is_logged_and_existing_values_are_preserved(self):
        self._collect(_frame(FEB), since=FEB, now=FEB + HOUR)
        result = self._collect(_frame(FEB, FEB + HOUR, close=102), since=FEB, now=FEB + 2 * HOUR)
        path = manifest.partition_path(self.root, "BTC/USDT", "1h", FEB)
        self.assertEqual(list(manifest.load_partition(path)["close"]), [100, 102])
        self.assertEqual((result.new_bars, result.ignored_existing), (1, 1))
        self.assertEqual(result.anomalies[0]["action"], "KEEP_STORED")
        self.assertTrue(verify_forward_store(self.root)["ok"])
        before = path.read_bytes()
        repeat = self._collect(_frame(FEB, FEB + HOUR), since=FEB, now=FEB + 2 * HOUR)
        self.assertEqual(repeat.new_bars, 0)
        self.assertEqual(path.read_bytes(), before)

    def test_explicit_since_does_not_backfill_before_timeframe_watermark(self):
        self._collect(_frame(FEB), since=FEB, now=FEB + HOUR)
        result = self._collect(_frame(FEB - HOUR, FEB + HOUR), since=FEB - HOUR, now=FEB + 2 * HOUR)
        older = manifest.partition_path(self.root, "BTC/USDT", "1h", FEB - HOUR)
        self.assertFalse(older.exists())
        self.assertEqual((result.new_bars, result.ignored_older), (1, 1))

    def test_gap_across_months_is_logged_without_filling_bars(self):
        self._collect(_frame(FEB - 2 * HOUR), since=FEB - 2 * HOUR, now=FEB - HOUR)
        result = self._collect(_frame(FEB + HOUR), now=FEB + 2 * HOUR)
        self.assertEqual(result.new_bars, 1)
        self.assertEqual(result.gaps[0]["missing_bars"], 2)
        log = manifest.forward_root(self.root) / manifest.GAPS_LOG
        self.assertEqual(json.loads(log.read_text())["before_ms"], FEB + HOUR)

    def test_unordered_batch_advances_cursor_from_maximum_timestamp(self):
        with patch.object(self.collector, "fetch_ohlcv", side_effect=[_frame(FEB + HOUR, FEB), _frame()]) as fetch:
            self.collector.collect("1h", since_ms=FEB, now_ms=FEB + 3 * HOUR, dry_run=True)
        self.assertEqual([call.kwargs["since_ms"] for call in fetch.call_args_list], [FEB, FEB + 2 * HOUR])

    def test_public_fetch_reports_malformed_rows_and_records_fallback_source(self):
        exchange = Mock(has={"fetchOHLCV": True})
        rows = _frame(FEB, FEB + HOUR + 0.5, float("inf")).values.tolist()
        exchange.fetch_ohlcv.side_effect = [rows, []]
        with patch.object(self.collector, "_create_exchange", side_effect=[RuntimeError("offline"), exchange]):
            result = self.collector.collect("1h", since_ms=FEB, now_ms=FEB + 3 * HOUR, dry_run=True)
        self.assertEqual(result.source, "ccxt:kraken")
        self.assertEqual(result.new_bars, 1)
        self.assertEqual(sum(problem["count"] for problem in result.errors), 2)
        self.assertEqual([call.kwargs["since"] for call in exchange.fetch_ohlcv.call_args_list], [FEB, FEB + HOUR])

    def test_incoming_synthetic_holdout_hash_is_rejected_before_partition_write(self):
        rows = _frame(FEB)
        self.ledger.write_text(json.dumps([{"sha256": dataset_hash(rows)}]))
        result = self._collect(rows, since=FEB, now=FEB + HOUR)
        self.assertEqual(result.new_bars, 0)
        self.assertFalse(result.integrity_ok)
        self.assertFalse(manifest.partition_path(self.root, "BTC/USDT", "1h", FEB).exists())

    def test_interrupted_manifest_write_is_repaired_on_next_collection(self):
        self._collect(_frame(FEB), since=FEB, now=FEB + HOUR)
        with patch.object(manifest, "save_manifest", side_effect=OSError("interrupted write")):
            with self.assertRaisesRegex(OSError, "interrupted write"):
                self._collect(_frame(FEB + HOUR), now=FEB + 2 * HOUR)
        self.assertFalse(verify_forward_store(self.root)["ok"])
        with patch.object(self.collector, "fetch_ohlcv") as fetch:
            retry = self.collector.collect("1h", now_ms=FEB + 2 * HOUR)
        fetch.assert_not_called()
        self.assertEqual(retry.new_bars, 0)
        self.assertTrue(verify_forward_store(self.root)["ok"])
        path = manifest.partition_path(self.root, "BTC/USDT", "1h", FEB)
        self.assertEqual(list(manifest.load_partition(path)["timestamp"]), [FEB, FEB + HOUR])
        entry = manifest.load_manifest(self.root)["timeframes"]["1h"]["files"][0]
        metadata = load_dataset_metadata(path)
        self.assertEqual((metadata["bars"], metadata["sha256"]), (2, entry["sha256"]))

    def test_retry_publishes_staged_csv_when_interrupted_before_replace(self):
        self._collect(_frame(FEB), since=FEB, now=FEB + HOUR)
        path = manifest.partition_path(self.root, "BTC/USDT", "1h", FEB)
        replace = os.replace

        def interrupt_publish(src, dst):
            if Path(src).name == STAGED_PARTITION:
                raise OSError("interrupted before publish")
            return replace(src, dst)

        with patch("forward.collector.os.replace", side_effect=interrupt_publish):
            with self.assertRaisesRegex(OSError, "interrupted before publish"):
                self._collect(_frame(FEB + HOUR), now=FEB + 2 * HOUR)
        self.assertEqual(list(manifest.load_partition(path)["timestamp"]), [FEB])
        self.assertTrue(verify_forward_store(self.root)["pending_write"])
        with patch.object(self.collector, "fetch_ohlcv") as fetch:
            self.collector.collect("1h", now_ms=FEB + 2 * HOUR)
        fetch.assert_not_called()
        self.assertEqual(list(manifest.load_partition(path)["timestamp"]), [FEB, FEB + HOUR])
        self.assertTrue(verify_forward_store(self.root)["ok"])

    def test_second_writer_is_rejected_before_fetch(self):
        lock = manifest.forward_root(self.root) / COLLECTION_LOCK
        with FileLock(lock), patch.object(self.collector, "fetch_ohlcv") as fetch:
            with self.assertRaisesRegex(ForwardCollectorError, "terkunci"):
                self.collector.collect("1h", since_ms=FEB, now_ms=FEB + HOUR)
        fetch.assert_not_called()

    def test_retry_after_gap_log_write_does_not_duplicate_gap(self):
        self._collect(_frame(FEB), since=FEB, now=FEB + HOUR)
        append = manifest.append_gap_records

        def interrupt_after_log(data_dir, records):
            append(data_dir, records)
            raise OSError("interrupted after gap log")

        with patch.object(manifest, "append_gap_records", side_effect=interrupt_after_log):
            with self.assertRaisesRegex(OSError, "interrupted after gap log"):
                self._collect(_frame(FEB + 2 * HOUR), now=FEB + 3 * HOUR)
        self.assertFalse(verify_forward_store(self.root)["ok"])
        self.collector.collect("1h", now_ms=FEB + 3 * HOUR)
        self.assertTrue(verify_forward_store(self.root)["ok"])
        log = manifest.forward_root(self.root) / manifest.GAPS_LOG
        self.assertEqual(len(log.read_text().splitlines()), 1)

    def test_verify_checks_root_and_detects_missing_modified_or_untracked_file(self):
        self._collect(_frame(FEB), since=FEB, now=FEB + HOUR)
        saved = manifest.load_manifest(self.root)
        incorrect = {**saved, "hash_chain": {**saved["hash_chain"], "root": "0" * 64}}
        self.assertFalse(manifest.verify_chain(incorrect)["ok"])
        path = manifest.partition_path(self.root, "BTC/USDT", "1h", FEB)
        raw = path.read_bytes()
        path.write_bytes(raw + b"\n")
        self.assertIn(path.name, verify_forward_store(self.root)["files"]["mismatched"])
        path.unlink()
        self.assertIn(path.name, verify_forward_store(self.root)["files"]["missing"])
        path.write_bytes(raw)
        other = manifest.partition_path(self.root, "BTC/USDT", "1h", FEB - HOUR)
        other.write_bytes(raw)
        result = verify_forward_store(self.root)
        self.assertFalse(result["ok"])
        self.assertIn(other.name, result["files"]["untracked"])

    def test_cli_json_dry_run_is_machine_readable_and_keeps_store_read_only(self):
        from main import build_parser, cmd_stage8_collect

        args = build_parser().parse_args(["stage8-collect", "--timeframes", "1h", "--dry-run", "--json"])
        output = StringIO()
        with (
            patch("main.DATA_DIR", self.root),
            patch("forward.collector.time.time", return_value=(FEB + HOUR) / 1000),
            patch.object(ForwardCollector, "fetch_ohlcv", side_effect=[_frame(FEB), _frame()]),
            redirect_stdout(output),
            redirect_stderr(StringIO()),
        ):
            self.assertEqual(cmd_stage8_collect(args), 0)
        self.assertEqual(json.loads(output.getvalue())[0]["new_bars"], 1)
        self.assertFalse(manifest.forward_root(self.root).exists())

    def test_cli_verify_checks_local_store_without_connecting(self):
        from main import build_parser, cmd_stage8_collect

        self._collect(_frame(FEB), since=FEB, now=FEB + HOUR)
        args = build_parser().parse_args(["stage8-collect", "--verify"])
        path = manifest.partition_path(self.root, "BTC/USDT", "1h", FEB)
        for expected in (0, 1):
            with self.subTest(expected=expected), patch("main.DATA_DIR", self.root), (
                patch.object(ForwardCollector, "connect", side_effect=AssertionError("unexpected network"))
            ), redirect_stdout(StringIO()) as output:
                self.assertEqual(cmd_stage8_collect(args), expected)
                self.assertEqual(json.loads(output.getvalue())["ok"], expected == 0)
            path.write_bytes(b"modified\n")


if __name__ == "__main__":
    unittest.main()
