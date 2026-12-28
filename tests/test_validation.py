"""Test Tahap 3: walk-forward validation & robustness testing.

Semua test memakai data sintetis (tanpa network). Tidak ada proses tuning:
test hanya memverifikasi pembagian kronologis, tidak adanya kebocoran data
masa depan, determinisme, dan sensibilitas terhadap biaya/parameter/regime.
"""

from __future__ import annotations

import dataclasses
import json
import tempfile
import unittest
from pathlib import Path

from backtest.engine import BacktestEngine
from core.config import RobustnessConfig, WalkForwardConfig
from tests.helpers import (
    FixedSignalStrategy,
    cycle_ohlcv,
    flat_ohlcv,
    make_breakout_ohlcv,
    make_ohlcv,
    make_settings,
    regime_ohlcv,
)
from validation.robustness import run_robustness
from validation.walk_forward import MIN_WINDOW_BARS, make_folds, run_walk_forward


class TestMakeFolds(unittest.TestCase):
    """Pembagian data kronologis tanpa overlap & tanpa shuffle."""

    def setUp(self) -> None:
        self.cfg = WalkForwardConfig(
            train_ratio=0.6,
            valid_ratio=0.2,
            n_folds=3,
            mode="expanding",
            purge_bars=0,
            embargo_bars=0,
        )

    def test_chronological_no_overlap(self) -> None:
        folds = make_folds(1000, self.cfg)
        self.assertEqual(len(folds), 3)
        previous_test_end = None
        for fold in folds:
            # train -> valid -> test berurutan.
            self.assertLessEqual(fold.train.end, fold.valid.start)
            self.assertLessEqual(fold.valid.end, fold.test.start)
            self.assertLess(fold.train.start, fold.train.end)
            self.assertLess(fold.valid.start, fold.valid.end)
            self.assertLess(fold.test.start, fold.test.end)
            # Blok test berurutan dan tidak tumpang tindih.
            if previous_test_end is not None:
                self.assertGreaterEqual(fold.test.start, previous_test_end)
            previous_test_end = fold.test.end
        # Fold terakhir harus mencapai bar terakhir (test region = sisa data).
        self.assertEqual(folds[-1].test.end, 1000)

    def test_expanding_train_grows(self) -> None:
        folds = make_folds(1000, self.cfg)
        for fold in folds:
            self.assertEqual(fold.train.start, 0)

    def test_rolling_train_constant_length(self) -> None:
        cfg = dataclasses.replace(self.cfg, mode="rolling")
        folds = make_folds(1000, cfg)
        lengths = {fold.train.end - fold.train.start for fold in folds}
        self.assertEqual(len(lengths), 1, "rolling harus punya panjang train konstan")

    def test_purge_and_embargo_gaps(self) -> None:
        cfg = dataclasses.replace(self.cfg, purge_bars=7, embargo_bars=5)
        for fold in make_folds(1200, cfg):
            self.assertEqual(fold.valid.start - fold.train.end, 7)
            self.assertEqual(fold.test.start - fold.valid.end, 5)

    def test_boundaries_depend_only_on_length(self) -> None:
        """Batas fold hanya bergantung pada jumlah bar, bukan nilai harga."""
        first = make_folds(1000, self.cfg)
        second = make_folds(1000, self.cfg)
        self.assertEqual(first, second)

    def test_empty_or_too_short_raises(self) -> None:
        with self.assertRaises(ValueError):
            make_folds(0, self.cfg)
        # Region test terlalu pendek untuk 3 fold.
        with self.assertRaises(ValueError):
            make_folds(20, self.cfg)
        with self.assertRaises(ValueError):
            make_folds(20, self.cfg, min_window_bars=1000)

    def test_invalid_config_raises(self) -> None:
        with self.assertRaises(ValueError):
            make_folds(1000, dataclasses.replace(self.cfg, n_folds=0))
        with self.assertRaises(ValueError):
            make_folds(1000, dataclasses.replace(self.cfg, mode="random"))
        with self.assertRaises(ValueError):
            make_folds(1000, dataclasses.replace(self.cfg, train_ratio=0.8, valid_ratio=0.3))
        with self.assertRaises(ValueError):
            make_folds(1000, dataclasses.replace(self.cfg, train_ratio=0.0))
        with self.assertRaises(ValueError):
            make_folds(1000, dataclasses.replace(self.cfg, purge_bars=-1))
        with self.assertRaises(ValueError):
            make_folds(1000, dataclasses.replace(self.cfg, embargo_bars=-1))


