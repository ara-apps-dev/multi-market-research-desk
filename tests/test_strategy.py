"""Test sinyal strategi trend following + breakout."""

from __future__ import annotations

import unittest

import pandas as pd

from core.config import StrategyConfig
from strategies.indicators import warmup_bars
from strategies.trend_breakout import TrendBreakoutStrategy
from tests.helpers import make_breakout_ohlcv, make_ohlcv


class TestTrendBreakoutStrategy(unittest.TestCase):
    def setUp(self) -> None:
        self.strategy = TrendBreakoutStrategy(StrategyConfig())

    def test_signal_dtypes_and_no_warmup_entries(self) -> None:
        df = make_breakout_ohlcv()
        out = self.strategy.generate_signals(df)
        self.assertEqual(out["entry_signal"].dtype, bool)
        self.assertEqual(out["exit_signal"].dtype, bool)
        warmup = warmup_bars(StrategyConfig())
        self.assertFalse(out["entry_signal"].iloc[:warmup].any())

    def test_breakout_creates_entry(self) -> None:
        df = make_breakout_ohlcv()
        out = self.strategy.generate_signals(df)
        self.assertTrue(out["entry_signal"].any(), "Rally breakout seharusnya menghasilkan entry")
        entry_idx = out.index[out["entry_signal"]][0]
        # Entry hanya terjadi setelah rally dimulai.
        self.assertGreaterEqual(entry_idx, 110)

    def test_crash_creates_exit(self) -> None:
        df = make_breakout_ohlcv()
        out = self.strategy.generate_signals(df)
        self.assertTrue(out["exit_signal"].any(), "Crash seharusnya menghasilkan exit")

    def test_flat_market_no_entry(self) -> None:
        df = make_ohlcv(300, drift=0.0, vol=0.0)
        df["volume"] = 10.0
        out = self.strategy.generate_signals(df)
        self.assertFalse(out["entry_signal"].any())

    def test_signals_are_boolean_without_nan(self) -> None:
        out = self.strategy.generate_signals(make_ohlcv(150))
        self.assertFalse(pd.isna(out["entry_signal"]).any())
        self.assertFalse(pd.isna(out["exit_signal"]).any())


if __name__ == "__main__":
    unittest.main()
