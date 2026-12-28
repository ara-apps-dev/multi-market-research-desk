"""Test Tahap 4: strategi baseline independent, registry, dan riset OOS.

Semua test memakai data sintetis (tanpa network) dan tidak melakukan
optimasi parameter. Yang diverifikasi: kontrak sinyal, registry, pemisahan
dev/holdout kronologis, serta ledger final holdout sekali pakai.
"""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

import numpy as np
import pandas as pd

from core.config import StrategyConfig, WalkForwardConfig
from strategies.indicators import warmup_bars
from strategies.registry import available_strategies, make_strategy, param_specs
from research.strategy_research import (
    load_holdout_ledger,
    record_holdout_evaluation,
    run_final_holdout,
    run_strategy_comparison,
    split_dev_holdout,
)
from tests.helpers import (
    START_MS,
    HOUR_MS,
    cycle_ohlcv,
    make_breakout_ohlcv,
    make_ohlcv,
    make_settings,
)


def _mean_reversion_ohlcv(n: int = 300) -> pd.DataFrame:
    """Tren naik kuat dengan dip sesaat tajam: memicu entry mean reversion.

    Dip dibuat per-bar (bukan menggeser seluruh tren) agar filter regime
    (EMA slow masih naik) tetap valid saat harga turun di bawah lower band.
    """
    base = 100.0 * np.exp(0.002 * np.arange(n, dtype="float64"))
    close = base.copy()
    for i in range(120, n, 30):
        close[i] = base[i] * 0.85  # dip tajam (~15%) pada satu bar
    open_ = np.concatenate([[base[0]], close[:-1]])
    high = np.maximum(open_, close) * 1.002
    low = np.minimum(open_, close) * 0.998
    volume = np.full(n, 100.0)
    return pd.DataFrame(
        {
            "timestamp": START_MS + np.arange(n, dtype="int64") * HOUR_MS,
            "open": open_,
            "high": high,
            "low": low,
            "close": close,
            "volume": volume,
        }
    )


class TestStrategyRegistry(unittest.TestCase):
    def test_all_expected_strategies_available(self) -> None:
        names = set(available_strategies())
        self.assertEqual(
            names,
            {
                "trend_breakout",
                "ema_trend",
                "donchian_breakout",
                "momentum",
                "mean_reversion",
                "buy_hold",
            },
        )

    def test_make_strategy_unknown_raises(self) -> None:
        with self.assertRaises(ValueError):
            make_strategy("tidak_ada")

    def test_make_strategy_returns_named_instance(self) -> None:
        for name in available_strategies():
            strategy = make_strategy(name, StrategyConfig())
            self.assertEqual(strategy.name, name)

    def test_param_specs_buy_hold_empty(self) -> None:
        self.assertEqual(param_specs("buy_hold"), ())
        # Strategi aktif punya setidaknya satu parameter yang bisa diuji.
        self.assertGreater(len(param_specs("donchian_breakout")), 0)

    def test_param_specs_unknown_returns_empty(self) -> None:
        self.assertEqual(param_specs("tidak_ada"), ())


class TestBaselineStrategies(unittest.TestCase):
    """Kontrak sinyal untuk setiap strategi aktif + benchmark."""

    def _datasets(self) -> dict[str, pd.DataFrame]:
        return {
            "ema_trend": make_ohlcv(400, drift=0.003, vol=0.005),
            "donchian_breakout": make_breakout_ohlcv(200),
            "momentum": make_ohlcv(400, drift=0.003, vol=0.005),
            "mean_reversion": _mean_reversion_ohlcv(300),
        }

    def test_contract_dtypes_and_atr(self) -> None:
        warmup = warmup_bars(StrategyConfig())
        for name, df in self._datasets().items():
            with self.subTest(strategy=name):
                out = make_strategy(name).generate_signals(df)
                self.assertEqual(out["entry_signal"].dtype, bool)
                self.assertEqual(out["exit_signal"].dtype, bool)
                self.assertFalse(pd.isna(out["entry_signal"]).any())
                self.assertFalse(pd.isna(out["exit_signal"]).any())
                # Kontrak engine: atr wajib ada, finite, dan > 0 setelah warmup.
                atr = out["atr"].to_numpy(dtype="float64")[warmup:]
                self.assertTrue(np.isfinite(atr).all())
                self.assertTrue((atr > 0).all())
                # Tidak ada entry di zona warmup.
                self.assertFalse(out["entry_signal"].iloc[:warmup].any())

    def test_each_strategy_generates_entry_on_designed_data(self) -> None:
        for name, df in self._datasets().items():
            with self.subTest(strategy=name):
                out = make_strategy(name).generate_signals(df)
                self.assertTrue(
                    out["entry_signal"].any(),
                    f"{name} seharusnya menghasilkan sinyal entry pada data "
                    "sintetis yang dirancang untuknya",
                )

    def test_buy_hold_single_entry_after_warmup(self) -> None:
        df = make_ohlcv(200, drift=0.001, vol=0.004)
        out = make_strategy("buy_hold").generate_signals(df)
        warmup = warmup_bars(StrategyConfig())
        self.assertEqual(int(out["entry_signal"].sum()), 1)
        self.assertEqual(int(out["entry_signal"].idxmax()), warmup)
        self.assertFalse(out["exit_signal"].any())

    def test_buy_hold_short_frame_has_no_entry(self) -> None:
        """Frame terlalu pendek -> tidak ada entry (dihindari crash)."""
        df = make_ohlcv(warmup_bars(StrategyConfig()), drift=0.0, vol=0.001)
        out = make_strategy("buy_hold").generate_signals(df)
        self.assertFalse(out["entry_signal"].any())


