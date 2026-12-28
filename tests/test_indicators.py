"""Test indikator: nilai causal dan tanpa lookahead."""

from __future__ import annotations

import unittest

from core.config import StrategyConfig
from strategies.indicators import add_indicators, warmup_bars
from tests.helpers import make_ohlcv


class TestIndicators(unittest.TestCase):
    def test_columns_present(self) -> None:
        df = make_ohlcv(200)
        out = add_indicators(df, StrategyConfig())
        for col in ("ema_fast", "ema_slow", "adx", "atr", "rsi", "vol_sma", "donchian_high", "donchian_low"):
            self.assertIn(col, out.columns)

    def test_values_are_causal(self) -> None:
        """Memotong data masa depan tidak boleh mengubah nilai sebelumnya."""
        cfg = StrategyConfig()
        df = make_ohlcv(200)
        full = add_indicators(df, cfg)
        prefix = add_indicators(df.iloc[:150], cfg)
        for col in ("ema_fast", "ema_slow", "adx", "atr", "rsi", "donchian_high", "donchian_low"):
            self.assertAlmostEqual(
                float(full[col].iloc[149]), float(prefix[col].iloc[149]), places=10, msg=col
            )

    def test_donchian_excludes_current_bar(self) -> None:
        cfg = StrategyConfig(donchian_window=5)
        df = make_ohlcv(30)
        out = add_indicators(df, cfg)
        idx = 20
        expected_high = df["high"].iloc[idx - 5 : idx].max()
        expected_low = df["low"].iloc[idx - 5 : idx].min()
        self.assertAlmostEqual(float(out["donchian_high"].iloc[idx]), float(expected_high))
        self.assertAlmostEqual(float(out["donchian_low"].iloc[idx]), float(expected_low))

    def test_warmup_bars_positive(self) -> None:
        self.assertGreater(warmup_bars(StrategyConfig()), 0)


if __name__ == "__main__":
    unittest.main()
