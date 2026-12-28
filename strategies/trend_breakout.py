"""Strategi baseline BTC Spot: trend following + breakout Donchian.

Long-only (spot, tanpa leverage). Entry membutuhkan konfirmasi tren
(EMA fast > EMA slow dan ADX >= ambang) sekaligus breakout harga tertinggi
N bar dengan volume di atas rata-rata. Exit saat harga menembus batas bawah
Donchian atau EMA fast memotong EMA slow di bawah.
"""

from __future__ import annotations

import logging

import pandas as pd

from core.config import StrategyConfig
from strategies.base import BaseStrategy
from strategies.indicators import add_indicators

logger = logging.getLogger(__name__)


class TrendBreakoutStrategy(BaseStrategy):
    name = "trend_breakout"

    def __init__(self, config: StrategyConfig) -> None:
        self.config = config

    def generate_signals(self, df: pd.DataFrame) -> pd.DataFrame:
        cfg = self.config
        out = add_indicators(df, cfg)

        ema_ok = out["ema_fast"] > out["ema_slow"]
        adx_ok = out["adx"] >= cfg.adx_min
        trend_up = ema_ok & adx_ok
        breakout_up = out["close"] > out["donchian_high"]
        volume_ok = out["volume"] >= out["vol_sma"] * cfg.volume_mult
        not_overbought = out["rsi"] <= cfg.rsi_max

        entry = trend_up & breakout_up & volume_ok & not_overbought

        exit_breakdown = out["close"] < out["donchian_low"]
        exit_trend = out["ema_fast"] < out["ema_slow"] if cfg.exit_on_ema_cross else False

        # Bar warmup: indikator belum valid -> tidak boleh ada sinyal.
        valid = out[["ema_fast", "ema_slow", "adx", "atr", "donchian_high", "donchian_low", "vol_sma"]].notna().all(axis=1)
        out["entry_signal"] = (entry & valid).fillna(False).astype(bool)
        out["exit_signal"] = ((exit_breakdown | exit_trend) & valid).fillna(False).astype(bool)

        # Kolom diagnostik (funnel filter) untuk audit walk-forward. Tidak
        # memengaruhi sinyal entry/exit; hanya untuk menghitung di mana sinyal
        # gugur di tiap tahap filter.
        base = breakout_up & valid
        out["diag_valid"] = valid.fillna(False).astype(bool)
        out["diag_breakout"] = base.fillna(False).astype(bool)
        out["diag_ema"] = (base & ema_ok).fillna(False).astype(bool)
        out["diag_adx"] = (base & ema_ok & adx_ok).fillna(False).astype(bool)
        out["diag_volume"] = (base & ema_ok & adx_ok & volume_ok).fillna(False).astype(bool)
        out["diag_entry"] = out["entry_signal"]
        return out
