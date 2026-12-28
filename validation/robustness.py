"""Robustness & sensitivity testing (diagnostik, tanpa optimasi profit).

Yang diuji:
- Fee lebih rendah / baseline / lebih tinggi.
- Slippage lebih rendah / baseline / lebih tinggi.
- Parameter strategi sedikit di bawah dan di atas baseline.
- Regime pasar: bullish, bearish, sideways, volatilitas tinggi/rendah.

PENTING: modul ini hanya MENGUKUR sensitivitas. Tidak ada proses pencarian
parameter terbaik, dan hasilnya tidak boleh dipakai untuk memilih parameter
berdasarkan data test. Parameter baseline tidak diubah permanen.
"""

from __future__ import annotations

import dataclasses
import logging
from dataclasses import dataclass, field
from typing import Any

import numpy as np
import pandas as pd

from backtest.engine import BacktestEngine
from core.config import RobustnessConfig, Settings, StrategyConfig
from strategies.base import BaseStrategy
from strategies.indicators import validate_ohlcv
from strategies.registry import make_strategy, param_specs
from validation.walk_forward import _safe_number

logger = logging.getLogger(__name__)


@dataclass
class ScenarioResult:
    name: str
    category: str  # baseline | fee | slippage | parameter
    metrics: dict[str, Any]
    buy_hold_pct: float
    delta_return_pct: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        keys = (
            "final_equity",
            "total_return_pct",
            "max_drawdown_pct",
            "sharpe",
            "num_trades",
            "win_rate_pct",
            "profit_factor",
            "expectancy_usdt",
            "fees_paid_usdt",
        )
        payload = {"name": self.name, "category": self.category}
        payload.update({k: _safe_number(self.metrics.get(k)) for k in keys})
        payload["buy_hold_pct"] = _safe_number(self.buy_hold_pct)
        payload["delta_return_pct"] = _safe_number(self.delta_return_pct)
        return payload


@dataclass
class RegimeWindow:
    index: int
    start_ts: int
    end_ts: int
    bars: int
    trend_regime: str
    vol_regime: str
    return_pct: float
    buy_hold_pct: float
    metrics: dict[str, Any]

    def to_dict(self) -> dict[str, Any]:
        keys = (
            "total_return_pct",
            "max_drawdown_pct",
            "profit_factor",
            "num_trades",
            "win_rate_pct",
        )
        payload = {
            "window": self.index,
            "bars": self.bars,
            "trend_regime": self.trend_regime,
            "vol_regime": self.vol_regime,
            "buy_hold_pct": _safe_number(self.buy_hold_pct),
        }
        payload.update({k: _safe_number(self.metrics.get(k)) for k in keys})
        return payload


