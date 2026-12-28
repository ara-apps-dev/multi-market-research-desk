"""Helper data sintetis untuk unit test (tanpa network)."""

from __future__ import annotations

import dataclasses
from pathlib import Path

import numpy as np
import pandas as pd

from core.config import BacktestConfig, RiskConfig, Settings
from strategies.base import BaseStrategy

START_MS = 1_704_067_200_000  # 2024-01-01 00:00:00 UTC
HOUR_MS = 3_600_000


def make_ohlcv(
    n: int = 300,
    start_price: float = 30_000.0,
    drift: float = 0.0,
    vol: float = 0.004,
    seed: int = 7,
) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    log_returns = rng.normal(drift, vol, n)
    close = start_price * np.exp(np.cumsum(log_returns))
    open_ = np.concatenate([[start_price], close[:-1]])
    spread = np.maximum(np.abs(close - open_), close * 0.0008)
    high = np.maximum(open_, close) + spread * rng.uniform(0.2, 1.0, n)
    low = np.minimum(open_, close) - spread * rng.uniform(0.2, 1.0, n)
    volume = rng.uniform(50.0, 150.0, n)
    return pd.DataFrame(
        {
            "timestamp": START_MS + np.arange(n, dtype="int64") * HOUR_MS,
            "open": open_,
            "high": high,
            "low": low,
            "close": close,
            "volume": volume,
        }
    )


def make_breakout_ohlcv(n: int = 200) -> pd.DataFrame:
    """Harga flat lalu rally kuat (breakout) lalu crash (exit)."""
    close = np.full(n, 100.0)
    open_ = np.full(n, 100.0)
    high = np.full(n, 101.0)
    low = np.full(n, 99.0)
    volume = np.full(n, 10.0)

    rally_start, rally_end = 110, 140
    increments = (2.0, 1.0, -1.5)
    price = 100.0
    for offset, i in enumerate(range(rally_start, rally_end)):
        price += increments[offset % len(increments)]
        close[i] = price
        open_[i] = price - 0.5
        high[i] = price + 0.8
        low[i] = price - 1.0
        volume[i] = 60.0

    for i in range(rally_end, n):
        # Crash tajam, tetapi tidak boleh menghasilkan harga non-positif
        # (data OHLCV tidak valid bila <= 0).
        crash_close = close[rally_end - 1] - (i - rally_end + 1) * 3.0
        close[i] = max(crash_close, 1.0)
        open_[i] = close[i] + 2.0
        high[i] = open_[i] + 0.5
        low[i] = max(close[i] - 0.5, 0.01)
        volume[i] = 80.0

    return pd.DataFrame(
        {
            "timestamp": START_MS + np.arange(n, dtype="int64") * HOUR_MS,
            "open": open_,
            "high": high,
            "low": low,
            "close": close,
            "volume": volume,
        }
    )


def make_settings(tmp_path: Path, **overrides) -> Settings:
    """Settings dengan batas minimum kecil agar mudah diuji."""
    base = Settings(
        backtest=BacktestConfig(
            initial_cash=10.0,
            fee_pct=0.001,
            slippage_pct=0.0005,
            stop_loss_atr=2.0,
            take_profit_atr=4.0,
            max_holding_bars=240,
        ),
        risk=RiskConfig(
            max_risk_per_trade_pct=0.01,
            max_position_pct=0.95,
            daily_loss_limit_pct=0.03,
            max_drawdown_pct=0.10,
            max_consecutive_losses=4,
            min_equity_usdt=5.0,
            min_notional_usdt=1.0,
        ),
    )
    return dataclasses.replace(base, **overrides)


