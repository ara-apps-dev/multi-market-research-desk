"""Strategi trend following murni berbasis EMA.

Aturan baseline (sederhana, terdokumentasi):
- Entry : EMA fast > EMA slow (tren naik) pada close bar t.
- Exit  : EMA fast < EMA slow (tren patah).
- Stop loss / take profit : dari ``BacktestConfig`` (ATR-based) di engine.
- Eksekusi : sinyal close bar t, order di open bar t+1 (aturan engine).

Tidak ada filter tambahan dan tidak ada optimasi parameter di sini.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from core.config import StrategyConfig
from strategies.base import BaseStrategy
from strategies.indicators import add_indicators, warmup_bars


class EmaTrendStrategy(BaseStrategy):
    name = "ema_trend"

    def __init__(self, config: StrategyConfig) -> None:
        self.config = config

    def generate_signals(self, df: pd.DataFrame) -> pd.DataFrame:
        cfg = self.config
        out = add_indicators(df, cfg)

        warm = pd.Series(np.arange(len(out)) >= warmup_bars(cfg), index=out.index)
        valid = out[["ema_fast", "ema_slow", "atr"]].notna().all(axis=1) & warm

        trend_up = (out["ema_fast"] > out["ema_slow"]).fillna(False).astype(bool)
        trend_down = (out["ema_fast"] < out["ema_slow"]).fillna(False).astype(bool)

        out["entry_signal"] = (trend_up & valid).astype(bool)
        out["exit_signal"] = (trend_down & valid).astype(bool)

        out["diag_valid"] = valid.astype(bool)
        out["diag_breakout"] = trend_up & warm
        out["diag_entry"] = out["entry_signal"]
        return out