@dataclass
class RobustnessReport:
    baseline: ScenarioResult
    scenarios: list[ScenarioResult]
    regimes: list[RegimeWindow]
    regime_summary: dict[str, dict[str, Any]]
    failures: list[str]
    warnings: list[str]
    config: RobustnessConfig
    total_bars: int
    strategy_name: str = ""


    def to_dict(self) -> dict[str, Any]:
        return {
            "strategy": self.strategy_name,
            "total_bars": self.total_bars,
            "config": {
                "fee_multipliers": list(self.config.fee_multipliers),
                "slippage_multipliers": list(self.config.slippage_multipliers),
                "parameter_deltas": list(self.config.parameter_deltas),
                "regime_windows": self.config.regime_windows,
                "regime_bull_pct": self.config.regime_bull_pct,
                "regime_bear_pct": self.config.regime_bear_pct,
            },
            "baseline": self.baseline.to_dict(),
            "scenarios": [s.to_dict() for s in self.scenarios],
            "regimes": [r.to_dict() for r in self.regimes],
            "regime_summary": self.regime_summary,
            "failures": list(self.failures),
            "warnings": list(self.warnings),
        }

    def summary(self) -> str:
        b = self.baseline.metrics
        lines = [
            "=" * 68,
            "ROBUSTNESS / SENSITIVITY TESTING",
            "=" * 68,
            f"Strategi  : {self.strategy_name}",
            f"Total bar : {self.total_bars}",
            f"Baseline  : return {b['total_return_pct']:+.2f}% | "
            f"maxDD {b['max_drawdown_pct']:.2f}% | PF {b['profit_factor']:.2f} | "
            f"trades {b['num_trades']}",
            "-" * 68,
            f"{'skenario':<34}{'ret%':>9}{'dd%':>9}{'PF':>8}{'trades':>8}",
        ]
        for s in self.scenarios:
            m = s.metrics
            lines.append(
                f"{s.name:<34}{m['total_return_pct']:>+9.2f}"
                f"{m['max_drawdown_pct']:>9.2f}{m['profit_factor']:>8.2f}"
                f"{m['num_trades']:>8d}"
            )
        lines += ["-" * 68, "REGIME PASAR"]
        for r in self.regimes:
            lines.append(
                f"  win {r.index}: {r.trend_regime:<9} vol={r.vol_regime:<5} "
                f"ret {r.return_pct:+.2f}% (B&H {r.buy_hold_pct:+.2f}%) "
                f"dd {r.metrics['max_drawdown_pct']:.2f}% "
                f"PF {r.metrics['profit_factor']:.2f} n={r.metrics['num_trades']}"
            )
        if self.regime_summary:
            lines.append("-" * 68)
            for label, agg in self.regime_summary.items():
                lines.append(
                    f"  {label:<18} avg ret {agg['avg_return_pct']:+.2f}% | "
                    f"avg DD {agg['avg_max_drawdown_pct']:.2f}% | "
                    f"total trades {agg['total_trades']}"
                )
        if self.failures:
            lines += ["-" * 68, "PARAMETER/SKENARIO YANG MENGGAGALKAN:"]
            for f in self.failures:
                lines.append(f"  ! {f}")
        for w in self.warnings:
            lines.append(f"PERINGATAN: {w}")
        lines.append("=" * 68)
        return "\n".join(lines)


def _buy_hold_pct(frame: pd.DataFrame) -> float:
    if len(frame) < 2:
        return 0.0
    first = float(frame["close"].iloc[0])
    last = float(frame["close"].iloc[-1])
    return (last / first - 1.0) * 100.0 if first > 0 else 0.0


def _run_frame(
    settings: Settings,
    frame: pd.DataFrame,
    strategy: BaseStrategy | None = None,
) -> dict[str, Any]:
    engine = BacktestEngine(settings, strategy=strategy)
    return engine.run(frame).metrics


def _scale_int(value: int, delta: float, low: int, high: int) -> int:
    return int(min(max(round(value * (1.0 + delta)), low), high))


def _scale_float(value: float, delta: float, low: float, high: float) -> float:
    return float(min(max(value * (1.0 + delta), low), high))


def _parameter_label(delta: float) -> str:
    return f"param {delta:+.0%}"


def _run_parameter_scenarios(
    settings: Settings,
    df: pd.DataFrame,
    deltas: tuple[float, ...],
    strategy: BaseStrategy,
) -> list[ScenarioResult]:
    """Uji tiap parameter strategi secara terpisah pada beberapa delta relatif."""
    out: list[ScenarioResult] = []
    specs = param_specs(strategy.name)
    if not specs:
        return out
    for delta in deltas:
        if delta == 0.0:
            continue  # baseline sudah diukur terpisah
        for name, kind, low, high in specs:
            base_value = getattr(settings.strategy, name)
            if kind == "int":
                new_value = _scale_int(int(base_value), delta, int(low), int(high))
            else:
                new_value = _scale_float(float(base_value), delta, low, high)
            if new_value == base_value:
                continue  # tidak ada perubahan efektif (mis. pembulatan)
            strategy_cfg: StrategyConfig = dataclasses.replace(
                settings.strategy, **{name: new_value}
            )
            variant = make_strategy(strategy.name, strategy_cfg)
            metrics = _run_frame(settings, df, strategy=variant)
            out.append(
                ScenarioResult(
                    name=f"{name} {delta:+.0%} ({base_value}->{new_value})",
                    category="parameter",
                    metrics=metrics,
                    buy_hold_pct=_buy_hold_pct(df),
                )
            )
    return out