class TestWalkForward(unittest.TestCase):
    """run_walk_forward pada data sintetis yang menghasilkan banyak trade."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.settings = make_settings(Path(self.tmp.name))
        self.df = cycle_ohlcv(n_cycles=16)
        self.cfg = WalkForwardConfig(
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

    def test_report_metrics_complete(self) -> None:
        report = run_walk_forward(self.settings, self.df, cfg=self.cfg)
        self.assertEqual(len(report.folds), 2)
        self.assertEqual(report.total_bars, len(self.df))
        required = {
            "final_equity",
            "total_return_pct",
            "max_drawdown_pct",
            "num_trades",
            "win_rate_pct",
            "profit_factor",
            "avg_win_usdt",
            "avg_loss_usdt",
            "expectancy_usdt",
            "exposure_pct",
            "fees_paid_usdt",
        }
        for fold in report.folds:
            for period in (fold.train, fold.valid, fold.test):
                self.assertTrue(required.issubset(period.metrics.keys()))
                self.assertIsInstance(period.buy_hold_pct, float)
            # Timestamp batas fold jelas dan terurut.
            self.assertLessEqual(fold.test.start_ts, fold.test.end_ts)
        aggregate = report.aggregate()
        self.assertEqual(aggregate["num_folds"], 2)
        self.assertEqual(
            aggregate["total_test_trades"],
            sum(f.test.metrics["num_trades"] for f in report.folds),
        )

    def test_deterministic(self) -> None:
        first = run_walk_forward(self.settings, self.df, cfg=self.cfg)
        second = run_walk_forward(self.settings, self.df, cfg=self.cfg)
        for a, b in zip(first.folds, second.folds):
            self.assertEqual(a.train.metrics, b.train.metrics)
            self.assertEqual(a.valid.metrics, b.valid.metrics)
            self.assertEqual(a.test.metrics, b.test.metrics)

    def test_future_test_data_does_not_change_past_periods(self) -> None:
        """Mutasi data test fold terakhir tidak boleh mengubah periode sebelumnya."""
        report = run_walk_forward(self.settings, self.df, cfg=self.cfg)
        future_start = report.folds[-1].fold.test.start

        mutated = self.df.copy()
        for column in ("open", "high", "low", "close"):
            mutated.loc[future_start:, column] = mutated.loc[future_start:, column] * 1.5

        mutated_report = run_walk_forward(self.settings, mutated, cfg=self.cfg)

        # Batas fold tidak boleh bergeser karena perubahan nilai data.
        self.assertEqual(
            [f.fold for f in mutated_report.folds], [f.fold for f in report.folds]
        )
        # Fold sebelumnya (train/valid/test) sepenuhnya identik.
        self.assertEqual(mutated_report.folds[0].test.metrics, report.folds[0].test.metrics)
        self.assertEqual(mutated_report.folds[0].valid.metrics, report.folds[0].valid.metrics)
        # Fold terakhir: train & valid (sebelum test) tetap identik.
        self.assertEqual(mutated_report.folds[1].train.metrics, report.folds[1].train.metrics)
        self.assertEqual(mutated_report.folds[1].valid.metrics, report.folds[1].valid.metrics)

    def test_fold_windows_match_make_folds(self) -> None:
        """Walk-forward memakai batas dari make_folds (tidak memilih dari data)."""
        report = run_walk_forward(self.settings, self.df, cfg=self.cfg)
        expected = make_folds(len(self.df), self.cfg)
        self.assertEqual([f.fold for f in report.folds], expected)

    def test_warns_on_small_samples(self) -> None:
        cfg = dataclasses.replace(self.cfg, n_folds=2, min_trades_warning=999)
        report = run_walk_forward(self.settings, make_breakout_ohlcv(200), cfg=cfg)
        warnings = [w for fold in report.folds for w in fold.warnings]
        self.assertTrue(any("warmup" in w for w in warnings))
        self.assertTrue(any("statistik belum kuat" in w for w in warnings))
        self.assertTrue(any("out-of-sample" in w for w in report.warnings))

    def test_insufficient_data_raises(self) -> None:
        with self.assertRaises(ValueError):
            run_walk_forward(self.settings, make_ohlcv(30), cfg=self.cfg)

    def test_to_dict_is_json_safe(self) -> None:
        report = run_walk_forward(self.settings, self.df, cfg=self.cfg)
        text = json.dumps(report.to_dict())
        self.assertNotIn("Infinity", text)
        self.assertNotIn("NaN", text)

    def test_signal_diagnostics_available_per_period(self) -> None:
        """Diagnostik funnel sinyal tersedia untuk periode yang dijalankan."""
        report = run_walk_forward(self.settings, self.df, cfg=self.cfg)
        required = {
            "bars",
            "warmup_bars",
            "bars_valid",
            "bars_tradeable",
            "entry_before_filter",
            "entry_after_filter",
            "rejected_adx",
            "rejected_volume",
            "positions_opened",
            "blocked_entries",
        }
        for fold in report.folds:
            for period in (fold.train, fold.valid, fold.test):
                diag = period.metrics.get("signal_diagnostics")
                self.assertIsNotNone(diag)
                self.assertTrue(required.issubset(diag.keys()))
                self.assertEqual(
                    diag["positions_opened"], period.metrics["num_trades"]
                )
            # Diagnostik ikut terserialisasi di to_dict.
            self.assertIn("signal_diagnostics", fold.test.to_dict())

    def test_zero_trade_period_warns(self) -> None:
        """Periode tanpa posisi harus memunculkan warning eksplisit."""
        cfg = dataclasses.replace(self.cfg, min_trades_warning=0, n_folds=2)
        report = run_walk_forward(self.settings, make_breakout_ohlcv(200), cfg=cfg)
        warnings = [w for fold in report.folds for w in fold.warnings]
        # Dataset breakout pendek: minimal satu periode dilewati/tanpa trade.
        self.assertTrue(
            any("0 trade" in w or "periode dilewati" in w for w in warnings),
            f"tidak ada warning 0 trade: {warnings}",
        )


class TestRobustness(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.settings = make_settings(Path(self.tmp.name))
        self.df = cycle_ohlcv(n_cycles=16)
        self.cfg = RobustnessConfig(
            fee_multipliers=(0.5, 1.0, 2.0),
            slippage_multipliers=(0.5, 1.0, 2.0),
            parameter_deltas=(-0.1, 0.1),
            regime_windows=4,
            regime_bull_pct=2.0,
            regime_bear_pct=-2.0,
            min_trades_warning=0,
        )

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_deterministic(self) -> None:
        first = run_robustness(self.settings, self.df, cfg=self.cfg)
        second = run_robustness(self.settings, self.df, cfg=self.cfg)
        self.assertEqual(first.to_dict(), second.to_dict())

    def test_fee_and_slippage_sensitivity(self) -> None:
        report = run_robustness(self.settings, self.df, cfg=self.cfg)
        by_name = {s.name: s for s in report.scenarios}
        self.assertIn("fee x0.5", by_name)
        self.assertIn("fee x2", by_name)
        self.assertIn("slippage x0.5", by_name)
        self.assertIn("slippage x2", by_name)
        # Biaya lebih rendah tidak boleh menghasilkan return lebih buruk.
        self.assertGreaterEqual(
            by_name["fee x0.5"].metrics["total_return_pct"],
            by_name["fee x2"].metrics["total_return_pct"],
        )
        self.assertGreaterEqual(
            by_name["slippage x0.5"].metrics["total_return_pct"],
            by_name["slippage x2"].metrics["total_return_pct"],
        )
        self.assertEqual(report.baseline.category, "baseline")

    def test_regime_labels_valid(self) -> None:
        report = run_robustness(self.settings, self.df, cfg=self.cfg)
        self.assertEqual(len(report.regimes), 4)
        for window in report.regimes:
            self.assertIn(window.trend_regime, {"bullish", "bearish", "sideways"})
            self.assertIn(window.vol_regime, {"high_vol", "low_vol"})
        for summary in report.regime_summary.values():
            self.assertGreaterEqual(summary["windows"], 1)

    def test_regime_diversity(self) -> None:
        """Fixture regime harus menghasilkan label bullish, bearish, sideways
        serta volatilitas tinggi dan rendah."""
        cfg = RobustnessConfig(
            fee_multipliers=(1.0,),
            slippage_multipliers=(1.0,),
            parameter_deltas=(0.0,),
            regime_windows=4,
            min_trades_warning=0,
        )
        report = run_robustness(self.settings, regime_ohlcv(120), cfg=cfg)
        trends = {w.trend_regime for w in report.regimes}
        vols = {w.vol_regime for w in report.regimes}
        self.assertEqual(trends, {"bullish", "bearish", "sideways"})
        self.assertEqual(vols, {"high_vol", "low_vol"})
        self.assertTrue({"bullish", "bearish", "sideways", "high_vol", "low_vol"}
                        .issubset(report.regime_summary.keys()))

    def test_regime_window_return_is_strategy_not_buy_hold(self) -> None:
        """Regresi: return per regime harus return strategi, bukan buy-and-hold."""
        report = run_robustness(self.settings, self.df, cfg=self.cfg)
        n = len(self.df)
        for i, window in enumerate(report.regimes):
            start = int(round(i * n / self.cfg.regime_windows))
            end = int(round((i + 1) * n / self.cfg.regime_windows))
            frame = self.df.iloc[start:end]
            expected_bh = (
                float(frame["close"].iloc[-1]) / float(frame["close"].iloc[0]) - 1.0
            ) * 100.0
            self.assertAlmostEqual(window.buy_hold_pct, expected_bh, places=6)
            self.assertAlmostEqual(
                window.return_pct, window.metrics["total_return_pct"], places=9
            )

    def test_to_dict_is_json_safe(self) -> None:
        report = run_robustness(self.settings, self.df, cfg=self.cfg)
        text = json.dumps(report.to_dict())
        self.assertNotIn("Infinity", text)
        self.assertNotIn("NaN", text)

    def test_invalid_config_raises(self) -> None:
        with self.assertRaises(ValueError):
            run_robustness(self.settings, self.df,
                           cfg=dataclasses.replace(self.cfg, regime_windows=0))
        with self.assertRaises(ValueError):
            run_robustness(self.settings, make_ohlcv(10), cfg=self.cfg)


class TestCostSensitivity(unittest.TestCase):
    """Fee/slippage harus benar-benar memengaruhi hasil (deterministik)."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.settings = make_settings(self.root)
        self.df = flat_ohlcv(20)
        # Entry di open bar 5 (=100), exit saat open bar 10 melonjak ke 120.
        self.df.loc[10, ["open", "high", "low", "close"]] = [120.0, 121.0, 119.0, 120.0]
        self.strategy = FixedSignalStrategy(entry_index=4, exit_index=9, atr=1.0)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _final_equity(self, *, fee_pct: float, slippage_pct: float) -> float:
        settings = dataclasses.replace(
            self.settings,
            backtest=dataclasses.replace(
                self.settings.backtest, fee_pct=fee_pct, slippage_pct=slippage_pct
            ),
        )
        result = BacktestEngine(settings, strategy=self.strategy).run(self.df)
        self.assertEqual(len(result.trades), 1)
        return float(result.metrics["final_equity"])

    def test_higher_fee_reduces_equity(self) -> None:
        no_fee = self._final_equity(fee_pct=0.0, slippage_pct=0.0005)
        high_fee = self._final_equity(fee_pct=0.01, slippage_pct=0.0005)
        self.assertGreater(no_fee, high_fee)

    def test_higher_slippage_reduces_equity(self) -> None:
        no_slip = self._final_equity(fee_pct=0.001, slippage_pct=0.0)
        high_slip = self._final_equity(fee_pct=0.001, slippage_pct=0.01)
        self.assertGreater(no_slip, high_slip)


