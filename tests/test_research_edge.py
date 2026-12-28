"""Test Tahap 5: research-only mode, edge isolation, resampling, walk-forward.

Seluruh test memakai data sintetis (tanpa network). Fokus pada jaminan
keamanan dan kebenaran perhitungan, bukan pada klaim profitabilitas.
"""

from __future__ import annotations

import dataclasses
import json
import tempfile
import unittest
from pathlib import Path

import numpy as np
import pandas as pd

from backtest.engine import BacktestEngine
from core.config import ResearchConfig, RuntimeConfig
from core.timeframes import timeframe_ms
from market_data.resample import resample_ohlcv
from market_data.storage import dataset_hash
from research.research_backtest import (
    RESEARCH_LABEL,
    ResearchBacktestEngine,
    ResearchModeViolation,
    benchmark_buy_and_hold,
    benchmark_cash,
    benchmark_matched_exposure,
    research_notional,
    research_sizing_label,
)
from research.research_walk_forward import (
    SIX_MONTHS_MS,
    ensure_not_holdout,
    make_research_folds,
    run_research_walk_forward,
)
from research.stage5 import run_stage5
from research.strategy_research import record_holdout_evaluation
from strategies.registry import make_strategy
from tests.helpers import (
    HOUR_MS,
    START_MS,
    FixedSignalStrategy,
    flat_ohlcv,
    make_ohlcv,
    make_settings,
)


def _uptrend_ohlcv(n: int = 60, start: float = 100.0, rate: float = 0.002) -> pd.DataFrame:
    close = start * np.exp(rate * np.arange(n, dtype="float64"))
    open_ = np.concatenate([[start], close[:-1]])
    high = np.maximum(open_, close) * 1.001
    low = np.minimum(open_, close) * 0.999
    return pd.DataFrame(
        {
            "timestamp": START_MS + np.arange(n, dtype="int64") * HOUR_MS,
            "open": open_,
            "high": high,
            "low": low,
            "close": close,
            "volume": np.full(n, 10.0),
        }
    )


def _known_ohlcv(n: int = 8) -> pd.DataFrame:
    idx = np.arange(n, dtype="float64")
    open_ = 100.0 + idx
    close = open_ + 0.5
    return pd.DataFrame(
        {
            "timestamp": START_MS + np.arange(n, dtype="int64") * HOUR_MS,
            "open": open_,
            "high": close + 1.0,
            "low": open_ - 1.0,
            "close": close,
            "volume": idx + 1.0,
        }
    )


def _research_settings(tmp: Path, **overrides):
    return make_settings(tmp, **overrides)


