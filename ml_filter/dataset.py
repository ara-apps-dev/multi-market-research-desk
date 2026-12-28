"""Pembentukan dataset ML dari indikator (label ke depan, fitur causal)."""

from __future__ import annotations

import logging

import numpy as np
import pandas as pd

from core.config import MLConfig, StrategyConfig
from strategies.indicators import add_indicators

logger = logging.getLogger(__name__)

FEATURE_COLUMNS = [
    "ema_spread",
    "adx",
    "atr_pct",
    "rsi",
    "vol_ratio",
    "breakout_dist",
    "donchian_width",
    "ret_1",
    "ret_3",
    "ret_6",
    "ret_12",
]


def build_features(df: pd.DataFrame, strategy_cfg: StrategyConfig) -> pd.DataFrame:
    """Fitur pada bar t hanya memakai data <= t."""
    ind = add_indicators(df, strategy_cfg)
    close = ind["close"].astype("float64")

    features = pd.DataFrame(index=ind.index)
    features["ema_spread"] = ind["ema_fast"] / ind["ema_slow"] - 1.0
    features["adx"] = ind["adx"]
    features["atr_pct"] = ind["atr_pct"]
    features["rsi"] = ind["rsi"]
    features["vol_ratio"] = ind["volume"] / ind["vol_sma"].replace(0, np.nan)
    features["breakout_dist"] = close / ind["donchian_high"] - 1.0
    features["donchian_width"] = (ind["donchian_high"] - ind["donchian_low"]) / close
    features["ret_1"] = close.pct_change(1)
    features["ret_3"] = close.pct_change(3)
    features["ret_6"] = close.pct_change(6)
    features["ret_12"] = close.pct_change(12)
    return features


def build_dataset(
    df: pd.DataFrame,
    strategy_cfg: StrategyConfig,
    ml_cfg: MLConfig,
) -> tuple[pd.DataFrame, pd.Series, pd.DataFrame]:
    """Kembalikan (X, y, meta) yang sudah dibersihkan dari NaN.

    `y = 1` bila return ke depan melebihi `min_label_return` (setelah biaya).
    Baris terakhir sebanyak horizon dibuang karena label belum diketahui.
    """
    features = build_features(df, strategy_cfg)
    future_return = df["close"].astype("float64").shift(-ml_cfg.label_horizon) / df["close"].astype("float64") - 1.0
    label = (future_return > ml_cfg.min_label_return).astype("float64")
    label[future_return.isna()] = np.nan

    combined = features.copy()
    combined["label"] = label
    combined["forward_return"] = future_return
    combined = combined.dropna(subset=[*FEATURE_COLUMNS, "label", "forward_return"])

    X = combined[FEATURE_COLUMNS].astype("float64")
    y = combined["label"].astype(int)
    meta = pd.DataFrame(
        {
            "timestamp": df.loc[combined.index, "timestamp"].astype("int64").to_numpy(),
            "close": df.loc[combined.index, "close"].astype("float64").to_numpy(),
            "forward_return": combined["forward_return"].to_numpy(),
        },
        index=combined.index,
    )
    logger.info(
        "Dataset ML: %d baris, base rate %.2f%%",
        len(X),
        float(y.mean() * 100.0) if len(y) else 0.0,
    )
    return X, y, meta
