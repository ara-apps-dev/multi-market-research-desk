"""Indikator teknikal berbasis Pandas + library `ta`.

Semua indikator bersifat causal (hanya memakai data saat ini dan sebelumnya).
Level Donchian untuk breakout di-`shift(1)` agar bar berjalan tidak dipakai
sebagai acuan breakout (mencegah lookahead).
"""

from __future__ import annotations

import numpy as np
import pandas as pd
from ta.momentum import RSIIndicator
from ta.trend import ADXIndicator, EMAIndicator
from ta.volatility import AverageTrueRange

from core.config import StrategyConfig


def add_indicators(df: pd.DataFrame, cfg: StrategyConfig) -> pd.DataFrame:
    """Tambahkan kolom indikator ke DataFrame OHLCV."""
    required = {"high", "low", "close", "volume"}
    missing = required - set(df.columns)
    if missing:
        raise ValueError(f"Kolom OHLCV tidak lengkap: {sorted(missing)}")

    out = df.copy()
    close = out["close"].astype("float64")

    out["ema_fast"] = EMAIndicator(close, window=cfg.ema_fast).ema_indicator()
    out["ema_slow"] = EMAIndicator(close, window=cfg.ema_slow).ema_indicator()
    out["adx"] = ADXIndicator(
        out["high"], out["low"], close, window=cfg.adx_window
    ).adx()
    out["atr"] = AverageTrueRange(
        out["high"], out["low"], close, window=cfg.atr_window
    ).average_true_range()
    out["rsi"] = RSIIndicator(close, window=cfg.rsi_window).rsi()
    out["vol_sma"] = out["volume"].rolling(cfg.volume_window, min_periods=cfg.volume_window).mean()

    # Level breakout memakai bar-bar sebelumnya saja (shift 1).
    out["donchian_high"] = (
        out["high"].rolling(cfg.donchian_window, min_periods=cfg.donchian_window).max().shift(1)
    )
    out["donchian_low"] = (
        out["low"].rolling(cfg.donchian_window, min_periods=cfg.donchian_window).min().shift(1)
    )
    out["atr_pct"] = out["atr"] / close
    out["ret_1"] = close.pct_change()
    return out


def warmup_bars(cfg: StrategyConfig) -> int:
    """Jumlah bar minimum agar semua indikator valid."""
    return max(
        cfg.ema_slow,
        cfg.adx_window * 2,
        cfg.donchian_window + 1,
        cfg.volume_window,
        cfg.atr_window,
    ) + 5


def finite(value: float) -> bool:
    return value is not None and bool(np.isfinite(value))


OHLC_COLUMNS = ("open", "high", "low", "close")


def validate_ohlcv(df: pd.DataFrame) -> None:
    """Tolak data OHLCV yang tidak lengkap atau tidak valid.

    Data NaN/inf/non-positif tidak boleh menghasilkan order. Backtest
    melempar error; paper trading menangani error ini tanpa membuka posisi.
    """
    missing = [c for c in ("timestamp", *OHLC_COLUMNS) if c not in df.columns]
    if missing:
        raise ValueError(f"Kolom OHLCV tidak lengkap: {missing}")
    if len(df) == 0:
        raise ValueError("Data OHLCV kosong")
    for col in OHLC_COLUMNS:
        values = df[col].to_numpy(dtype="float64")
        if not np.isfinite(values).all():
            raise ValueError(f"Kolom {col} mengandung NaN/inf")
        if (values <= 0).any():
            raise ValueError(f"Kolom {col} mengandung harga non-positif")
    if (df["high"].to_numpy(dtype="float64") < df["low"].to_numpy(dtype="float64")).any():
        raise ValueError("Ditemukan bar dengan high < low")

