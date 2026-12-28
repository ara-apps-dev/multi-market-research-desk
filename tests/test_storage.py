"""Test penyimpanan CSV OHLCV."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

import pandas as pd

from market_data.storage import (
    build_dataset_metadata,
    dataset_hash,
    last_timestamp,
    load_dataset_metadata,
    load_ohlcv,
    normalize_ohlcv,
    ohlcv_path,
    save_ohlcv,
    upsert_ohlcv,
    validate_dataset,
    write_dataset_metadata,
)
from tests.helpers import HOUR_MS, make_ohlcv


class TestStorage(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_roundtrip(self) -> None:
        df = make_ohlcv(50)
        path = self.dir / "test.csv"
        save_ohlcv(df, path)
        loaded = load_ohlcv(path)
        pd.testing.assert_frame_equal(
            normalize_ohlcv(df).reset_index(drop=True), loaded.reset_index(drop=True)
        )

    def test_upsert_deduplicates_and_keeps_latest(self) -> None:
        df = make_ohlcv(10)
        path = self.dir / "test.csv"
        save_ohlcv(df, path)

        updated = df.iloc[-3:].copy()
        updated.loc[updated.index[-1], "close"] = 12345.0
        merged = upsert_ohlcv(updated, path)

        self.assertEqual(len(merged), 10)
        self.assertAlmostEqual(float(merged["close"].iloc[-1]), 12345.0)

    def test_missing_file_raises(self) -> None:
        with self.assertRaises(FileNotFoundError):
            load_ohlcv(self.dir / "missing.csv")

    def test_last_timestamp(self) -> None:
        df = make_ohlcv(5)
        self.assertEqual(last_timestamp(df), int(df["timestamp"].iloc[-1]))
        self.assertIsNone(last_timestamp(df.iloc[0:0]))

    def test_path_naming(self) -> None:
        path = ohlcv_path("BTC/USDT", "1h", self.dir)
        self.assertEqual(path.name, "ohlcv_BTCUSDT_1h.csv")


class TestDatasetMetadata(unittest.TestCase):
    """Hash, validasi kualitas, dan metadata dataset (Bagian 2)."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_hash_deterministic_and_content_sensitive(self) -> None:
        df = make_ohlcv(50)
        self.assertEqual(dataset_hash(df), dataset_hash(df.copy()))
        mutated = df.copy()
        mutated.loc[10, "close"] = float(mutated.loc[10, "close"]) + 1.0
        self.assertNotEqual(dataset_hash(df), dataset_hash(mutated))

    def test_hash_order_independent(self) -> None:
        """Hash memakai data ternormalisasi (urutan baris tidak berpengaruh)."""
        df = make_ohlcv(20)
        shuffled = df.sample(frac=1.0, random_state=1)
        self.assertEqual(dataset_hash(df), dataset_hash(shuffled))

    def test_validate_clean_dataset(self) -> None:
        report = validate_dataset(make_ohlcv(100), HOUR_MS)
        self.assertTrue(report["complete"])
        self.assertEqual(report["duplicates"], 0)
        self.assertEqual(report["gaps"], 0)
        self.assertEqual(report["invalid_ohlcv"], 0)
        self.assertEqual(report["bars"], 100)

    def test_validate_detects_gap_duplicate_and_invalid(self) -> None:
        df = make_ohlcv(50)
        df.loc[20, "timestamp"] += 2 * HOUR_MS  # gap 1 bar
        df.loc[30, "high"] = 0.0  # harga invalid
        report = validate_dataset(df, HOUR_MS)
        self.assertFalse(report["complete"])
        self.assertGreaterEqual(report["gaps"], 1)
        self.assertGreaterEqual(report["invalid_ohlcv"], 1)

        dup = make_ohlcv(10)
        dup = pd.concat([dup, dup.iloc[[5]]], ignore_index=True)
        dup_report = validate_dataset(dup, HOUR_MS)
        self.assertEqual(dup_report["duplicates"], 1)

    def test_metadata_roundtrip(self) -> None:
        df = make_ohlcv(30)
        csv_path = self.dir / "ohlcv_BTCUSDT_1h.csv"
        save_ohlcv(df, csv_path)
        meta = build_dataset_metadata(
            df,
            symbol="BTC/USDT",
            timeframe="1h",
            timeframe_ms=HOUR_MS,
            source="ccxt:binance",
        )
        self.assertEqual(meta["bars"], 30)
        self.assertEqual(meta["source"], "ccxt:binance")
        self.assertTrue(meta["validation"]["complete"])
        self.assertIsNotNone(meta["start_utc"])
        self.assertEqual(len(str(meta["sha256"])), 64)

        path = write_dataset_metadata(csv_path, meta)
        self.assertTrue(path.exists())
        loaded = load_dataset_metadata(csv_path)
        self.assertEqual(loaded["sha256"], meta["sha256"])
        self.assertEqual(loaded["start_ms"], meta["start_ms"])

    def test_metadata_missing_returns_none(self) -> None:
        self.assertIsNone(load_dataset_metadata(self.dir / "absent.csv"))


if __name__ == "__main__":
    unittest.main()
