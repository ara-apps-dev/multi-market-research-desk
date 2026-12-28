"""Test ML filter (dilewati bila dependency/data tidak siap)."""

from __future__ import annotations

import dataclasses
import tempfile
import unittest
from pathlib import Path

from core.config import Settings
from ml_filter.dataset import FEATURE_COLUMNS, build_dataset
from tests.helpers import make_ohlcv

try:
    import lightgbm  # noqa: F401

    LIGHTGBM_AVAILABLE = True
except Exception:  # noqa: BLE001
    LIGHTGBM_AVAILABLE = False


class TestMLDataset(unittest.TestCase):
    def test_dataset_has_no_nan_and_matches_columns(self) -> None:
        settings = Settings()
        df = make_ohlcv(400, drift=0.0002)
        X, y, meta = build_dataset(df, settings.strategy, settings.ml)
        self.assertGreater(len(X), 0)
        self.assertEqual(list(X.columns), FEATURE_COLUMNS)
        self.assertFalse(X.isna().any().any())
        self.assertFalse(y.isna().any())
        self.assertEqual(len(meta), len(X))
        self.assertIn("timestamp", meta.columns)

    def test_label_uses_future_return_only_for_target(self) -> None:
        settings = Settings()
        df = make_ohlcv(300)
        X, y, meta = build_dataset(df, settings.strategy, settings.ml)
        expected = df["close"].shift(-settings.ml.label_horizon) / df["close"] - 1.0
        idx = meta.index[0]
        self.assertAlmostEqual(float(meta.loc[idx, "forward_return"]), float(expected.loc[idx]), places=12)


@unittest.skipUnless(LIGHTGBM_AVAILABLE, "lightgbm tidak terpasang")
class TestLightGBMFilter(unittest.TestCase):
    def test_train_and_predict(self) -> None:
        from ml_filter.lightgbm_filter import LightGBMFilter

        settings = Settings()
        ml_cfg = dataclasses.replace(
            settings.ml,
            min_train_rows=200,
            n_estimators=60,
            num_leaves=7,
        )
        df = make_ohlcv(900, drift=0.0001, vol=0.006, seed=11)
        with tempfile.TemporaryDirectory() as tmp:
            model_path = Path(tmp) / "model.txt"
            ml_filter = LightGBMFilter(ml_cfg, settings.strategy, model_path=model_path)
            report = ml_filter.train(df)
            self.assertTrue(model_path.exists())
            self.assertIn("accuracy", report)
            self.assertIn("roc_auc", report)
            self.assertGreater(report["rows_train"], 0)

            proba = ml_filter.predict_proba(df)
            self.assertEqual(len(proba), len(df))
            self.assertFalse(proba.iloc[-1] != proba.iloc[-1])  # bukan NaN

    def test_insufficient_data_raises(self) -> None:
        from ml_filter.lightgbm_filter import LightGBMFilter, MLNotReadyError

        settings = Settings()
        with tempfile.TemporaryDirectory() as tmp:
            ml_filter = LightGBMFilter(settings.ml, settings.strategy, model_path=Path(tmp) / "m.txt")
            with self.assertRaises(MLNotReadyError):
                ml_filter.train(make_ohlcv(120))


if __name__ == "__main__":
    unittest.main()
