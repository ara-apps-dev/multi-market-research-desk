"""Test backtester: fee, slippage, stop loss, dan anti-lookahead."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from backtest.engine import BacktestEngine
from core.config import StrategyConfig
from strategies.trend_breakout import TrendBreakoutStrategy
from tests.helpers import (
    FixedSignalStrategy,
    flat_ohlcv,
    make_breakout_ohlcv,
    make_settings,
)


class TestBacktestEngine(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.settings = make_settings(Path(self.tmp.name))

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_fee_and_slippage_accounting(self) -> None:
        df = flat_ohlcv(30)
        strategy = FixedSignalStrategy(entry_index=2, exit_index=6)
        result = BacktestEngine(self.settings, strategy=strategy).run(df)

        self.assertEqual(len(result.trades), 1)
        trade = result.trades.iloc[0]
        cfg = self.settings.backtest

        expected_entry = 100.0 * (1 + cfg.slippage_pct)
        expected_exit = 100.0 * (1 - cfg.slippage_pct)
        self.assertAlmostEqual(trade["entry_price"], expected_entry, places=8)
        self.assertAlmostEqual(trade["exit_price"], expected_exit, places=8)

        expected_fee_entry = trade["notional"] * cfg.fee_pct
        expected_fee_exit = trade["qty"] * expected_exit * cfg.fee_pct
        self.assertAlmostEqual(trade["entry_fee"], expected_fee_entry, places=10)
        self.assertAlmostEqual(trade["exit_fee"], expected_fee_exit, places=10)
        expected_net = (
            trade["qty"] * expected_exit
            - expected_fee_exit
            - trade["notional"]
            - expected_fee_entry
        )
        self.assertAlmostEqual(trade["net_pnl"], expected_net, places=8)
        self.assertLess(trade["net_pnl"], 0, "Fee + slippage harus membuat trade rugi kecil")

    def test_entry_uses_next_bar_open(self) -> None:
        df = flat_ohlcv(20)
        df.loc[5, "open"] = 120.0  # bar setelah sinyal di index 4
        strategy = FixedSignalStrategy(entry_index=4, exit_index=10)
        result = BacktestEngine(self.settings, strategy=strategy).run(df)
        cfg = self.settings.backtest
        self.assertAlmostEqual(
            result.trades.iloc[0]["entry_price"], 120.0 * (1 + cfg.slippage_pct), places=8
        )

    def test_stop_loss_is_triggered(self) -> None:
        df = flat_ohlcv(20)
        # Bar 4 crash menembus stop (entry ~100, stop = entry - 2*ATR = ~98).
        df.loc[4, ["open", "high", "low", "close"]] = [100.0, 101.0, 90.0, 91.0]
        strategy = FixedSignalStrategy(entry_index=2, exit_index=None, atr=1.0)
        result = BacktestEngine(self.settings, strategy=strategy).run(df)
        trade = result.trades.iloc[0]
        self.assertEqual(trade["exit_reason"], "stop_loss")
        self.assertLessEqual(trade["exit_price"], 98.06)

    def test_no_trade_on_flat_market_with_real_strategy(self) -> None:
        df = flat_ohlcv(300)
        df["volume"] = 10.0
        result = BacktestEngine(
            self.settings, strategy=TrendBreakoutStrategy(StrategyConfig())
        ).run(df)
        self.assertEqual(len(result.trades), 0)
        self.assertAlmostEqual(result.metrics["final_equity"], 10.0, places=6)

    def test_metrics_consistent(self) -> None:
        df = flat_ohlcv(30)
        strategy = FixedSignalStrategy(entry_index=2, exit_index=6)
        result = BacktestEngine(self.settings, strategy=strategy).run(df)
        metrics = result.metrics
        self.assertEqual(metrics["num_trades"], 1)
        self.assertLessEqual(metrics["max_drawdown_pct"], 0.0)
        self.assertAlmostEqual(
            metrics["final_equity"], float(result.equity_curve["equity"].iloc[-1]), places=8
        )

    def test_metrics_annualization_and_turnover(self) -> None:
        """CAGR/Sortino/turnover tersedia dan konsisten untuk timeframe 1h."""
        df = flat_ohlcv(30)
        strategy = FixedSignalStrategy(entry_index=2, exit_index=6)
        result = BacktestEngine(self.settings, strategy=strategy).run(df)
        metrics = result.metrics
        for key in ("cagr_pct", "sortino", "turnover"):
            self.assertIn(key, metrics)
        self.assertGreater(metrics["turnover"], 0.0)
        # Turnover = total notional / rata-rata equity.
        expected = float(result.trades["notional"].sum()) / float(
            result.equity_curve["equity"].mean()
        )
        self.assertAlmostEqual(metrics["turnover"], expected, places=8)

    def test_signal_diagnostics_reported(self) -> None:
        """Funnel sinyal dilaporkan dan konsisten dengan jumlah trade."""
        df = flat_ohlcv(30)
        strategy = FixedSignalStrategy(entry_index=2, exit_index=6)
        result = BacktestEngine(self.settings, strategy=strategy).run(df)
        diag = result.metrics["signal_diagnostics"]
        for key in (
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
        ):
            self.assertIn(key, diag)
        self.assertEqual(diag["positions_opened"], result.metrics["num_trades"])
        self.assertEqual(diag["entry_after_filter"], 1)

    def test_real_strategy_produces_trades_on_valid_synthetic_data(self) -> None:
        """Dataset sintetis yang dirancang breakout harus menghasilkan trade.

        Test ini memastikan pipeline (indikator → filter → risk sizing →
        eksekusi) bisa membuka posisi; bukan mengklaim profitable.
        """
        df = make_breakout_ohlcv(200)
        result = BacktestEngine(
            self.settings, strategy=TrendBreakoutStrategy(StrategyConfig())
        ).run(df)
        self.assertGreaterEqual(result.metrics["num_trades"], 1)
        diag = result.metrics["signal_diagnostics"]
        self.assertGreaterEqual(diag["entry_before_filter"], 1)
        self.assertEqual(diag["positions_opened"], result.metrics["num_trades"])


if __name__ == "__main__":
    unittest.main()
