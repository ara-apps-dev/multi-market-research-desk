"""Fitur regime pasar kausal (RESEARCH ONLY — NOT VALIDATED FOR LIVE TRADING).

Semua fitur dihitung dari window historis yang berakhir di bar saat ini dan
tidak pernah memakai data masa depan. Bar pada warm-up dibiarkan ``NaN`` dan
ditandai valid=False oleh :mod:`research.market_regime`; tidak ada interpolasi
diam-diam terhadap gap data.

Fitur yang disediakan:
- ``adx``, ``di_plus``, ``di_minus``: kekuatan & arah pergerakan.
- ``ema_slope_pct``, ``ema_separation_pct``: kemiringan dan jarak EMA.
- ``trend_persistence``: fraksi bar dalam window yang konsisten di satu sisi EMA.
- ``bb_width_pct`` / ``bb_width_percentile``: pelebaran Bollinger Band.
- ``atr_pct``: volatilitas ATR relatif harga.
- ``realized_vol_pct`` / ``return_std_pct``: volatilitas realized (annualized
  dan per-bar).
- ``vol_percentile``: peringkat persentil volatilitas secara rolling (kausal).
- ``ma_deviation_pct``: deviasi harga dari EMA lambat.
- ``range_efficiency``: efisiensi pergerakan (net move / total path).
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd
from ta.trend import ADXIndicator

from core.config import StrategyConfig
from core.timeframes import bars_per_year
from strategies.indicators import add_indicators, warmup_bars

FEATURE_COLUMNS = (
    "adx",
    "di_plus",
    "di_minus",
    "ema_slope_pct",
    "ema_separation_pct",
    "trend_persistence",
    "bb_width_pct",
    "bb_width_percentile",
    "atr_pct",
    "realized_vol_pct",
    "return_std_pct",
    "vol_percentile",
    "ma_deviation_pct",
    "range_efficiency",
)


@dataclass(frozen=True)
class FeatureConfig:
    """Window fitur regime. Semua window bersifat historis (rolling backward)."""

    slope_window: int = 10
    persistence_window: int = 20
    bb_window: int = 20
    vol_window: int = 20
    vol_lookback: int = 168
    efficiency_window: int = 20

    def __post_init__(self) -> None:
        for name in (
            "slope_window",
            "persistence_window",
            "bb_window",
            "vol_window",
            "vol_lookback",
            "efficiency_window",
        ):
            if getattr(self, name) < 2:
                raise ValueError(f"{name} harus >= 2, dapat {getattr(self, name)!r}")


def feature_warmup_bars(cfg: StrategyConfig, features: FeatureConfig | None = None) -> int:
    """Jumlah bar awal yang tidak boleh dipakai (semua fitur masih NaN).

    Catatan: ``vol_percentile`` dan ``bb_width_percentile`` meranking nilai
    yang sendirinya sudah merupakan rolling window, sehingga bar valid pertama
    berada di ``vol_window + vol_lookback - 1`` (bukan ``vol_lookback`` saja).
    """
    f = features or FeatureConfig()
    return max(
        warmup_bars(cfg),
        f.slope_window + 1,
        f.persistence_window,
        f.bb_window,
        f.bb_window + f.vol_lookback - 1,
        f.vol_window + 1,
        f.vol_lookback,
        f.vol_window + f.vol_lookback - 1,
        f.efficiency_window + 1,
    )


def compute_regime_features(
    df: pd.DataFrame,
    cfg: StrategyConfig,
    timeframe: str = "1h",
    features: FeatureConfig | None = None,
) -> pd.DataFrame:
    """Tambahkan kolom fitur regime kausal ke salinan ``df``.

    Bar warm-up tetap ada dengan nilai ``NaN`` agar alignment timestamp tidak
    bergeser; pemanggil harus memakai :func:`drop_feature_warmup` atau memfilter
    kolom ``regime_valid`` sebelum menghitung statistik.
    """
    f = features or FeatureConfig()
    out = add_indicators(df, cfg).copy()
    close = out["close"].astype("float64")

    adx_obj = ADXIndicator(
        out["high"], out["low"], close, window=cfg.adx_window, fillna=False
    )
    out["adx"] = adx_obj.adx()
    out["di_plus"] = adx_obj.adx_pos()
    out["di_minus"] = adx_obj.adx_neg()

    out["ema_slope_pct"] = out["ema_slow"].pct_change(f.slope_window) * 100.0
    out["ema_separation_pct"] = (
        (out["ema_fast"] - out["ema_slow"]).abs() / close * 100.0
    )

    above = (close > out["ema_slow"]).astype("float64")
    p_up = above.rolling(f.persistence_window, min_periods=f.persistence_window).mean()
    out["trend_persistence"] = pd.concat([p_up, 1.0 - p_up], axis=1).max(axis=1)

    bb_mid = close.rolling(f.bb_window, min_periods=f.bb_window).mean()
    bb_std = close.rolling(f.bb_window, min_periods=f.bb_window).std(ddof=0)
    out["bb_width_pct"] = (4.0 * bb_std / bb_mid) * 100.0
    out["bb_width_percentile"] = (
        out["bb_width_pct"]
        .rolling(f.vol_lookback, min_periods=f.vol_lookback)
        .rank(pct=True)
        * 100.0
    )

    out["atr_pct"] = out["atr"] / close * 100.0

    log_ret = np.log(close.where(close > 0)).diff()
    per_bar_std = log_ret.rolling(f.vol_window, min_periods=f.vol_window).std(ddof=0)
    out["return_std_pct"] = per_bar_std * 100.0
    out["realized_vol_pct"] = per_bar_std * np.sqrt(bars_per_year(timeframe)) * 100.0
    out["vol_percentile"] = (
        out["realized_vol_pct"]
        .rolling(f.vol_lookback, min_periods=f.vol_lookback)
        .rank(pct=True)
        * 100.0
    )

    out["ma_deviation_pct"] = (close - out["ema_slow"]) / out["ema_slow"] * 100.0

    net_move = close.diff(f.efficiency_window).abs()
    path = close.diff().abs().rolling(
        f.efficiency_window, min_periods=f.efficiency_window
    ).sum()
    out["range_efficiency"] = (net_move / path).where(path > 0)

    return out


def feature_valid_mask(df: pd.DataFrame) -> pd.Series:
    """True hanya bila seluruh kolom fitur regime finite (bukan NaN/inf)."""
    missing = [c for c in FEATURE_COLUMNS if c not in df.columns]
    if missing:
        raise KeyError(f"kolom fitur regime tidak lengkap: {missing}")
    mask = pd.Series(True, index=df.index, dtype="bool")
    for col in FEATURE_COLUMNS:
        values = df[col].to_numpy(dtype="float64")
        mask &= np.isfinite(values)
    return mask


def drop_feature_warmup(df: pd.DataFrame) -> pd.DataFrame:
    """Buang bar yang fitur regimenya belum valid (warm-up / data kurang)."""
    return df.loc[feature_valid_mask(df)].copy()
