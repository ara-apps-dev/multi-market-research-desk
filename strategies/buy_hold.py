"""Buy-and-hold sebagai benchmark (bukan strategi edge).

Membeli sekali setelah warmup indikator lalu memegang posisi sampai akhir
data. Engine akan menutup paksa posisi di bar terakhir (``end_of_data``),
sehingga fee & slippage entry/exit tetap dihitung. Ini memberi pembanding
apple-to-apple terhadap strategi aktif pada periode yang sama.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from core.config import StrategyConfig
from strategies.base import BaseStrategy
from strategies.indicators import add_indicators, warmup_bars


class BuyHoldStrategy(BaseStrategy):
    name = "buy_hold"

    def __init__(self, config: StrategyConfig) -> None:
        self.config = config

    def generate_signals(self, df: pd.DataFrame) -> pd.DataFrame:
        cfg = self.config
        out = add_indicators(df, cfg)

        n = len(out)
        warmup = warmup_bars(cfg)
        entry = pd.Series(False, index=out.index)
        if n > warmup + 1:
            # Entry pada close bar warmup -> eksekusi open bar berikutnya.
            entry.iloc[warmup] = True

        out["entry_signal"] = entry.astype(bool)
        out["exit_signal"] = pd.Series(False, index=out.index).astype(bool)

        valid = out["atr"].notna() & (pd.Series(np.arange(n), index=out.index) >= warmup)
        out["diag_valid"] = valid.astype(bool)
        out["diag_breakout"] = valid
        out["diag_entry"] = out["entry_signal"]
        return out
