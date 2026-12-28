"""Test audit tahap 2: lookahead, exit timing, gap, determinisme, validasi data,
paper restart, dan potensi leakage ML.

Semua test memakai data sintetis; tidak ada network.
"""

from __future__ import annotations

import dataclasses
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import ccxt
import numpy as np
import pandas as pd

from backtest.engine import BacktestEngine
from core.config import MarketConfig, RiskConfig, StrategyConfig
from market_data.collector import MarketDataCollector, MarketDataError
from market_data.storage import save_ohlcv
from ml_filter.dataset import FEATURE_COLUMNS, build_dataset, build_features
from paper.runner import PaperTrader, risk_state_path_for
from risk.manager import RiskManager
from strategies.trend_breakout import TrendBreakoutStrategy
from tests.helpers import FixedSignalStrategy, flat_ohlcv, make_breakout_ohlcv, make_ohlcv, make_settings


class TestAntiLookahead(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.settings = make_settings(Path(self.tmp.name))

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_signal_bar_close_executes_on_next_open(self) -> None:
        df = flat_ohlcv(20)
        df.loc[5, "open"] = 123.0
        result = BacktestEngine(
            self.settings, strategy=FixedSignalStrategy(entry_index=4, exit_index=9)
        ).run(df)
        cfg = self.settings.backtest
        self.assertAlmostEqual(
            result.trades.iloc[0]["entry_price"], 123.0 * (1 + cfg.slippage_pct), places=8
        )

    def test_future_bars_do_not_change_past_signals(self) -> None:
        df = make_ohlcv(300, drift=0.0003, seed=5)
        before = TrendBreakoutStrategy(StrategyConfig()).generate_signals(df)

        mutated = df.copy()
        last = len(mutated) - 1
        mutated.loc[last, ["open", "high", "low", "close"]] = [1.0, 2.0, 0.5, 1.5]
        after = TrendBreakoutStrategy(StrategyConfig()).generate_signals(mutated)

        # Sinyal sampai bar sebelum bar yang diubah harus identik.
        cutoff = last - 1
        self.assertTrue(
            (before.loc[:cutoff, "entry_signal"] == after.loc[:cutoff, "entry_signal"]).all()
        )
        self.assertTrue(
            (before.loc[:cutoff, "exit_signal"] == after.loc[:cutoff, "exit_signal"]).all()
        )


class TestExitRulesAndGap(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.settings = make_settings(Path(self.tmp.name))
        self.cfg = self.settings.backtest

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _run(self, df: pd.DataFrame):
        strategy = FixedSignalStrategy(entry_index=2, exit_index=None, atr=1.0)
        return BacktestEngine(self.settings, strategy=strategy).run(df)

    def test_stop_loss_wins_when_stop_and_tp_touched_same_candle(self) -> None:
        df = flat_ohlcv(20)
        # Stop ~98.05 dan TP ~104.05 sama-sama tersentuh pada bar 4.
        df.loc[4, ["open", "high", "low", "close"]] = [100.0, 110.0, 90.0, 100.0]
        trade = self._run(df).trades.iloc[0]
        self.assertEqual(trade["exit_reason"], "stop_loss")
        self.assertLess(trade["exit_price"], 100.0)

    def test_gap_through_stop_fills_at_gap_open(self) -> None:
        df = flat_ohlcv(20)
        df.loc[4, ["open", "high", "low", "close"]] = [90.0, 92.0, 80.0, 85.0]
        trade = self._run(df).trades.iloc[0]
        self.assertEqual(trade["exit_reason"], "stop_loss")
        expected = 90.0 * (1 - self.cfg.slippage_pct)
        self.assertAlmostEqual(trade["exit_price"], expected, places=8)

    def test_gap_through_take_profit_fills_at_gap_open(self) -> None:
        df = flat_ohlcv(20)
        df.loc[4, ["open", "high", "low", "close"]] = [110.0, 112.0, 108.0, 111.0]
        trade = self._run(df).trades.iloc[0]
        self.assertEqual(trade["exit_reason"], "take_profit")
        expected = 110.0 * (1 - self.cfg.slippage_pct)
        self.assertAlmostEqual(trade["exit_price"], expected, places=8)

    def test_open_position_forced_close_at_end_of_data(self) -> None:
        df = flat_ohlcv(20)
        result = self._run(df)
        self.assertEqual(len(result.trades), 1)
        trade = result.trades.iloc[0]
        self.assertEqual(trade["exit_reason"], "end_of_data")
        self.assertAlmostEqual(
            result.metrics["final_equity"],
            float(result.equity_curve["equity"].iloc[-1]),
            places=8,
        )
        self.assertAlmostEqual(trade["exit_price"], 100.0 * (1 - self.cfg.slippage_pct), places=8)


class TestBacktestDeterminism(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.settings = make_settings(self.root)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_same_data_same_result(self) -> None:
        df = make_breakout_ohlcv()
        first = BacktestEngine(self.settings).run(df)
        second = BacktestEngine(self.settings).run(df)
        self.assertEqual(len(first.trades), len(second.trades))
        pd.testing.assert_frame_equal(first.trades, second.trades)
        pd.testing.assert_frame_equal(first.equity_curve, second.equity_curve)

    def test_emergency_file_does_not_affect_backtest(self) -> None:
        emergency = self.root / "EMERGENCY_STOP"
        emergency.write_text("{}", encoding="utf-8")
        risk = RiskManager(
            self.settings.risk,
            emergency_file=emergency,
            persist=False,
            check_emergency=False,
        )
        df = make_breakout_ohlcv()
        result = BacktestEngine(self.settings, risk_manager=risk).run(df)
        self.assertFalse(result.metrics["risk_halted"])
        self.assertGreater(len(result.trades), 0)

    def test_emergency_file_blocks_when_enabled(self) -> None:
        emergency = self.root / "EMERGENCY_STOP"
        emergency.write_text("{}", encoding="utf-8")
        risk = RiskManager(
            self.settings.risk,
            emergency_file=emergency,
            persist=False,
            check_emergency=True,
        )
        result = BacktestEngine(self.settings, risk_manager=risk).run(make_breakout_ohlcv())
        self.assertEqual(len(result.trades), 0)
        self.assertGreater(result.metrics["blocked_entries"], 0)


class TestDataValidation(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.settings = make_settings(self.root)
        self.df = make_breakout_ohlcv()
        self.data_path = self.root / "ohlcv_BTCUSDT_1h.csv"
        save_ohlcv(self.df, self.data_path)
        self.state_path = self.root / "paper_state.json"

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_backtest_rejects_nan(self) -> None:
        bad = self.df.copy()
        bad.loc[50, "close"] = np.nan
        with self.assertRaises(ValueError):
            BacktestEngine(self.settings).run(bad)

    def test_paper_rejects_nan_without_trading(self) -> None:
        bad = self.df.copy()
        bad.loc[50, "high"] = np.inf
        trader = PaperTrader(self.settings, state_path=self.state_path, data_path=self.data_path)
        with self.assertRaises(ValueError):
            trader.run_once(df=bad)
        self.assertFalse(self.state_path.exists())
        self.assertEqual(trader.trade_log, [])

    def test_invalid_data_does_not_advance_state(self) -> None:
        trader = PaperTrader(self.settings, state_path=self.state_path, data_path=self.data_path)
        first = trader.run_once(replay_bars=150)
        last_ts = first["last_processed_ts"]

        bad = self.df.copy()
        bad.loc[10, "low"] = np.nan
        with self.assertRaises(ValueError):
            trader.run_once(df=bad)

        raw = json.loads(self.state_path.read_text(encoding="utf-8"))
        self.assertEqual(raw["last_processed_ts"], last_ts)
        self.assertEqual(len(raw["trades"]), first["total_trades"])


class TestPaperRestartSafety(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.settings = make_settings(self.root)
        self.df = make_breakout_ohlcv()
        self.data_path = self.root / "ohlcv_BTCUSDT_1h.csv"
        save_ohlcv(self.df, self.data_path)
        self.state_path = self.root / "paper_state.json"

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_duplicate_candle_not_processed_twice(self) -> None:
        trader = PaperTrader(self.settings, state_path=self.state_path, data_path=self.data_path)
        first = trader.run_once(replay_bars=150)
        second = trader.run_once()
        self.assertEqual(second["processed_bars"], 0)
        self.assertEqual(second["total_trades"], first["total_trades"])
        self.assertEqual(second["last_processed_ts"], first["last_processed_ts"])

    def test_risk_state_file_wins_over_stale_snapshot(self) -> None:
        trader = PaperTrader(self.settings, state_path=self.state_path, data_path=self.data_path)
        trader.run_once(replay_bars=150)

        risk_path = risk_state_path_for(self.state_path)
        risk_raw = json.loads(risk_path.read_text(encoding="utf-8"))
        risk_raw["halted"] = True
        risk_raw["halt_reason"] = "max_drawdown"
        risk_path.write_text(json.dumps(risk_raw), encoding="utf-8")

        paper_raw = json.loads(self.state_path.read_text(encoding="utf-8"))
        paper_raw["risk"]["halted"] = False
        paper_raw["risk"]["halt_reason"] = None
        self.state_path.write_text(json.dumps(paper_raw), encoding="utf-8")

        reloaded = PaperTrader(self.settings, state_path=self.state_path, data_path=self.data_path)
        self.assertTrue(reloaded.risk.state.halted)
        self.assertEqual(reloaded.risk.state.halt_reason, "max_drawdown")
        reloaded.run_once()
        self.assertTrue(reloaded.risk.state.halted)

    def test_emergency_stop_blocks_paper_entries(self) -> None:
        trader = PaperTrader(self.settings, state_path=self.state_path, data_path=self.data_path)
        emergency = self.root / "EMERGENCY_STOP"
        emergency.write_text("{}", encoding="utf-8")
        trader.risk.emergency_file = emergency
        summary = trader.run_once(replay_bars=150)
        self.assertEqual(summary["num_new_trades"], 0)
        self.assertTrue(summary["risk"]["emergency_active"])

    def test_risk_not_written_per_bar(self) -> None:
        """Risk state hanya ditulis bersamaan dengan snapshot paper.

        Jika ditulis per-bar, crash di tengah loop membuat risk state
        mendahului posisi/TS paper -> trade yang sama dapat terhitung dua
        kali saat restart.
        """
        trader = PaperTrader(self.settings, state_path=self.state_path, data_path=self.data_path)
        risk_path = risk_state_path_for(self.state_path)
        ts = int(self.df["timestamp"].iloc[0])
        self.assertFalse(risk_path.exists())
        trader.risk.update_equity(9.0, ts)
        trader.risk.on_trade_closed(-1.0, 9.0, ts)
        self.assertFalse(risk_path.exists(), "risk tidak boleh ditulis per-bar")
        trader._save_state()
        self.assertTrue(risk_path.exists())

    def test_risk_snapshot_matches_paper_after_run(self) -> None:
        trader = PaperTrader(self.settings, state_path=self.state_path, data_path=self.data_path)
        trader.run_once(replay_bars=150)
        risk_file = json.loads(risk_state_path_for(self.state_path).read_text(encoding="utf-8"))
        paper = json.loads(self.state_path.read_text(encoding="utf-8"))
        for key in ("realized_pnl_today", "consecutive_losses", "halted", "peak_equity"):
            self.assertEqual(risk_file[key], paper["risk"][key])


class TestMLLeakage(unittest.TestCase):
    def test_label_not_in_features(self) -> None:
        self.assertNotIn("label", FEATURE_COLUMNS)
        self.assertNotIn("forward_return", FEATURE_COLUMNS)

    def test_features_ignore_future_bars(self) -> None:
        settings = make_settings(Path(tempfile.mkdtemp()))
        df = make_ohlcv(300, drift=0.0003, seed=3)
        before = build_features(df, settings.strategy)

        mutated = df.copy()
        mutated.loc[len(mutated) - 1, "close"] *= 3.0
        after = build_features(mutated, settings.strategy)

        cutoff = len(df) - 2
        pd.testing.assert_frame_equal(before.loc[:cutoff], after.loc[:cutoff])

    def test_label_uses_future_return(self) -> None:
        settings = make_settings(Path(tempfile.mkdtemp()))
        df = make_ohlcv(300, drift=0.0003, seed=9)
        _, _, meta_a = build_dataset(df, settings.strategy, settings.ml)

        mutated = df.copy()
        mutated.loc[len(mutated) - 1, "close"] *= 2.0
        _, _, meta_b = build_dataset(mutated, settings.strategy, settings.ml)

        # forward_return di bar (end - horizon) bergantung pada close masa depan.
        idx = len(df) - 1 - settings.ml.label_horizon
        self.assertIn(idx, meta_a.index)
        self.assertNotAlmostEqual(
            float(meta_a.loc[idx, "forward_return"]),
            float(meta_b.loc[idx, "forward_return"]),
            places=6,
        )


class TestExchangeErrors(unittest.TestCase):
    def test_network_error_raises_market_data_error(self) -> None:
        class FailingExchange:
            has = {"fetchOHLCV": True}

            def __init__(self, *args, **kwargs) -> None:
                pass

            def load_markets(self) -> None:
                return None

            def fetch_ohlcv(self, *args, **kwargs):
                raise ccxt.NetworkError("simulasi gangguan jaringan")

        config = MarketConfig(
            exchange_id="binance",
            fallback_exchange_ids=(),
            max_retries=1,
        )
        collector = MarketDataCollector(config)
        with mock.patch.object(ccxt, "binance", FailingExchange), mock.patch(
            "market_data.collector.time.sleep"
        ):
            with self.assertRaises(MarketDataError):
                collector.fetch_ohlcv(since_ms=0, limit=10)

    def test_all_exchanges_fail_raises(self) -> None:
        class BrokenExchange:
            has = {"fetchOHLCV": True}

            def __init__(self, *args, **kwargs) -> None:
                pass

            def load_markets(self) -> None:
                raise ccxt.ExchangeNotAvailable("down")

        config = MarketConfig(exchange_id="binance", fallback_exchange_ids=("kraken",))
        collector = MarketDataCollector(config)
        with mock.patch.object(ccxt, "binance", BrokenExchange), mock.patch.object(
            ccxt, "kraken", BrokenExchange
        ):
            with self.assertRaises(MarketDataError):
                collector.connect()


class TestLiveTradingGuard(unittest.TestCase):
    def test_live_disabled_by_default(self) -> None:
        from live.guard import LiveTradingDisabled, run_live

        settings = make_settings(Path(tempfile.mkdtemp()))
        with self.assertRaises(LiveTradingDisabled):
            run_live(settings)


if __name__ == "__main__":
    unittest.main()
