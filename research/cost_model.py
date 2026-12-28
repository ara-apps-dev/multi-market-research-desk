"""Model biaya eksplisit & sensitivitas (RESEARCH ONLY).

Akuntansi broker yang menjadi acuan:
- ``gross_pnl`` = qty*fill_exit - notional → **net of slippage, gross of fee**;
- ``net_pnl``   = gross_pnl - fees → net of fee dan slippage;
- ``entry_price``/``exit_price`` adalah harga fill (sudah termasuk slippage).

Modul ini merekonstruksi PnL *pre-cost* (sebelum fee & slippage) dengan
membalik harga fill memakai asumsi slippage, lalu mendekomposisi biaya menjadi
entry fee, exit fee, entry slippage, exit slippage. Sensitivitas dilakukan
sebagai overlay biaya pada trade yang sama (bukan re-simulasi): kuantitas dan
harga referensi dipertahankan, hanya tarif biaya yang diskalakan. Ini menjaga
perbandingan antar strategi & benchmark tetap konsisten.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Any, Mapping, Sequence

import numpy as np
import pandas as pd

from core.config import Settings

DEFAULT_FEE_PCT = 0.001
DEFAULT_SLIPPAGE_PCT = 0.0005
DEFAULT_MULTIPLIERS = (1.0, 1.5, 2.0)


@dataclass(frozen=True)
class CostAssumptions:
    """Asumsi biaya per sisi (fee & slippage) dalam fraksi, bukan persen."""

    fee_pct: float = DEFAULT_FEE_PCT
    slippage_pct: float = DEFAULT_SLIPPAGE_PCT

    def __post_init__(self) -> None:
        if not 0.0 <= self.fee_pct < 1.0:
            raise ValueError(f"fee_pct harus 0..1, dapat {self.fee_pct!r}")
        if not 0.0 <= self.slippage_pct < 1.0:
            raise ValueError(f"slippage_pct harus 0..1, dapat {self.slippage_pct!r}")

    @property
    def round_trip_pct(self) -> float:
        """Perkiraan biaya round-trip (%) = 2*fee + 2*slippage."""
        return round((2.0 * self.fee_pct + 2.0 * self.slippage_pct) * 100.0, 4)

    def scaled(self, fee_multiplier: float, slippage_multiplier: float) -> "CostAssumptions":
        if fee_multiplier < 0.0 or slippage_multiplier < 0.0:
            raise ValueError("multiplier biaya tidak boleh negatif")
        return replace(
            self,
            fee_pct=self.fee_pct * float(fee_multiplier),
            slippage_pct=self.slippage_pct * float(slippage_multiplier),
        )


def assumptions_from_settings(settings: Settings) -> CostAssumptions:
    """Ambil fee/slippage dari konfigurasi backtest (read-only, tanpa ubah config)."""
    return CostAssumptions(
        fee_pct=float(settings.backtest.fee_pct),
        slippage_pct=float(settings.backtest.slippage_pct),
    )


def volatility_scaled_slippage_pct(
    base_slippage_pct: float,
    atr_pct: float | None,
    reference_atr_pct: float = 0.5,
    cap_multiplier: float = 3.0,
) -> float:
    """Slippage hipotetis dari ATR% bar keputusan (tanpa future info).

    Slippage tidak pernah lebih rendah dari baseline; naik linear terhadap
    ATR%/referensi, dibatasi ``cap_multiplier``. Bila ATR tidak tersedia,
    baseline dipakai apa adanya.
    """
    if base_slippage_pct < 0.0:
        raise ValueError("base_slippage_pct tidak boleh negatif")
    if atr_pct is None or not np.isfinite(atr_pct) or atr_pct <= 0.0:
        return float(base_slippage_pct)
    if reference_atr_pct <= 0.0:
        raise ValueError("reference_atr_pct harus > 0")
    multiplier = min(max(1.0, float(atr_pct) / reference_atr_pct), float(cap_multiplier))
    return float(base_slippage_pct) * multiplier


def _require_trade_columns(trades: pd.DataFrame) -> None:
    missing = [
        col
        for col in ("entry_price", "exit_price", "qty", "notional", "net_pnl", "fees_total")
        if col not in trades.columns
    ]
    if missing:
        raise KeyError(f"kolom trade tidak lengkap: {missing}")


def decompose_trades(
    trades: pd.DataFrame, assumptions: CostAssumptions | None = None
) -> pd.DataFrame:
    """Dekomposisi per trade: fee, slippage, PnL pre-cost, PnL net."""
    costs = assumptions or CostAssumptions()
    if trades is None or len(trades) == 0:
        cols = [
            "entry_fee_usdt",
            "exit_fee_usdt",
            "entry_slippage_usdt",
            "exit_slippage_usdt",
            "slippage_usdt",
            "fees_usdt",
            "true_gross_pnl_usdt",
            "net_pnl_usdt",
            "cost_total_usdt",
        ]
        return pd.DataFrame(columns=cols)
    _require_trade_columns(trades)
    out = trades.copy()
    s = costs.slippage_pct
    qty = out["qty"].astype("float64")
    entry_fill = out["entry_price"].astype("float64")
    exit_fill = out["exit_price"].astype("float64")
    notional = out["notional"].astype("float64")

    entry_ref = entry_fill / (1.0 + s) if s >= 0.0 else entry_fill
    exit_ref = exit_fill / (1.0 - s) if s < 1.0 else exit_fill

    out["entry_fee_usdt"] = out["entry_fee"].astype("float64") if "entry_fee" in out else np.nan
    out["exit_fee_usdt"] = out["exit_fee"].astype("float64") if "exit_fee" in out else np.nan
    out["entry_slippage_usdt"] = qty * (entry_fill - entry_ref)
    out["exit_slippage_usdt"] = qty * (exit_ref - exit_fill)
    out["slippage_usdt"] = out["entry_slippage_usdt"] + out["exit_slippage_usdt"]
    out["fees_usdt"] = out["fees_total"].astype("float64")
    out["true_gross_pnl_usdt"] = qty * exit_ref - qty * entry_ref
    out["net_pnl_usdt"] = out["net_pnl"].astype("float64")
    out["cost_total_usdt"] = out["fees_usdt"] + out["slippage_usdt"]

    # Validasi internal: reconstrusi harus konsisten dengan akuntansi broker.
    residual = out["true_gross_pnl_usdt"] - out["cost_total_usdt"] - out["net_pnl_usdt"]
    if len(residual) and float(np.nanmax(np.abs(residual))) > 1e-6 * max(1.0, float(notional.abs().max())):
        raise ValueError("dekomposisi biaya tidak konsisten dengan net_pnl broker")
    return out


def _raw_costs(
    trades: pd.DataFrame, assumptions: CostAssumptions
) -> dict[str, float]:
    if trades is None or len(trades) == 0:
        return {
            "true_gross": 0.0,
            "fees": 0.0,
            "slippage": 0.0,
            "net": 0.0,
            "notional": 0.0,
            "holding_bars": 0.0,
            "n": 0.0,
        }
    parts = decompose_trades(trades, assumptions)
    return {
        "true_gross": float(parts["true_gross_pnl_usdt"].sum()),
        "fees": float(parts["fees_usdt"].sum()),
        "slippage": float(parts["slippage_usdt"].sum()),
        "net": float(parts["net_pnl_usdt"].sum()),
        "notional": float(parts["notional"].astype("float64").sum()),
        "holding_bars": float(parts["bars_held"].mean()) if "bars_held" in parts else 0.0,
        "n": float(len(parts)),
    }


def _safe(value: float | None, digits: int = 6) -> float | None:
    if value is None:
        return None
    out = float(value)
    if not np.isfinite(out):
        return None
    return round(out, digits)


def _summary_from_raw(
    raw: Mapping[str, float],
    initial_cash: float,
    exposure_pct: float,
    avg_equity: float | None,
    turnover: float | None,
) -> dict[str, Any]:
    fees = float(raw["fees"])
    slippage = float(raw["slippage"])
    total_cost = fees + slippage
    true_gross = float(raw["true_gross"])
    net = float(raw["net"])
    n = float(raw["n"])
    cash = float(initial_cash)
    gross_return_pct = 100.0 * true_gross / cash if cash > 0 else None
    net_return_pct = 100.0 * net / cash if cash > 0 else None
    exposure = float(exposure_pct)
    return {
        "num_trades": int(n),
        "gross_pnl_usdt": _safe(true_gross),
        "gross_return_pct": _safe(gross_return_pct),
        "gross_expectancy_usdt": _safe(true_gross / n) if n else None,
        "fee_cost_usdt": _safe(fees),
        "fee_cost_pct_initial": _safe(100.0 * fees / cash) if cash > 0 else None,
        "slippage_cost_usdt": _safe(slippage),
        "slippage_cost_pct_initial": _safe(100.0 * slippage / cash) if cash > 0 else None,
        "total_cost_usdt": _safe(total_cost),
        "total_cost_pct_initial": _safe(100.0 * total_cost / cash) if cash > 0 else None,
        "net_pnl_usdt": _safe(net),
        "net_return_pct": _safe(net_return_pct),
        "net_expectancy_usdt": _safe(net / n) if n else None,
        "cost_to_gross_edge": _safe(total_cost / true_gross) if true_gross > 0 else None,
        "gross_edge_positive": bool(true_gross > 0.0),
        "turnover": _safe(turnover),
        "avg_equity_usdt": _safe(avg_equity),
        "exposure_pct": _safe(exposure),
        "avg_holding_bars": _safe(raw["holding_bars"]),
        "notional_traded_usdt": _safe(raw["notional"]),
        "return_per_exposure_pct": _safe(net_return_pct / exposure)
        if net_return_pct is not None and exposure > 0
        else None,
    }


def cost_summary(
    trades: pd.DataFrame,
    initial_cash: float,
    exposure_pct: float,
    assumptions: CostAssumptions | None = None,
    avg_equity: float | None = None,
) -> dict[str, Any]:
    """Ringkasan biaya baseline: gross/net return, expectancy, cost-to-edge."""
    costs = assumptions or CostAssumptions()
    raw = _raw_costs(trades, costs)
    equity = avg_equity if avg_equity is not None else initial_cash
    turnover = raw["notional"] / equity if equity > 0 and raw["n"] else 0.0
    out = _summary_from_raw(raw, initial_cash, exposure_pct, equity, turnover)
    out["assumptions"] = {
        "fee_pct_per_side": costs.fee_pct,
        "slippage_pct_per_side": costs.slippage_pct,
        "round_trip_pct": costs.round_trip_pct,
    }
    return out


def sensitivity_analysis(
    trades: pd.DataFrame,
    initial_cash: float,
    exposure_pct: float,
    assumptions: CostAssumptions | None = None,
    fee_multipliers: Sequence[float] = DEFAULT_MULTIPLIERS,
    slippage_multipliers: Sequence[float] = DEFAULT_MULTIPLIERS,
    avg_equity: float | None = None,
) -> list[dict[str, Any]]:
    """Skenario biaya baseline/1.5x/2x (overlay pada trade & kuantitas yang sama)."""
    costs = assumptions or CostAssumptions()
    raw = _raw_costs(trades, costs)
    equity = avg_equity if avg_equity is not None else initial_cash
    turnover = raw["notional"] / equity if equity > 0 and raw["n"] else 0.0

    rows: list[dict[str, Any]] = []
    for fee_mult in fee_multipliers:
        for slip_mult in slippage_multipliers:
            scaled_raw = {
                **raw,
                "fees": raw["fees"] * float(fee_mult),
                "slippage": raw["slippage"] * float(slip_mult),
            }
            scaled_raw["net"] = (
                scaled_raw["true_gross"]
                - scaled_raw["fees"]
                - scaled_raw["slippage"]
            )
            row = _summary_from_raw(scaled_raw, initial_cash, exposure_pct, equity, turnover)
            row["fee_multiplier"] = float(fee_mult)
            row["slippage_multiplier"] = float(slip_mult)
            rows.append(row)
    return rows
