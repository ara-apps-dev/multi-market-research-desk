"""Registry strategi baseline untuk riset independen.

Setiap strategi dijalankan terpisah (tanpa ensemble). Registry hanya
memetakan nama -> factory + spesifikasi parameter untuk uji sensitivitas,
sehingga modul validasi tidak perlu hardcode satu strategi tertentu.
"""

from __future__ import annotations

from collections.abc import Callable

from core.config import StrategyConfig
from strategies.base import BaseStrategy
from strategies.buy_hold import BuyHoldStrategy
from strategies.donchian_breakout import DonchianBreakoutStrategy
from strategies.ema_trend import EmaTrendStrategy
from strategies.mean_reversion import MeanReversionStrategy
from strategies.momentum import MomentumStrategy
from strategies.trend_breakout import TrendBreakoutStrategy

# (nama, tipe, nilai minimum, nilai maksimum) — hanya parameter window/ambang.
ParamSpec = tuple[str, str, float, float]

_FACTORIES: dict[str, Callable[[StrategyConfig], BaseStrategy]] = {
    "trend_breakout": TrendBreakoutStrategy,
    "ema_trend": EmaTrendStrategy,
    "donchian_breakout": DonchianBreakoutStrategy,
    "momentum": MomentumStrategy,
    "mean_reversion": MeanReversionStrategy,
    "buy_hold": BuyHoldStrategy,
}

_PARAM_SPECS: dict[str, tuple[ParamSpec, ...]] = {
    "trend_breakout": (
        ("ema_fast", "int", 2, 500),
        ("ema_slow", "int", 3, 500),
        ("donchian_window", "int", 2, 500),
        ("atr_window", "int", 2, 500),
        ("adx_min", "float", 0.0, 100.0),
        ("rsi_max", "float", 1.0, 100.0),
        ("volume_mult", "float", 0.0, 100.0),
    ),
    "ema_trend": (
        ("ema_fast", "int", 2, 500),
        ("ema_slow", "int", 3, 500),
        ("atr_window", "int", 2, 500),
    ),
    "donchian_breakout": (
        ("donchian_window", "int", 2, 500),
        ("atr_window", "int", 2, 500),
    ),
    "momentum": (
        ("rsi_window", "int", 2, 200),
        ("rsi_max", "float", 1.0, 100.0),
        ("atr_window", "int", 2, 500),
    ),
    "mean_reversion": (
        ("donchian_window", "int", 2, 500),
        ("atr_window", "int", 2, 500),
    ),
    "buy_hold": (),
}


def available_strategies() -> tuple[str, ...]:
    return tuple(_FACTORIES)


def make_strategy(name: str, config: StrategyConfig | None = None) -> BaseStrategy:
    """Bangun instance strategi berdasarkan nama registry."""
    try:
        factory = _FACTORIES[name]
    except KeyError as exc:
        raise ValueError(
            f"Strategi tidak dikenal: {name!r}. Pilihan: {sorted(_FACTORIES)}"
        ) from exc
    return factory(config or StrategyConfig())


def param_specs(name: str) -> tuple[ParamSpec, ...]:
    """Spesifikasi parameter yang diuji sensitivitasnya (kosong bila none)."""
    return _PARAM_SPECS.get(name, ())
