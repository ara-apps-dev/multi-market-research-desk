"""Strategi breakout murni berbasis Donchian Channel.

Aturan baseline:
- Entry : close bar t menembus level tertinggi ``donchian_window`` bar
  sebelumnya (level di-shift 1 agar bar berjalan tidak dipakai).
- Exit  : close menembus level terendah ``donchian_window`` bar sebelumnya.

Tidak memakai filter tren/volume/RSI; ini pembanding terisolasi untuk
mengukur apakah filter tambahan pada strategi lama benar-benar berguna.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from core.config import StrategyConfig
from strategies.base import BaseStrategy
from strategies.indicators import add_indicators, warmup_bars


class DonchianBreakoutStrategy(BaseStrategy):
    name = "donchian_breakout"

    def __init__(self, config: StrategyConfig) -> None:
        self.config = config

    def generate_signals(self, df: pd.DataFrame) -> pd.DataFrame:
        cfg = self.config
        out = add_indicators(df, cfg)

        warm = pd.Series(np.arange(len(out)) >= warmup_bars(cfg), index=out.index)
        valid = (
            out[["donchian_high", "donchian_low", "atr"]].notna().all(axis=1) & warm
        )

        breakout_up = (out["close"] > out["donchian_high"]).fillna(False).astype(bool)
        breakdown = (out["close"] < out["donchian_low"]).fillna(False).astype(bool)

        out["entry_signal"] = (breakout_up & valid).astype(bool)
        out["exit_signal"] = (breakdown & valid).astype(bool)

        out["diag_valid"] = valid.astype(bool)
        out["diag_breakout"] = breakout_up & warm
        out["diag_entry"] = out["entry_signal"]
        return out