class TestResearchModeGuards(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.settings = _research_settings(self.tmp)
        self.df = flat_ohlcv(30)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_rejects_live_enabled_settings(self) -> None:
        live = dataclasses.replace(
            self.settings, runtime=RuntimeConfig(live_trading_enabled=True)
        )
        with self.assertRaises(ResearchModeViolation):
            ResearchBacktestEngine(live)

    def test_run_live_and_run_paper_raise(self) -> None:
        engine = ResearchBacktestEngine(
            self.settings, strategy=FixedSignalStrategy(5, 12)
        )
        with self.assertRaises(ResearchModeViolation):
            engine.run_live()
        with self.assertRaises(ResearchModeViolation):
            engine.run_paper()

    def test_research_ignores_production_circuit_breaker(self) -> None:
        halted_settings = _research_settings(
            self.tmp, risk=dataclasses.replace(
                self.settings.risk, max_drawdown_pct=0.0001
            )
        )
        result = ResearchBacktestEngine(
            halted_settings, strategy=FixedSignalStrategy(5, 12)
        ).run(self.df)
        self.assertFalse(bool(result.metrics.get("risk_halted", False)))
        self.assertTrue(result.metadata["circuit_breaker"].startswith("disabled"))
        self.assertEqual(result.metadata["min_notional"], "bypassed (research only)")
        self.assertEqual(result.metrics["num_trades"], 1)

    def test_does_not_mutate_production_config(self) -> None:
        before = dataclasses.asdict(self.settings)
        ResearchBacktestEngine(
            self.settings, strategy=FixedSignalStrategy(5, 12)
        ).run(self.df)
        after = dataclasses.asdict(self.settings)
        self.assertEqual(before, after)
        self.assertEqual(before["risk"], after["risk"])

    def test_production_backtest_unchanged_after_research(self) -> None:
        df = make_ohlcv(400, drift=0.0002)
        strategy_name = "trend_breakout"

        def run_prod() -> dict:
            return BacktestEngine(
                self.settings, strategy=make_strategy(strategy_name, self.settings.strategy)
            ).run(df).metrics

        first = run_prod()
        ResearchBacktestEngine(
            self.settings, strategy=make_strategy(strategy_name, self.settings.strategy)
        ).run(df)
        second = run_prod()
        self.assertEqual(first, second)


class TestResearchSizing(unittest.TestCase):
    def test_fixed_notional_deterministic(self) -> None:
        cfg = ResearchConfig(sizing_mode="fixed_notional", fixed_notional_usdt=3.0)
        values = [research_notional(cfg, 10.0, 10.0, 0.001) for _ in range(3)]
        self.assertEqual(values, [3.0, 3.0, 3.0])

    def test_fixed_fractional_deterministic(self) -> None:
        cfg = ResearchConfig(sizing_mode="fixed_fractional", fixed_fraction_pct=0.5)
        self.assertAlmostEqual(research_notional(cfg, 10.0, 10.0, 0.0), 5.0)
        self.assertAlmostEqual(research_notional(cfg, 10.0, 10.0, 0.0), 5.0)

    def test_capped_by_cash_and_equity(self) -> None:
        cfg = ResearchConfig(sizing_mode="fixed_notional", fixed_notional_usdt=100.0)
        # Kas terbatas: notional + fee tidak boleh melebihi kas.
        self.assertAlmostEqual(research_notional(cfg, 10.0, 2.0, 0.001), 2.0 / 1.001)
        # Tidak ada leverage: dibatasi equity.
        self.assertAlmostEqual(research_notional(cfg, 4.0, 10.0, 0.0), 4.0)
        self.assertEqual(research_notional(cfg, 0.0, 10.0, 0.0), 0.0)

    def test_sizing_labels(self) -> None:
        self.assertIn(
            "fixed_notional",
            research_sizing_label(ResearchConfig(sizing_mode="fixed_notional")),
        )
        self.assertIn(
            "fixed_fractional",
            research_sizing_label(ResearchConfig(sizing_mode="fixed_fractional")),
        )
        with self.assertRaises(ValueError):
            research_sizing_label(ResearchConfig(sizing_mode="unknown"))


class TestBenchmarks(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.settings = _research_settings(self.tmp)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_cash_benchmark_is_flat(self) -> None:
        df = _uptrend_ohlcv(40)
        result = benchmark_cash(df, self.settings)
        self.assertEqual(result.metrics["num_trades"], 0)
        self.assertAlmostEqual(result.metrics["net_return_pct"], 0.0)
        self.assertAlmostEqual(result.metrics["exposure_pct"], 0.0)

    def test_buy_and_hold_matches_price_move_after_costs(self) -> None:
        df = _uptrend_ohlcv(60)
        price_return = (float(df["close"].iloc[-1]) / float(df["open"].iloc[0]) - 1.0) * 100.0
        result = benchmark_buy_and_hold(df, self.settings)
        net = float(result.metrics["net_return_pct"])
        self.assertGreater(net, 0.0)
        self.assertLess(net, price_return)
        self.assertAlmostEqual(result.metrics["exposure_pct"], 100.0, places=6)

    def test_matched_exposure_reports_fraction(self) -> None:
        df = _uptrend_ohlcv(40)
        result = benchmark_matched_exposure(df, self.settings, 0.3)
        self.assertAlmostEqual(result.metrics["exposure_pct"], 30.0, places=6)
        self.assertAlmostEqual(result.metadata["target_exposure_pct"], 30.0)

    def test_benchmarks_are_deterministic(self) -> None:
        df = _uptrend_ohlcv(40)
        first = benchmark_buy_and_hold(df, self.settings).metrics
        second = benchmark_buy_and_hold(df, self.settings).metrics
        self.assertEqual(first, second)


class TestResampling(unittest.TestCase):
    def test_ohlcv_aggregation_correct(self) -> None:
        df = _known_ohlcv(8)
        out = resample_ohlcv(df, "4h", "1h")
        self.assertEqual(len(out), 2)
        first = out.iloc[0]
        self.assertEqual(int(first["timestamp"]), START_MS)
        self.assertAlmostEqual(first["open"], 100.0)  # open pertama
        self.assertAlmostEqual(first["high"], float(df["high"].iloc[0:4].max()))
        self.assertAlmostEqual(first["low"], float(df["low"].iloc[0:4].min()))
        self.assertAlmostEqual(first["close"], float(df["close"].iloc[3]))  # close terakhir
        self.assertAlmostEqual(first["volume"], float(df["volume"].iloc[0:4].sum()))
        second = out.iloc[1]
        self.assertEqual(int(second["timestamp"]), START_MS + 4 * HOUR_MS)
        self.assertAlmostEqual(second["open"], float(df["open"].iloc[4]))

    def test_partial_bucket_dropped_no_in_progress_candle(self) -> None:
        df = _known_ohlcv(10)  # bucket ketiga hanya berisi 2 dari 4 bar
        out = resample_ohlcv(df, "4h", "1h")
        self.assertEqual(len(out), 2)
        self.assertEqual(out.attrs["dropped_partial_buckets"], 1)
        self.assertEqual(out.attrs["resampled_bars"], 2)

    def test_no_lookahead_across_timeframe(self) -> None:
        df = _known_ohlcv(11)
        # Bucket yang sudah selesai identik antara data 8 bar dan 11 bar.
        short = resample_ohlcv(df.iloc[:8].reset_index(drop=True), "4h", "1h")
        long = resample_ohlcv(df, "4h", "1h")
        pd.testing.assert_frame_equal(
            short.reset_index(drop=True), long.iloc[:2].reset_index(drop=True)
        )
        # Close 4h = close 1h terakhir dalam bucket, bukan bar setelahnya.
        self.assertAlmostEqual(long.iloc[1]["close"], float(df["close"].iloc[7]))

    def test_invalid_target_rejected(self) -> None:
        df = _known_ohlcv(8)
        with self.assertRaises(ValueError):
            resample_ohlcv(df, "1h", "4h")  # target lebih kecil dari source


class TestExposureAndCosts(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.settings = _research_settings(self.tmp)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_exposure_matches_in_position_mean(self) -> None:
        df = flat_ohlcv(20)
        result = ResearchBacktestEngine(
            self.settings, strategy=FixedSignalStrategy(5, 12)
        ).run(df)
        expected = float(result.equity_curve["in_position"].mean()) * 100.0
        self.assertAlmostEqual(result.metrics["exposure_pct"], expected, places=6)
        self.assertGreater(result.metrics["exposure_pct"], 0.0)
        self.assertLessEqual(result.metrics["exposure_pct"], 100.0)

    def test_costs_accounted(self) -> None:
        df = flat_ohlcv(30)
        result = ResearchBacktestEngine(
            self.settings, strategy=FixedSignalStrategy(5, 12)
        ).run(df)
        metrics = result.metrics
        trades = result.trades
        self.assertEqual(len(trades), 1)
        self.assertGreater(metrics["fees_paid_usdt"], 0.0)
        self.assertAlmostEqual(
            metrics["fees_paid_usdt"], float(trades["fees_total"].sum()), places=9
        )
        # Slippage masuk = beli di atas referensi, keluar di bawah referensi.
        self.assertGreater(metrics["slippage_cost_usdt"], 0.0)
        self.assertLess(metrics["gross_return_pct"], 0.0)
        self.assertLess(metrics["net_return_pct"], metrics["gross_return_pct"])


class TestResearchWalkForward(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.settings = _research_settings(self.tmp)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_folds_sequential_and_at_least_six_months(self) -> None:
        folds = make_research_folds(20_000, "1h", n_folds=5)
        self.assertGreaterEqual(len(folds), 2)
        min_test_bars = int(np.ceil(SIX_MONTHS_MS / timeframe_ms("1h")))
        for fold in folds:
            self.assertGreaterEqual(fold.test_bars, min_test_bars)
            self.assertEqual(fold.train_start, 0)
            self.assertEqual(fold.train_end, fold.test_start)
        for prev, nxt in zip(folds, folds[1:]):
            self.assertEqual(prev.test_end, nxt.test_start)

    def test_folds_reject_insufficient_data(self) -> None:
        with self.assertRaises(ValueError):
            make_research_folds(500, "1h", n_folds=5)

    def test_walk_forward_deterministic(self) -> None:
        df = make_ohlcv(10_000, drift=0.00002, vol=0.005)
        first = run_research_walk_forward(
            self.settings, df, strategy_names=["trend_breakout"], n_folds=2
        )
        second = run_research_walk_forward(
            self.settings, df, strategy_names=["trend_breakout"], n_folds=2
        )
        self.assertEqual(
            json.dumps(first.to_dict(), sort_keys=True, default=str),
            json.dumps(second.to_dict(), sort_keys=True, default=str),
        )

    def test_holdout_hash_rejected(self) -> None:
        df = make_ohlcv(300)
        ledger = self.tmp / "ledger.json"
        record_holdout_evaluation(ledger, {"sha256": dataset_hash(df), "label": "holdout"})
        with self.assertRaises(ValueError):
            ensure_not_holdout(df, ledger)
        with self.assertRaises(ValueError):
            run_research_walk_forward(
                self.settings, df, strategy_names=["trend_breakout"], ledger_path=ledger
            )


class TestStage5Report(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.settings = _research_settings(self.tmp)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_report_label_and_findings(self) -> None:
        df = make_ohlcv(1_000, drift=0.0001, vol=0.005)
        report = run_stage5(
            self.settings,
            df,
            strategy_names=["trend_breakout", "mean_reversion"],
            include_timeframes=False,
            include_walk_forward=False,
        )
        payload = report.to_dict()
        self.assertEqual(payload["label"], RESEARCH_LABEL)
        self.assertIn("edge_isolation", payload)
        categories = {f["category"] for f in payload["findings"]}
        for required in (
            "signal_quality",
            "execution_model",
            "risk_manager",
            "min_notional",
            "exposure",
            "costs",
            "benchmark",
        ):
            if required == "execution_model":
                continue  # hanya muncul bila multi-timeframe dijalankan
            self.assertIn(required, categories)
        self.assertTrue(payload["recommendation"])
        self.assertTrue(any("RESEARCH ONLY" in w for w in payload["warnings"]))
        json.dumps(payload, default=str)  # serializable

    def test_stage5_rejects_holdout(self) -> None:
        df = make_ohlcv(300)
        ledger = self.tmp / "ledger.json"
        record_holdout_evaluation(ledger, {"sha256": dataset_hash(df)})
        with self.assertRaises(ValueError):
            run_stage5(
                self.settings,
                df,
                strategy_names=["trend_breakout"],
                include_timeframes=False,
                include_walk_forward=False,
                ledger_path=ledger,
            )


if __name__ == "__main__":
    unittest.main()