class TestSplitDevHoldout(unittest.TestCase):
    def test_chronological_no_overlap(self) -> None:
        df = cycle_ohlcv(n_cycles=16)
        split = split_dev_holdout(df, holdout_ratio=0.2)
        self.assertEqual(split.dev_bars + split.holdout_bars, len(df))
        # Holdout adalah bagian paling akhir (kronologis), tanpa overlap.
        self.assertEqual(int(split.holdout["timestamp"].iloc[0]),
                         int(df["timestamp"].iloc[split.dev_bars]))
        self.assertLess(int(split.dev["timestamp"].iloc[-1]),
                        int(split.holdout["timestamp"].iloc[0]))
        # Total bar terjaga.
        self.assertGreater(split.dev_bars, 0)
        self.assertGreater(split.holdout_bars, 0)

    def test_invalid_ratio_raises(self) -> None:
        df = cycle_ohlcv(n_cycles=8)
        with self.assertRaises(ValueError):
            split_dev_holdout(df, holdout_ratio=0.0)
        with self.assertRaises(ValueError):
            split_dev_holdout(df, holdout_ratio=1.0)

    def test_too_short_raises(self) -> None:
        with self.assertRaises(ValueError):
            split_dev_holdout(make_ohlcv(60), holdout_ratio=0.2, min_bars=100)


class TestStrategyComparison(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.settings = make_settings(Path(self.tmp.name))
        self.df = cycle_ohlcv(n_cycles=16)
        self.wf_cfg = WalkForwardConfig(
            train_ratio=0.6,
            valid_ratio=0.2,
            n_folds=2,
            mode="expanding",
            purge_bars=0,
            embargo_bars=0,
            min_trades_warning=0,
        )

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_holdout_not_consumed_and_deterministic(self) -> None:
        names = ["donchian_breakout", "buy_hold"]
        first = run_strategy_comparison(
            self.settings, self.df, strategy_names=names, wf_cfg=self.wf_cfg
        )
        second = run_strategy_comparison(
            self.settings, self.df, strategy_names=names, wf_cfg=self.wf_cfg
        )
        self.assertEqual([s.name for s in first.strategies], names)
        # Deterministik.
        self.assertEqual(first.to_dict(), second.to_dict())
        # Holdout tetap disimpan, bukan dikonsumsi evaluasi ini.
        self.assertEqual(
            first.holdout_split.holdout_bars + first.holdout_split.dev_bars,
            len(self.df),
        )
        self.assertIn("holdout_hash", first.to_dict())
        # Ringkasan tidak gagal saat tidak ada trade.
        self.assertIn("STRATEGY RESEARCH", first.summary())

    def test_unknown_strategy_raises(self) -> None:
        with self.assertRaises(ValueError):
            run_strategy_comparison(
                self.settings, self.df, strategy_names=["tidak_ada"], wf_cfg=self.wf_cfg
            )


class TestFinalHoldout(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.settings = make_settings(self.root)
        self.df = cycle_ohlcv(n_cycles=16)
        self.ledger = self.root / "ledger.json"

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_ledger_records_and_repeat_warns(self) -> None:
        report = run_final_holdout(
            self.settings,
            self.df,
            strategy_names=["buy_hold"],
            holdout_ratio=0.2,
            ledger_path=self.ledger,
        )
        self.assertTrue(self.ledger.exists())
        records = load_holdout_ledger(self.ledger)
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0]["sha256"], report.holdout_hash)
        self.assertEqual(records[0]["strategies"], ["buy_hold"])
        # Evaluasi pertama pada hash baru: tanpa peringatan "sudah pernah".
        self.assertFalse(any("SUDAH pernah" in w for w in report.warnings))

        # Evaluasi kedua pada hash yang sama -> peringatan keras.
        second = run_final_holdout(
            self.settings,
            self.df,
            strategy_names=["buy_hold"],
            holdout_ratio=0.2,
            ledger_path=self.ledger,
        )
        self.assertTrue(any("SUDAH pernah" in w for w in second.warnings))
        self.assertEqual(len(load_holdout_ledger(self.ledger)), 2)

    def test_buy_hold_holdout_evaluated(self) -> None:
        report = run_final_holdout(
            self.settings,
            self.df,
            strategy_names=["buy_hold"],
            holdout_ratio=0.2,
            ledger_path=self.ledger,
        )
        self.assertEqual(len(report.results), 1)
        result = report.results[0]
        self.assertEqual(result.name, "buy_hold")
        self.assertEqual(int(result.metrics["num_trades"]), 1)
        self.assertIn("total_return_pct", result.metrics)

    def test_repeat_without_ledger_has_no_warning(self) -> None:
        """Tanpa ledger, modul tidak bisa mendeteksi pengulangan (dokumentasi)."""
        report = run_final_holdout(
            self.settings, self.df, strategy_names=["buy_hold"], ledger_path=None
        )
        self.assertFalse(any("SUDAH pernah" in w for w in report.warnings))


class TestHoldoutLedgerHelpers(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.ledger = Path(self.tmp.name) / "nested" / "ledger.json"

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_missing_ledger_returns_empty(self) -> None:
        self.assertEqual(load_holdout_ledger(self.ledger), [])

    def test_corrupt_ledger_returns_empty(self) -> None:
        self.ledger.parent.mkdir(parents=True, exist_ok=True)
        self.ledger.write_text("bukan json", encoding="utf-8")
        self.assertEqual(load_holdout_ledger(self.ledger), [])

    def test_record_appends_atomically(self) -> None:
        record_holdout_evaluation(self.ledger, {"sha256": "a"})
        record_holdout_evaluation(self.ledger, {"sha256": "b"})
        records = load_holdout_ledger(self.ledger)
        self.assertEqual([r["sha256"] for r in records], ["a", "b"])


if __name__ == "__main__":
    unittest.main()
