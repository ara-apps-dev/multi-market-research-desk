"""Signal edge isolation (RESEARCH ONLY).

Membandingkan tiap strategi pada lima rezim:
1. Risk manager produksi (BacktestEngine).
2. Research fixed-notional / fixed-fractional (tanpa circuit breaker).
3. Buy-and-hold full exposure.
4. Cash / no-trade.
5. Matched-exposure buy-and-hold (porsi modal = exposure strategi riset).

Tujuan: memisahkan kualitas sinyal dari efek rendahnya exposure, circuit
breaker, dan minimum notional. Tidak ada tuning dan tidak ada klaim edge
kecuali konsisten setelah biaya dan sebanding exposure.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import pandas as pd

from backtest.engine import BacktestEngine
from core.config import ResearchConfig, Settings
from research.research_backtest import (
    RESEARCH_LABEL,
    ResearchBacktestEngine,
    benchmark_buy_and_hold,
    benchmark_cash,
    benchmark_matched_exposure,
)
from strategies.registry import available_strategies, make_strategy

DEFAULT_STRATEGIES = (
    "trend_breakout",
    "ema_trend",
    "donchian_breakout",
    "momentum",
    "mean_reversion",
)

_METRIC_KEYS = (
    "final_equity",
    "gross_return_pct",
    "net_return_pct",
    "cagr_pct",
    "max_drawdown_pct",
    "profit_factor",
    "expectancy_usdt",
    "sharpe",
    "sortino",
    "num_trades",
    "win_rate_pct",
    "exposure_pct",
    "turnover",
    "fees_paid_usdt",
    "slippage_cost_usdt",
    "avg_holding_bars",
    "return_per_exposure_pct",
)


def _resolve_names(names: tuple[str, ...] | list[str] | None) -> list[str]:
    available = available_strategies()
    if not names:
        return list(DEFAULT_STRATEGIES)
    resolved = [str(n).strip() for n in names if str(n).strip()]
    unknown = [n for n in resolved if n not in available]
    if unknown:
        raise ValueError(f"Strategi tidak dikenal: {unknown}")
    return resolved


def _pick(metrics: dict[str, Any]) -> dict[str, Any]:
    out = {k: metrics.get(k, 0.0) for k in _METRIC_KEYS}
    out["risk_halted"] = bool(metrics.get("risk_halted", False))
    out["blocked_entries"] = int(metrics.get("blocked_entries", 0))
    out["positions_opened"] = int(metrics.get("positions_opened", metrics.get("num_trades", 0)))
    return out


@dataclass
class StrategyEdgeRow:
    name: str
    production: dict[str, Any]
    research: dict[str, Any]
    buy_hold: dict[str, Any]
    cash: dict[str, Any]
    matched_exposure: dict[str, Any]
    matched_exposure_fraction: float
    warnings: list[str] = field(default_factory=list)

    @property
    def research_minus_buy_hold_pct(self) -> float:
        return float(self.research["net_return_pct"] - self.buy_hold["net_return_pct"])

    @property
    def research_minus_matched_pct(self) -> float:
        return float(self.research["net_return_pct"] - self.matched_exposure["net_return_pct"])

    @property
    def production_minus_research_pct(self) -> float:
        return float(self.production["net_return_pct"] - self.research["net_return_pct"])

    @property
    def verdict(self) -> str:
        if int(self.research["num_trades"]) < 10:
            return "insufficient_data"
        if self.research_minus_matched_pct <= 0:
            return "underperforms_matched_exposure"
        return "outperforms_matched_exposure"

    def to_dict(self) -> dict[str, Any]:
        return {
            "label": RESEARCH_LABEL,
            "name": self.name,
            "production": dict(self.production),
            "research": dict(self.research),
            "buy_hold": dict(self.buy_hold),
            "cash": dict(self.cash),
            "matched_exposure": dict(self.matched_exposure),
            "matched_exposure_fraction": float(self.matched_exposure_fraction),
            "research_minus_buy_hold_pct": self.research_minus_buy_hold_pct,
            "research_minus_matched_pct": self.research_minus_matched_pct,
            "production_minus_research_pct": self.production_minus_research_pct,
            "verdict": self.verdict,
            "warnings": list(self.warnings),
        }


@dataclass
class EdgeIsolationReport:
    timeframe: str
    bars: int
    start_ts: int
    end_ts: int
    rows: list[StrategyEdgeRow]
    warnings: list[str] = field(default_factory=list)
    label: str = RESEARCH_LABEL

    def to_dict(self) -> dict[str, Any]:
        return {
            "label": self.label,
            "timeframe": self.timeframe,
            "bars": self.bars,
            "start_ts": self.start_ts,
            "end_ts": self.end_ts,
            "benchmarks": {
                "buy_and_hold": dict(self.rows[0].buy_hold) if self.rows else {},
                "cash": dict(self.rows[0].cash) if self.rows else {},
            },
            "strategies": [row.to_dict() for row in self.rows],
            "warnings": list(self.warnings),
        }

    def summary(self) -> str:
        lines = [
            f"[{self.label}] SIGNAL EDGE ISOLATION timeframe={self.timeframe} "
            f"bars={self.bars}",
            "  Strategi | Net% | Exposure% | Trades | Net-Matched% | Verdict",
        ]
        for row in self.rows:
            lines.append(
                f"  {row.name:<18} | {row.research['net_return_pct']:>7.2f} | "
                f"{row.research['exposure_pct']:>9.2f} | "
                f"{row.research['num_trades']:>6d} | "
                f"{row.research_minus_matched_pct:>12.2f} | {row.verdict}"
            )
        if self.warnings:
            lines.append("  Warnings:")
            lines.extend(f"   - {w}" for w in self.warnings)
        return "\n".join(lines)


def run_edge_isolation(
    settings: Settings,
    df: pd.DataFrame,
    strategy_names: tuple[str, ...] | list[str] | None = None,
    research_config: ResearchConfig | None = None,
    timeframe: str | None = None,
) -> EdgeIsolationReport:
    """Jalankan perbandingan 5 rezim untuk strategi terpilih (RESEARCH ONLY)."""
    timeframe = timeframe or settings.market.timeframe
    names = _resolve_names(strategy_names)
    min_trades = int(settings.walk_forward.min_trades_warning)

    buy_hold = benchmark_buy_and_hold(df, settings, timeframe)
    cash = benchmark_cash(df, settings, timeframe)

    shared: dict[str, Any] = {}
    rows: list[StrategyEdgeRow] = []
    for name in names:
        prod_engine = BacktestEngine(settings, strategy=make_strategy(name, settings.strategy))
        production = prod_engine.run(df)

        research_engine = ResearchBacktestEngine(
            settings,
            strategy=make_strategy(name, settings.strategy),
            research_config=research_config,
            timeframe=timeframe,
        )
        research = research_engine.run(df)

        fraction = float(research.metrics.get("exposure_pct", 0.0)) / 100.0
        matched = benchmark_matched_exposure(df, settings, fraction, timeframe)
        shared = {
            "buy_hold": _pick(buy_hold.metrics),
            "cash": _pick(cash.metrics),
            "matched": _pick(matched.metrics),
        }

        warnings: list[str] = []
        if int(research.metrics.get("num_trades", 0)) < min_trades:
            warnings.append(
                f"Trade riset terlalu sedikit ({research.metrics.get('num_trades')} < "
                f"{min_trades}); edge tidak dapat disimpulkan."
            )
        if production.metrics.get("risk_halted"):
            warnings.append(
                "Produksi berhenti oleh circuit breaker; return produksi mengukur "
                "keamanan akun, bukan kualitas sinyal."
            )
        if int(production.metrics.get("blocked_entries", 0)) > 0:
            warnings.append(
                f"{production.metrics['blocked_entries']} entry diblokir produksi "
                "(min notional / risk sizing)."
            )

        rows.append(
            StrategyEdgeRow(
                name=name,
                production=_pick(production.metrics),
                research=_pick(research.metrics),
                buy_hold=shared["buy_hold"],
                cash=shared["cash"],
                matched_exposure=shared["matched"],
                matched_exposure_fraction=fraction,
                warnings=warnings,
            )
        )

    report_warnings = [
        "RESEARCH ONLY: tidak ada klaim keamanan live.",
        "Matched-exposure B&H memakai porsi modal tetap = exposure rata-rata strategi "
        "riset; perbedaan return di luar itu menunjukkan kualitas sinyal, bukan exposure.",
    ]
    if not rows:
        report_warnings.append("Tidak ada strategi diuji.")

    return EdgeIsolationReport(
        timeframe=timeframe,
        bars=int(len(df)),
        start_ts=int(df["timestamp"].iloc[0]) if len(df) else 0,
        end_ts=int(df["timestamp"].iloc[-1]) if len(df) else 0,
        rows=rows,
        warnings=report_warnings,
    )
