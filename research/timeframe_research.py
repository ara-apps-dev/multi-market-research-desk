"""Riset multi-timeframe 1h / 4h / 1d (RESEARCH ONLY).

Data 1h di-resample kronologis ke 4h dan 1d tanpa memakai candle yang belum
selesai. Fee/slippage identik dengan asumsi eksekusi 1h. ``max_holding_bars``
diskalakan agar durasi holding (wall-clock) tetap sebanding antar timeframe.

Stabilitas diukur dengan membagi tiap timeframe menjadi beberapa segmen
kronologis dan melaporkan sebaran return segmen (indikasi konsistensi).
"""

from __future__ import annotations

import dataclasses
from dataclasses import dataclass, field
from typing import Any

import numpy as np
import pandas as pd

from backtest.engine import BacktestEngine
from core.config import ResearchConfig, Settings
from core.timeframes import timeframe_ms
from market_data.resample import resample_ohlcv
from research.edge_isolation import _resolve_names
from research.research_backtest import (
    RESEARCH_LABEL,
    ResearchBacktestEngine,
    benchmark_buy_and_hold,
)
from strategies.indicators import warmup_bars
from strategies.registry import make_strategy

DEFAULT_TIMEFRAMES = ("1h", "4h", "1d")

_METRIC_KEYS = (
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


def scale_holding_bars(
    max_holding_bars: int,
    source_timeframe: str,
    target_timeframe: str,
) -> int:
    """Skalakan batas holding bar agar durasi wall-clock tetap sama."""
    if max_holding_bars <= 0:
        return 0
    ratio = timeframe_ms(source_timeframe) / timeframe_ms(target_timeframe)
    return max(1, int(round(max_holding_bars * ratio)))


def settings_for_timeframe(
    settings: Settings,
    target_timeframe: str,
    source_timeframe: str | None = None,
) -> Settings:
    """Turunkan Settings untuk timeframe target tanpa mengubah config asli."""
    source_timeframe = source_timeframe or settings.market.timeframe
    if target_timeframe == source_timeframe:
        return settings
    backtest = dataclasses.replace(
        settings.backtest,
        max_holding_bars=scale_holding_bars(
            settings.backtest.max_holding_bars, source_timeframe, target_timeframe
        ),
    )
    market = dataclasses.replace(settings.market, timeframe=target_timeframe)
    return dataclasses.replace(settings, market=market, backtest=backtest)


def _pick(metrics: dict[str, Any]) -> dict[str, Any]:
    return {k: metrics.get(k, 0.0) for k in _METRIC_KEYS}


@dataclass
class SegmentStability:
    n_segments: int
    segment_returns_pct: list[float]
    segment_trades: list[int]
    positive_segments: int
    std_return_pct: float
    skipped_segments: int = 0

    def to_dict(self) -> dict[str, Any]:
        return dataclasses.asdict(self)


@dataclass
class TimeframeRow:
    timeframe: str
    strategy: str
    bars: int
    production: dict[str, Any]
    research: dict[str, Any]
    buy_hold: dict[str, Any]
    stability: SegmentStability
    warnings: list[str] = field(default_factory=list)

    @property
    def research_minus_buy_hold_pct(self) -> float:
        return float(self.research["net_return_pct"] - self.buy_hold["net_return_pct"])

    def to_dict(self) -> dict[str, Any]:
        return {
            "label": RESEARCH_LABEL,
            "timeframe": self.timeframe,
            "strategy": self.strategy,
            "bars": self.bars,
            "production": dict(self.production),
            "research": dict(self.research),
            "buy_hold": dict(self.buy_hold),
            "research_minus_buy_hold_pct": self.research_minus_buy_hold_pct,
            "stability": self.stability.to_dict(),
            "warnings": list(self.warnings),
        }


@dataclass
class TimeframeResearchReport:
    source_timeframe: str
    n_segments: int
    rows: list[TimeframeRow]
    resample_info: dict[str, dict[str, Any]]
    warnings: list[str] = field(default_factory=list)
    label: str = RESEARCH_LABEL

    def to_dict(self) -> dict[str, Any]:
        return {
            "label": self.label,
            "source_timeframe": self.source_timeframe,
            "n_segments": self.n_segments,
            "resample_info": dict(self.resample_info),
            "rows": [row.to_dict() for row in self.rows],
            "warnings": list(self.warnings),
        }

    def summary(self) -> str:
        lines = [
            f"[{self.label}] MULTI-TIMEFRAME RESEARCH "
            f"(source={self.source_timeframe}, segments={self.n_segments})",
            "  TF  | Strategi | Net% | Trades | Exposure% | Fee | MaxDD% | PosSeg",
        ]
        for row in self.rows:
            s = row.stability
            lines.append(
                f"  {row.timeframe:<3} | {row.strategy:<18} | "
                f"{row.research['net_return_pct']:>7.2f} | "
                f"{row.research['num_trades']:>6d} | "
                f"{row.research['exposure_pct']:>9.2f} | "
                f"{row.research['fees_paid_usdt']:>5.3f} | "
                f"{row.research['max_drawdown_pct']:>6.2f} | "
                f"{s.positive_segments}/{s.n_segments}"
            )
        if self.warnings:
            lines.append("  Warnings:")
            lines.extend(f"   - {w}" for w in self.warnings)
        return "\n".join(lines)


def _segment_stability(
    settings: Settings,
    frame: pd.DataFrame,
    strategy,
    timeframe: str,
    n_segments: int,
    research_config: ResearchConfig | None,
) -> SegmentStability:
    n = len(frame)
    min_bars = warmup_bars(settings.strategy) + 5
    returns: list[float] = []
    trades: list[int] = []
    skipped = 0
    for indices in np.array_split(np.arange(n), n_segments):
        if len(indices) < min_bars:
            skipped += 1
            continue
        segment = frame.iloc[indices[0] : indices[-1] + 1].reset_index(drop=True)
        engine = ResearchBacktestEngine(
            settings,
            strategy=strategy,
            research_config=research_config,
            timeframe=timeframe,
        )
        result = engine.run(segment)
        returns.append(float(result.metrics["net_return_pct"]))
        trades.append(int(result.metrics["num_trades"]))
    positive = sum(1 for r in returns if r > 0)
    std = float(np.std(returns, ddof=0)) if len(returns) > 1 else 0.0
    return SegmentStability(
        n_segments=len(returns),
        segment_returns_pct=returns,
        segment_trades=trades,
        positive_segments=positive,
        std_return_pct=std,
        skipped_segments=skipped,
    )


def run_timeframe_research(
    settings: Settings,
    df: pd.DataFrame,
    strategy_names: tuple[str, ...] | list[str] | None = None,
    source_timeframe: str | None = None,
    timeframes: tuple[str, ...] = DEFAULT_TIMEFRAMES,
    n_segments: int = 4,
    research_config: ResearchConfig | None = None,
) -> TimeframeResearchReport:
    """Uji strategi baseline pada beberapa timeframe (RESEARCH ONLY)."""
    source_timeframe = source_timeframe or settings.market.timeframe
    if strategy_names:
        names = [str(n).strip() for n in strategy_names if str(n).strip()]
    else:
        names = ["trend_breakout", "ema_trend", "donchian_breakout", "momentum", "mean_reversion"]

    names = _resolve_names(names)
    if n_segments < 2:
        raise ValueError("n_segments minimal 2")

    rows: list[TimeframeRow] = []
    resample_info: dict[str, dict[str, Any]] = {}
    warnings: list[str] = [
        "RESEARCH ONLY: tidak ada klaim keamanan live.",
        "Timeframe dipilih dari performa dev; final holdout Tahap 4 tidak dipakai.",
    ]

    for tf in timeframes:
        if tf == source_timeframe:
            frame = df
            info = {"source": source_timeframe, "bars": int(len(df))}
        else:
            frame = resample_ohlcv(df, tf, source_timeframe)
            info = dict(frame.attrs)
            info["source"] = source_timeframe
        resample_info[tf] = info

        tf_settings = settings_for_timeframe(settings, tf, source_timeframe)
        buy_hold = benchmark_buy_and_hold(frame, tf_settings, tf)
        bh_metrics = _pick(buy_hold.metrics)

        if len(frame) <= warmup_bars(tf_settings.strategy) + 5:
            warnings.append(f"Timeframe {tf} terlalu pendek setelah resampling ({len(frame)} bar).")
            continue

        for name in names:
            prod = BacktestEngine(
                tf_settings, strategy=make_strategy(name, tf_settings.strategy)
            ).run(frame)
            research_engine = ResearchBacktestEngine(
                tf_settings,
                strategy=make_strategy(name, tf_settings.strategy),
                research_config=research_config,
                timeframe=tf,
            )
            research = research_engine.run(frame)
            stability = _segment_stability(
                tf_settings,
                frame,
                make_strategy(name, tf_settings.strategy),
                tf,
                n_segments,
                research_config,
            )
            row_warnings: list[str] = []
            if int(research.metrics["num_trades"]) < int(settings.walk_forward.min_trades_warning):
                row_warnings.append(
                    f"Trade terlalu sedikit ({research.metrics['num_trades']}) untuk klaim edge."
                )
            if stability.n_segments and stability.positive_segments <= stability.n_segments // 2:
                row_warnings.append(
                    "Return tidak konsisten antar segmen (< separuh segmen positif)."
                )
            rows.append(
                TimeframeRow(
                    timeframe=tf,
                    strategy=name,
                    bars=int(len(frame)),
                    production=_pick(prod.metrics),
                    research=_pick(research.metrics),
                    buy_hold=bh_metrics,
                    stability=stability,
                    warnings=row_warnings,
                )
            )

    return TimeframeResearchReport(
        source_timeframe=source_timeframe,
        n_segments=n_segments,
        rows=rows,
        resample_info=resample_info,
        warnings=warnings,
    )
