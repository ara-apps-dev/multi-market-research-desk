"""Strategi mean reversion sederhana dengan filter regime.

Aturan baseline:
- Band : SMA(``donchian_window``) +/- 2 * stdev(``donchian_window``).
- Filter regime : EMA slow harus naik dibanding ``donchian_window`` bar lalu
  (hanya membeli penurunan di dalam tren naik, bukan saat downtrend).
- Entry : close < lower band dan regime naik.
- Exit  : close kembali ke atas middle band (SMA).

Arah long-only (spot). Tidak ada short.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from core.config import StrategyConfig
from strategies.base import BaseStrategy
from strategies.indicators import add_indicators, warmup_bars


class MeanReversionStrategy(BaseStrategy):
    name = "mean_reversion"

    # Lebar band tetap 2 standar deviasi (baseline, bukan hasil optimasi).
    band_k: float = 2.0

    def __init__(self, config: StrategyConfig) -> None:
        self.config = config

    def generate_signals(self, df: pd.DataFrame) -> pd.DataFrame:
        cfg = self.config
        out = add_indicators(df, cfg)

        window = cfg.donchian_window
        close = out["close"].astype("float64")
        mid = close.rolling(window, min_periods=window).mean()
        std = close.rolling(window, min_periods=window).std(ddof=0)
        out["band_mid"] = mid
        out["band_lower"] = mid - self.band_k * std

        regime_up = (out["ema_slow"] > out["ema_slow"].shift(window)).fillna(False).astype(bool)
        warm = pd.Series(np.arange(len(out)) >= warmup_bars(cfg), index=out.index)
        valid = out[["band_mid", "band_lower", "ema_slow", "atr"]].notna().all(axis=1) & warm

        dip = (out["close"] < out["band_lower"]).fillna(False).astype(bool)
        revert = (out["close"] > out["band_mid"]).fillna(False).astype(bool)

        out["entry_signal"] = (dip & regime_up & valid).astype(bool)
        out["exit_signal"] = (revert & valid).astype(bool)

        out["diag_valid"] = valid.astype(bool)
        out["diag_breakout"] = dip & warm
        out["diag_entry"] = out["entry_signal"]
        return out
