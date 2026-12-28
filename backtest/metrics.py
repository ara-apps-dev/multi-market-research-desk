"""Perhitungan metrik performa dari equity curve dan daftar trade."""

from __future__ import annotations

import math
from typing import Any

import numpy as np
import pandas as pd


def compute_metrics(
    equity: pd.Series,
    trades: pd.DataFrame,
    initial_cash: float,
    bars_per_year: float,
    in_position: pd.Series | None = None,
    slippage_pct: float = 0.0,
) -> dict[str, Any]:
    equity = equity.astype("float64")
    final_equity = float(equity.iloc[-1]) if len(equity) else float(initial_cash)
    total_return = final_equity / initial_cash - 1.0 if initial_cash > 0 else 0.0

    # Annualization memakai jumlah bar aktual pada seri equity. Untuk data 1h,
    # bars_per_year = 365*24 = 8760. Bila bars_per_year=0 (periode dilewati),
    # Sharpe/CAGR tidak bermakna -> 0.
    n_periods = int(len(equity))
    years = n_periods / bars_per_year if bars_per_year and bars_per_year > 0 else 0.0
    if years > 0 and final_equity > 0 and initial_cash > 0:
        cagr = float((final_equity / initial_cash) ** (1.0 / years) - 1.0)
    else:
        cagr = 0.0

    returns = equity.pct_change().replace([np.inf, -np.inf], np.nan).dropna()
    if len(returns) > 1 and returns.std(ddof=0) > 0:
        sharpe = float(returns.mean() / returns.std(ddof=0) * math.sqrt(bars_per_year))
    else:
        sharpe = 0.0

    # Sortino: stdev hanya dari bar ber-return negatif (downside deviation).
    negative = returns[returns < 0]
    downside_dev = float(np.sqrt(np.mean(np.square(negative)))) if len(negative) else 0.0
    if len(returns) > 1 and downside_dev > 0 and bars_per_year > 0:
        sortino = float(returns.mean() / downside_dev * math.sqrt(bars_per_year))
    else:
        sortino = 0.0

    running_max = equity.cummax()
    drawdown = equity / running_max - 1.0
    max_drawdown = float(drawdown.min()) if len(drawdown) else 0.0

    n_trades = int(len(trades))
    gross_pnl_total = 0.0
    avg_holding_bars = 0.0
    slippage_cost = 0.0
    if n_trades:
        wins = trades[trades["net_pnl"] > 0]
        losses = trades[trades["net_pnl"] <= 0]
        gross_profit = float(wins["net_pnl"].sum())
        gross_loss = float(losses["net_pnl"].sum())
        win_rate = float(len(wins) / n_trades)
        profit_factor = gross_profit / abs(gross_loss) if gross_loss < 0 else float("inf") if gross_profit > 0 else 0.0
        avg_win = float(wins["net_pnl"].mean()) if len(wins) else 0.0
        avg_loss = float(losses["net_pnl"].mean()) if len(losses) else 0.0
        expectancy = float(trades["net_pnl"].mean())
        avg_return_pct = float(trades["return_pct"].mean())
        fees_total = float(trades["fees_total"].sum())
        if "gross_pnl" in trades.columns:
            gross_pnl_total = float(trades["gross_pnl"].sum())
        if "bars_held" in trades.columns:
            avg_holding_bars = float(trades["bars_held"].mean())
        if slippage_pct > 0 and "notional" in trades.columns:
            # Estimasi biaya slippage dari selisih harga fill vs harga referensi.
            # Entry: qty*fill - qty*ref = notional*s/(1+s).
            # Exit : qty*ref - qty*fill = gross*s/(1-s).
            gross_values = trades["gross_pnl"] if "gross_pnl" in trades.columns else trades["net_pnl"]
            entry_slip = trades["notional"] * (slippage_pct / (1.0 + slippage_pct))
            exit_gross = trades["notional"] + gross_values
            exit_slip = exit_gross * (slippage_pct / (1.0 - slippage_pct)) if slippage_pct < 1.0 else 0.0
            slippage_cost = float((entry_slip + exit_slip).sum())
    else:
        win_rate = 0.0
        profit_factor = 0.0
        avg_win = 0.0
        avg_loss = 0.0
        expectancy = 0.0
        avg_return_pct = 0.0
        fees_total = 0.0

    exposure = float(in_position.mean()) if in_position is not None and len(in_position) else 0.0

    # Turnover: total notional yang diperdagangkan dibagi rata-rata equity.
    # Mengukur seberapa sering modal diputar (biaya transaksi terkait langsung).
    avg_equity = float(equity.mean()) if len(equity) else float(initial_cash)
    if n_trades and "notional" in trades.columns and avg_equity > 0:
        turnover = float(trades["notional"].sum()) / avg_equity
    else:
        turnover = 0.0

    # Gross return = PnL kotor (sebelum fee) relatif modal awal.
    gross_return = gross_pnl_total / initial_cash if initial_cash > 0 else 0.0
    # Return per unit exposure: return total (%) dibagi exposure (%).
    # Berguna membandingkan kualitas sinyal tanpa terdistorsi exposure rendah.
    exposure_pct = exposure * 100.0
    return_per_exposure = (total_return * 100.0 / exposure_pct) if exposure_pct > 0 else 0.0

    return {
        "initial_cash": float(initial_cash),
        "final_equity": final_equity,
        "total_return_pct": total_return * 100.0,
        "gross_return_pct": gross_return * 100.0,
        "net_return_pct": total_return * 100.0,
        "cagr_pct": cagr * 100.0,
        "max_drawdown_pct": max_drawdown * 100.0,
        "sharpe": sharpe,
        "sortino": sortino,
        "turnover": turnover,
        "num_trades": n_trades,
        "win_rate_pct": win_rate * 100.0,
        "profit_factor": profit_factor,
        "avg_win_usdt": avg_win,
        "avg_loss_usdt": avg_loss,
        "expectancy_usdt": expectancy,
        "avg_trade_return_pct": avg_return_pct,
        "avg_holding_bars": avg_holding_bars,
        "fees_paid_usdt": fees_total,
        "slippage_cost_usdt": slippage_cost,
        "exposure_pct": exposure_pct,
        "return_per_exposure_pct": return_per_exposure,
    }
