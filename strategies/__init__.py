"""Strategi trading (sinyal) untuk BTC Spot."""

from strategies.base import BaseStrategy
from strategies.buy_hold import BuyHoldStrategy
from strategies.donchian_breakout import DonchianBreakoutStrategy
from strategies.ema_trend import EmaTrendStrategy
from strategies.mean_reversion import MeanReversionStrategy
from strategies.momentum import MomentumStrategy
from strategies.registry import available_strategies, make_strategy
from strategies.trend_breakout import TrendBreakoutStrategy

__all__ = [
    "BaseStrategy",
    "BuyHoldStrategy",
    "DonchianBreakoutStrategy",
    "EmaTrendStrategy",
    "MeanReversionStrategy",
    "MomentumStrategy",
    "TrendBreakoutStrategy",
    "available_strategies",
    "make_strategy",
]