def _classify_volatility(vols: list[float]) -> list[str]:
    """Bagi window menjadi volatilitas tinggi/rendah relatif terhadap median."""
    if not vols:
        return []
    median = float(np.median(vols))
    return ["high_vol" if v > median else "low_vol" for v in vols]


def _summarize_regimes(regimes: list[RegimeWindow]) -> dict[str, dict[str, Any]]:
    summary: dict[str, dict[str, Any]] = {}
    for r in regimes:
        for label in (r.trend_regime, r.vol_regime):
            bucket = summary.setdefault(
                label,
                {"windows": 0, "avg_return_pct": 0.0, "avg_max_drawdown_pct": 0.0, "total_trades": 0},
            )
            bucket["windows"] += 1
            bucket["avg_return_pct"] += r.metrics["total_return_pct"]
            bucket["avg_max_drawdown_pct"] += r.metrics["max_drawdown_pct"]
            bucket["total_trades"] += int(r.metrics["num_trades"])
    for bucket in summary.values():
        if bucket["windows"]:
            bucket["avg_return_pct"] /= bucket["windows"]
            bucket["avg_max_drawdown_pct"] /= bucket["windows"]
    return summary


def run_robustness(
    settings: Settings,
    df: pd.DataFrame,
    strategy: BaseStrategy | None = None,
    cfg: RobustnessConfig | None = None,
) -> RobustnessReport:
    """Jalankan seluruh uji sensitivitas & regime pada ``df``."""
    validate_ohlcv(df)
    cfg = cfg or settings.robustness
    strategy = strategy or make_strategy("trend_breakout", settings.strategy)
    if cfg.regime_windows < 1:
        raise ValueError("regime_windows harus >= 1")
    if len(df) < cfg.regime_windows * 2:
        raise ValueError("Data terlalu pendek untuk regime testing")

    baseline_metrics = _run_frame(settings, df, strategy=strategy)
    baseline = ScenarioResult(
        name="baseline",
        category="baseline",
        metrics=baseline_metrics,
        buy_hold_pct=_buy_hold_pct(df),
    )
    scenarios: list[ScenarioResult] = []

    # Fee sensitivity.
    for mult in cfg.fee_multipliers:
        if mult == 1.0:
            continue
        alt = dataclasses.replace(
            settings,
            backtest=dataclasses.replace(
                settings.backtest, fee_pct=settings.backtest.fee_pct * mult
            ),
        )
        metrics = _run_frame(alt, df, strategy=strategy)
        scenarios.append(
            ScenarioResult(
                name=f"fee x{mult:g}",
                category="fee",
                metrics=metrics,
                buy_hold_pct=baseline.buy_hold_pct,
                delta_return_pct=metrics["total_return_pct"] - baseline_metrics["total_return_pct"],
            )
        )

    # Slippage sensitivity.
    for mult in cfg.slippage_multipliers:
        if mult == 1.0:
            continue
        alt = dataclasses.replace(
            settings,
            backtest=dataclasses.replace(
                settings.backtest, slippage_pct=settings.backtest.slippage_pct * mult
            ),
        )
        metrics = _run_frame(alt, df, strategy=strategy)
        scenarios.append(
            ScenarioResult(
                name=f"slippage x{mult:g}",
                category="slippage",
                metrics=metrics,
                buy_hold_pct=baseline.buy_hold_pct,
                delta_return_pct=metrics["total_return_pct"] - baseline_metrics["total_return_pct"],
            )
        )

    # Parameter sensitivity.
    param_scenarios = _run_parameter_scenarios(settings, df, cfg.parameter_deltas, strategy)
    for s in param_scenarios:
        s.delta_return_pct = s.metrics["total_return_pct"] - baseline_metrics["total_return_pct"]
    scenarios.extend(param_scenarios)

    # Regime testing: bagi data menjadi window kronologis berurutan.
    n = len(df)
    edges = np.linspace(0, n, cfg.regime_windows + 1, dtype=int)
    windows: list[tuple[int, int]] = [
        (int(edges[i]), int(edges[i + 1])) for i in range(cfg.regime_windows)
    ]
    window_vols: list[float] = []
    window_returns: list[float] = []
    for start, end in windows:
        frame = df.iloc[start:end]
        rets = frame["close"].pct_change().dropna()
        window_vols.append(float(rets.std(ddof=0)) if len(rets) > 1 else 0.0)
        window_returns.append(_buy_hold_pct(frame))
    vol_labels = _classify_volatility(window_vols)

    regimes: list[RegimeWindow] = []
    for idx, ((start, end), ret, vol_label) in enumerate(
        zip(windows, window_returns, vol_labels)
    ):
        frame = df.iloc[start:end].reset_index(drop=True)
        metrics = _run_frame(settings, frame, strategy=strategy)
        if ret >= cfg.regime_bull_pct:
            trend = "bullish"
        elif ret <= cfg.regime_bear_pct:
            trend = "bearish"
        else:
            trend = "sideways"
        regimes.append(
            RegimeWindow(
                index=idx,
                start_ts=int(frame["timestamp"].iloc[0]),
                end_ts=int(frame["timestamp"].iloc[-1]),
                bars=len(frame),
                trend_regime=trend,
                vol_regime=vol_label,
                return_pct=metrics["total_return_pct"],
                buy_hold_pct=ret,
                metrics=metrics,
            )
        )

    regime_summary = _summarize_regimes(regimes)

    # Deteksi skenario yang relatif gagal (diagnostik, bukan tuning).
    failures: list[str] = []
    for s in scenarios:
        m = s.metrics
        if m["num_trades"] == 0:
            failures.append(f"{s.name}: tidak ada trade")
        elif m["profit_factor"] < 1.0 and baseline_metrics["profit_factor"] >= 1.0:
            failures.append(
                f"{s.name}: profit factor turun ke {m['profit_factor']:.2f} (<1)"
            )
        elif s.delta_return_pct < -5.0:
            failures.append(
                f"{s.name}: return turun {s.delta_return_pct:+.2f}% dari baseline"
            )
    for r in regimes:
        if r.metrics["num_trades"] == 0:
            failures.append(f"regime win {r.index} ({r.trend_regime}/{r.vol_regime}): tidak ada trade")

    warnings: list[str] = []
    total_regime_trades = sum(r.metrics["num_trades"] for r in regimes)
    if total_regime_trades < cfg.min_trades_warning:
        warnings.append(
            f"Total trade antar regime hanya {total_regime_trades} "
            f"(< {cfg.min_trades_warning}); jangan simpulkan robustness dari sampel kecil."
        )
    scenario_returns = [s.metrics["total_return_pct"] for s in scenarios]
    if len(scenario_returns) >= 2:
        spread = max(scenario_returns) - min(scenario_returns)
        if spread > 10.0:
            warnings.append(
                f"Rentang return antar skenario {spread:.2f}% — sensitif terhadap "
                f"parameter/biaya (indikasi risiko overfitting)."
            )
        if any(r > 0 for r in scenario_returns) and any(r < 0 for r in scenario_returns):
            warnings.append(
                "Tanda return berubah antar skenario menunjukkan performa tidak stabil."
            )

    return RobustnessReport(
        baseline=baseline,
        scenarios=scenarios,
        regimes=regimes,
        regime_summary=regime_summary,
        failures=failures,
        warnings=warnings,
        config=cfg,
        total_bars=n,
        strategy_name=strategy.name,
    )