class TestRobustnessGenericStrategies(unittest.TestCase):
    """Robustness harus generik: parameter scenario mengikuti strategi terpilih."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.settings = make_settings(Path(self.tmp.name))
        self.df = cycle_ohlcv(n_cycles=16)
        self.cfg = RobustnessConfig(
            fee_multipliers=(1.0, 2.0),
            slippage_multipliers=(1.0, 2.0),
            parameter_deltas=(-0.1, 0.1),
            regime_windows=2,
            regime_bull_pct=2.0,
            regime_bear_pct=-2.0,
            min_trades_warning=0,
        )

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _run(self, name: str):
        from strategies.registry import make_strategy

        strategy = make_strategy(name, self.settings.strategy)
        return run_robustness(self.settings, self.df, strategy=strategy, cfg=self.cfg)

    def test_strategy_name_reported(self) -> None:
        for name in ("donchian_breakout", "ema_trend"):
            with self.subTest(strategy=name):
                report = self._run(name)
                self.assertEqual(report.strategy_name, name)
                self.assertEqual(report.to_dict()["strategy"], name)
                self.assertIn(name, report.summary())

    def test_parameter_scenarios_follow_strategy_specs(self) -> None:
        report = self._run("donchian_breakout")
        param_names = [
            s.name for s in report.scenarios if s.category == "parameter"
        ]
        self.assertTrue(param_names, "harus ada skenario parameter untuk donchian")
        # Hanya parameter milik strategi ini; tidak ada ema_fast (milik trend_breakout).
        for name in param_names:
            self.assertTrue(
                name.startswith("donchian_window") or name.startswith("atr_window"),
                f"parameter tak terduga: {name}",
            )

    def test_buy_hold_has_no_parameter_scenarios(self) -> None:
        report = self._run("buy_hold")
        categories = {s.category for s in report.scenarios}
        self.assertNotIn("parameter", categories)
        self.assertTrue(categories.issubset({"fee", "slippage"}))


if __name__ == "__main__":
    unittest.main()