class FixedSignalStrategy(BaseStrategy):
    """Strategi dummy: entry/exit pada index tertentu dengan ATR konstan."""

    name = "fixed_signal"

    def __init__(self, entry_index: int, exit_index: int | None = None, atr: float = 1.0) -> None:
        self.entry_index = entry_index
        self.exit_index = exit_index
        self.atr = atr

    def generate_signals(self, df: pd.DataFrame) -> pd.DataFrame:
        out = df.copy()
        out["atr"] = self.atr
        out["entry_signal"] = False
        out["exit_signal"] = False
        out.loc[self.entry_index, "entry_signal"] = True
        if self.exit_index is not None:
            out.loc[self.exit_index, "exit_signal"] = True
        return out


def flat_ohlcv(n: int = 30, price: float = 100.0) -> pd.DataFrame:
    return pd.DataFrame(
        {
            "timestamp": START_MS + np.arange(n, dtype="int64") * HOUR_MS,
            "open": np.full(n, price),
            "high": np.full(n, price * 1.001),
            "low": np.full(n, price * 0.999),
            "close": np.full(n, price),
            "volume": np.full(n, 1.0),
        }
    )


def cycle_ohlcv(
    n_cycles: int = 16,
    up: int = 40,
    down: int = 25,
    flat: int = 15,
    pattern: tuple[float, ...] = (0.018, 0.008, -0.01),
    down_rate: float = 0.004,
    start: float = 100.0,
) -> pd.DataFrame:
    """Data sintetis berulang: rally (breakout), penurunan landai, lalu flat.

    Dirancang agar strategi breakout menghasilkan banyak trade (baik menang
    maupun kalah) sehingga cocok untuk menguji walk-forward & robustness.
    Ini HANYA data sintetis untuk test; tidak dipakai untuk memilih parameter.
    """
    closes: list[float] = []
    price = float(start)
    for _ in range(n_cycles):
        for i in range(up):
            price *= 1.0 + pattern[i % len(pattern)]
            closes.append(price)
        for _ in range(down):
            price *= 1.0 - down_rate
            closes.append(price)
        for _ in range(flat):
            closes.append(price)

    close = np.asarray(closes, dtype="float64")
    n = len(close)
    open_ = np.concatenate([[start], close[:-1]])
    high = np.maximum(open_, close) * 1.002
    low = np.minimum(open_, close) * 0.998
    cycle_len = up + down + flat
    pos = np.arange(n) % cycle_len
    volume = np.where(pos < up, 150.0, 50.0)
    return pd.DataFrame(
        {
            "timestamp": START_MS + np.arange(n, dtype="int64") * HOUR_MS,
            "open": open_,
            "high": high,
            "low": low,
            "close": close,
            "volume": volume,
        }
    )


def regime_ohlcv(segment_bars: int = 120) -> pd.DataFrame:
    """Empat segmen regime berurutan: bullish, bearish, sideways low-vol,
    sideways high-vol. Cocok untuk menguji klasifikasi regime.

    Segmen dibangun dengan log-return tetap sehingga tren dan volatilitasnya
    jelas berbeda; data TIDAK diacak.
    """
    steps: list[float] = []
    for _ in range(segment_bars):
        steps.append(0.005)  # bullish
    for _ in range(segment_bars):
        steps.append(-0.005)  # bearish
    for i in range(segment_bars):
        steps.append(0.002 if i % 2 == 0 else -0.002)  # sideways, low vol
    for i in range(segment_bars):
        steps.append(0.03 if i % 2 == 0 else -0.03)  # sideways, high vol

    steps_arr = np.asarray(steps, dtype="float64")
    close = 100.0 * np.exp(np.cumsum(steps_arr))
    open_ = np.concatenate([[100.0], close[:-1]])
    spread = np.maximum(np.abs(close - open_), close * 0.0005)
    high = np.maximum(open_, close) + spread * 0.5
    low = np.minimum(open_, close) - spread * 0.5
    n = len(close)
    volume = np.full(n, 100.0)
    volume[len(close) - segment_bars :] = 200.0  # segmen volatil lebih ramai
    return pd.DataFrame(
        {
            "timestamp": START_MS + np.arange(n, dtype="int64") * HOUR_MS,
            "open": open_,
            "high": high,
            "low": low,
            "close": close,
            "volume": volume,
        }
    )
