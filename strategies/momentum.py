"""Strategi momentum berbasis RSI + Rate of Change (ROC).

Aturan baseline:
- Entry : RSI > 50, ROC(``rsi_window``) > 0, dan RSI <= ``rsi_max``
  (menghindari masuk saat sudah overbought ekstrem).
- Exit  : RSI < 50 atau ROC < 0.

ROC memakai periode ``rsi_window`` agar tidak menambah parameter baru.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from core.config import StrategyConfig
from strategies.base import BaseStrategy
from strategies.indicators import add_indicators, warmup_bars


class MomentumStrategy(BaseStrategy):
    name = "momentum"

    def __init__(self, config: StrategyConfig) -> None:
        self.config = config

    def generate_signals(self, df: pd.DataFrame) -> pd.DataFrame:
        cfg = self.config
        out = add_indicators(df, cfg)

        close = out["close"].astype("float64")
        out["roc"] = (close / close.shift(cfg.rsi_window) - 1.0).replace(
            [np.inf, -np.inf], np.nan
        )

        warm = pd.Series(np.arange(len(out)) >= warmup_bars(cfg), index=out.index)
        valid = out[["rsi", "roc", "atr"]].notna().all(axis=1) & warm

        momentum_up = (
            (out["rsi"] > 50.0)
            & (out["roc"] > 0.0)
            & (out["rsi"] <= cfg.rsi_max)
        ).fillna(False).astype(bool)
        momentum_down = ((out["rsi"] < 50.0) | (out["roc"] < 0.0)).fillna(False).astype(bool)

        out["entry_signal"] = (momentum_up & valid).astype(bool)
        out["exit_signal"] = (momentum_down & valid).astype(bool)

        out["diag_valid"] = valid.astype(bool)
        out["diag_breakout"] = momentum_up & warm
        out["diag_entry"] = out["entry_signal"]
        return out
