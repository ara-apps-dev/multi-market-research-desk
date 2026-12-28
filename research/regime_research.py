"""Riset regime pasar & gross edge (RESEARCH ONLY — NOT VALIDATED FOR LIVE).

Modul ini menguji lima hipotesis yang **didefinisikan sebelum eksperimen**
(pre-registered) memakai development data saja. Setiap hipotesis memiliki
success criteria terukur, benchmark pembanding, ukuran sampel, dan
ketidakpastian statistik. Hasil positif maupun negatif dilaporkan apa adanya;
tidak ada filter arbitrer yang dipasang untuk mempercantik return historis.

Lima hipotesis (Module 6 / §10):
H1. Breakout lebih baik pada regime ``trending_high_vol``.
H2. Momentum lebih kuat pada pasar terarah persisten (``trending`` & arah naik).
H3. Mean reversion lebih baik pada regime ``ranging``.
H4. Holding lebih panjang menurunkan turnover & memperbaiki net expectancy.
H5. Transisi regime memberi informasi kapan sinyal sebaiknya dihindari.

Keamanan & keterbatasan:
- Live/paper/ML tidak disentuh; tidak ada order nyata/API key.
- Parameter strategi/risiko produksi tidak diubah. Hanya backtest riset yang
  sudah ada (``ResearchBacktestEngine``) dipakai untuk menghasilkan trade.
- Regime pada bar keputusan ``t`` dihitung dari data historis sampai ``t``
  (causal). Trade hasil eksekusi open ``t+1`` dipetakan ke regime bar ``t``,
  bukan bar entry, agar tidak memakai fitur close bar entry (future info).
- Forward return hanya untuk evaluasi statistik setelah event, bukan keputusan.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Sequence

import numpy as np
import pandas as pd

from core.config import ResearchConfig, Settings
from market_data.storage import dataset_hash
from research.cost_model import (
    CostAssumptions,
    assumptions_from_settings,
    decompose_trades,
)
from research.edge_statistics import (
    DEFAULT_ALPHA,
    DEFAULT_MIN_SAMPLES,
    DEFAULT_N_BOOT,
    DEFAULT_SEED,
    describe_values,
    multiple_comparisons,
    t_p_value,
    trade_statistics,
)
from research.forward_returns import attach_forward_returns, forward_return_table
from research.market_regime import (
    RegimeConfig,
    add_regime_columns,
    regime_summary,
)
from research.regime_features import FeatureConfig
from research.research_backtest import (
    RESEARCH_LABEL,
    ResearchBacktestEngine,
    benchmark_buy_and_hold,
)
from research.research_walk_forward import ensure_not_holdout
from strategies.registry import available_strategies, make_strategy

DEFAULT_STRATEGIES = (
    "trend_breakout",
    "ema_trend",
    "donchian_breakout",
    "momentum",
    "mean_reversion",
)

STATUS_SUPPORTED = "supported"
STATUS_NOT_SUPPORTED = "not_supported"
STATUS_INSUFFICIENT = "insufficient_evidence"


# --------------------------------------------------------------------------- #
# Definisi hipotesis (pre-registered)
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class HypothesisSpec:
    id: str
    title: str
    statement: str
    success_criteria: str
    strategy: str
    regime_scope: str
    benchmark: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "title": self.title,
            "statement": self.statement,
            "success_criteria": self.success_criteria,
            "strategy": self.strategy,
            "regime_scope": self.regime_scope,
            "benchmark": self.benchmark,
        }


HYPOTHESES: tuple[HypothesisSpec, ...] = (
    HypothesisSpec(
        id="H1_breakout_trending_high_vol",
        title="Breakout lebih baik pada trending high-vol",
        statement=(
            "Sinyal breakout memiliki expectancy net per trade yang lebih tinggi "
            "ketika entry terjadi pada regime trending_high_vol dibanding di luar "
            "regime tersebut."
        ),
        success_criteria=(
            "Didukung bila minimal 30 trade in-scope, expectancy net per trade "
            "in-scope > 0, rata-rata return per trade in-scope lebih tinggi daripada "
            "out-of-scope, dan perbedaan signifikan (p terkoreksi < 0.05, HAC). "
            "Selain itu: not_supported / insufficient_evidence."
        ),
        strategy="trend_breakout",
        regime_scope="trending_high_vol",
        benchmark="trade out-of-scope regime & buy-and-hold",
    ),
    HypothesisSpec(
        id="H2_momentum_persistent_direction",
        title="Momentum lebih kuat pada pasar terarah persisten",
        statement=(
            "Sinyal momentum memiliki expectancy net per trade lebih tinggi ketika "
            "entry terjadi pada regime trending dengan arah tren naik (pasar "
            "terarah persisten) dibanding di luar kondisi tersebut."
        ),
        success_criteria=(
            "Didukung bila minimal 30 trade in-scope, expectancy net per trade "
            "in-scope > 0, rata-rata return per trade in-scope lebih tinggi daripada "
            "out-of-scope, dan perbedaan signifikan (p terkoreksi < 0.05, HAC)."
        ),
        strategy="momentum",
        regime_scope="trending & trend_direction=up",
        benchmark="trade out-of-scope regime & buy-and-hold",
    ),
    HypothesisSpec(
        id="H3_mean_reversion_ranging",
        title="Mean reversion lebih baik pada ranging",
        statement=(
            "Sinyal mean reversion memiliki expectancy net per trade lebih tinggi "
            "ketika entry terjadi pada regime ranging (ADX rendah, tren lemah) "
            "dibanding di luar regime tersebut."
        ),
        success_criteria=(
            "Didukung bila minimal 30 trade in-scope, expectancy net per trade "
            "in-scope > 0, rata-rata return per trade in-scope lebih tinggi daripada "
            "out-of-scope, dan perbedaan signifikan (p terkoreksi < 0.05, HAC)."
        ),
        strategy="mean_reversion",
        regime_scope="ranging",
        benchmark="trade out-of-scope regime & buy-and-hold",
    ),
    HypothesisSpec(
        id="H4_longer_holding_cost",
        title="Holding lebih panjang menurunkan biaya & memperbaiki net expectancy",
        statement=(
            "Trade dengan holding lebih panjang memiliki net expectancy per trade "
            "lebih tinggi dan rasio biaya terhadap gross edge lebih rendah daripada "
            "trade dengan holding pendek (turnover per trade lebih rendah)."
        ),
        success_criteria=(
            "Didukung bila bucket holding terpanjang (tercile) memiliki rata-rata "
            "return net per trade lebih tinggi DAN cost-to-gross-edge lebih rendah "
            "daripada bucket terpendek, masing-masing minimal 30 trade, dengan "
            "perbedaan return signifikan (p terkoreksi < 0.05, HAC)."
        ),
        strategy="all",
        regime_scope="semua regime (bucket by bars_held)",
        benchmark="bucket holding terpendek",
    ),
    HypothesisSpec(
        id="H5_regime_transition_avoid",
        title="Transisi regime menandai sinyal yang sebaiknya dihindari",
        statement=(
            "Trade yang dibuka pada bar transisi regime memiliki expectancy net per "
            "trade lebih rendah daripada trade yang dibuka pada bar regime stabil "
            "yang valid."
        ),
        success_criteria=(
            "Didukung bila minimal 30 trade transisi, rata-rata return net per trade "
            "pada transisi lebih rendah daripada stabil, dan perbedaan signifikan "
            "(p terkoreksi < 0.05, HAC)."
        ),
        strategy="all",
        regime_scope="bar dengan perubahan label regime",
        benchmark="trade pada bar regime stabil",
    ),
)

HYPOTHESIS_BY_ID = {spec.id: spec for spec in HYPOTHESES}


# --------------------------------------------------------------------------- #
# Struktur hasil
# --------------------------------------------------------------------------- #
@dataclass
class HypothesisResult:
    spec: HypothesisSpec
    status: str
    success: bool | None
    sample: dict[str, Any]
    metrics: dict[str, Any]
    statistics: dict[str, Any]
    p_value: float | None
    p_value_adjusted: float | None
    explanation: str
    config: dict[str, Any] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
    label: str = RESEARCH_LABEL

    def to_dict(self) -> dict[str, Any]:
        return {
            "label": self.label,
            "id": self.spec.id,
            "title": self.spec.title,
            "statement": self.spec.statement,
            "success_criteria": self.spec.success_criteria,
            "strategy": self.spec.strategy,
            "regime_scope": self.spec.regime_scope,
            "benchmark": self.spec.benchmark,
            "status": self.status,
            "success": self.success,
            "p_value": self.p_value,
            "p_value_adjusted": self.p_value_adjusted,
            "sample": dict(self.sample),
            "metrics": dict(self.metrics),
            "statistics": dict(self.statistics),
            "explanation": self.explanation,
            "config": dict(self.config),
            "warnings": list(self.warnings),
        }


@dataclass
class RegimeResearchReport:
    timeframe: str
    bars: int
    start_ts: int
    end_ts: int
    regime: dict[str, Any]
    dataset: dict[str, Any]
    results: list[HypothesisResult]
    multiple_comparisons: dict[str, Any]
    config: dict[str, Any]
    warnings: list[str] = field(default_factory=list)
    label: str = RESEARCH_LABEL

    def to_dict(self) -> dict[str, Any]:
        return {
            "label": self.label,
            "timeframe": self.timeframe,
            "bars": self.bars,
            "start_ts": self.start_ts,
            "end_ts": self.end_ts,
            "regime": dict(self.regime),
            "dataset": dict(self.dataset),
            "results": [r.to_dict() for r in self.results],
            "multiple_comparisons": dict(self.multiple_comparisons),
            "config": dict(self.config),
            "warnings": list(self.warnings),
        }

    def summary(self) -> str:
        lines = [
            f"[{self.label}] REGIME RESEARCH timeframe={self.timeframe} "
            f"bars={self.bars}",
            "  Hipotesis | Status | p(adj) | Sampel in/out | Mean ret in/out%",
        ]
        for res in self.results:
            s = res.sample
            m = res.metrics
            if "n_in" in s and "n_out" in s:
                sample_txt = f"{s['n_in']}/{s['n_out']}"
            elif "bucket_sizes" in s:
                sample_txt = f"{s.get('n_total', 0)} {s['bucket_sizes']}"
            else:
                sample_txt = str(s.get("n_total", 0))
            mean_in = m.get("in_scope", {}).get("mean_return_pct")
            mean_out = m.get("out_scope", {}).get("mean_return_pct")
            if mean_in is None and "shortest_bucket" in m:
                mean_in = m["shortest_bucket"].get("mean_return_pct")
                mean_out = m["longest_bucket"].get("mean_return_pct")
            lines.append(
                f"  {res.spec.id:<34} | {res.status:<20} | "
                f"{_fmt(res.p_value_adjusted):>7} | "
                f"{sample_txt:>14} | "
                f"{_fmt(mean_in):>7}/{_fmt(mean_out):>7}"
            )
        if self.warnings:
            lines.append("  Warnings:")
            lines.extend(f"   - {w}" for w in self.warnings)
        return "\n".join(lines)


def _fmt(value: Any) -> str:
    if value is None:
        return "-"
    try:
        return f"{float(value):.4f}"
    except (TypeError, ValueError):
        return str(value)


# --------------------------------------------------------------------------- #
# Persiapan: trade + regime bar keputusan
# --------------------------------------------------------------------------- #
_DECISION_FLAGS = ("trending", "ranging", "high_vol", "low_vol", "regime_transition")


def add_transition_flags(labeled: pd.DataFrame) -> pd.DataFrame:
    """Tambah ``regime_transition`` & ``transition_state`` (causal, valid saja).

    Transisi = label regime berubah dibanding bar valid sebelumnya. Warm-up/gap
    tidak pernah dianggap transisi maupun stabil.
    """
    out = labeled.copy()
    labels = out["regime_label"].astype(str)
    valid = out["regime_valid"].astype(bool)
    prev_valid = valid.shift(1, fill_value=False).astype(bool)
    changed = labels.ne(labels.shift(1))
    transition = valid & prev_valid & changed
    out["regime_transition"] = transition.astype(bool)
    out["transition_state"] = np.where(
        transition.to_numpy(dtype=bool),
        "transition",
        np.where(valid.to_numpy(dtype=bool), "stable", "warmup"),
    )
    return out


def _attach_decision_regime(
    labeled: pd.DataFrame, trades: pd.DataFrame
) -> pd.DataFrame:
    """Petakan tiap trade ke regime bar keputusan ``t`` (= entry bar - 1)."""
    out = trades.copy()
    if len(out) == 0:
        out["decision_valid"] = pd.Series(dtype=bool)
        out["decision_regime"] = pd.Series(dtype=object)
        out["decision_regime_valid"] = pd.Series(dtype=bool)
        out["decision_trend_direction"] = pd.Series(dtype=object)
        for flag in _DECISION_FLAGS:
            out[f"decision_{flag}"] = pd.Series(dtype=bool)
        return out

    ts = labeled["timestamp"].to_numpy(dtype="int64")
    index_of = {int(t): i for i, t in enumerate(ts)}
    n = len(labeled)
    entry_ts = out["entry_ts"].to_numpy(dtype="int64")
    decision = np.array(
        [index_of.get(int(t), 0) - 1 for t in entry_ts], dtype="int64"
    )
    valid = decision >= 0
    idx = np.where(valid, decision, 0)

    def take(col: str, default: Any) -> np.ndarray:
        if col in labeled.columns:
            return labeled[col].to_numpy()
        return np.full(n, default, dtype=object)

    out["decision_valid"] = valid
    out["decision_regime"] = np.where(
        valid, take("regime_label", "warmup")[idx], "unknown"
    )
    out["decision_regime_valid"] = np.where(
        valid, take("regime_valid", False)[idx], False
    )
    for flag in _DECISION_FLAGS:
        out[f"decision_{flag}"] = np.where(valid, take(flag, False)[idx], False)
    out["decision_trend_direction"] = np.where(
        valid, take("trend_direction", "unknown")[idx], "unknown"
    )
    return out


@dataclass
class StrategyRegimeRun:
    strategy: str
    trades: pd.DataFrame
    metrics: dict[str, Any]
    buy_hold_pct: float
    config: dict[str, Any]


def prepare_strategy_run(
    settings: Settings,
    labeled: pd.DataFrame,
    strategy_name: str,
    *,
    timeframe: str,
    research_config: ResearchConfig | None = None,
    assumptions: CostAssumptions | None = None,
    n_boot: int = DEFAULT_N_BOOT,
    seed: int = DEFAULT_SEED,
    min_samples: int = DEFAULT_MIN_SAMPLES,
) -> StrategyRegimeRun:
    """Jalankan satu strategi riset & lampirkan regime bar keputusan + dekomposisi biaya."""
    engine = ResearchBacktestEngine(
        settings,
        strategy=make_strategy(strategy_name, settings.strategy),
        research_config=research_config,
        timeframe=timeframe,
    )
    result = engine.run(labeled)
    trades = _attach_decision_regime(labeled, result.trades)

    costs = assumptions or assumptions_from_settings(settings)
    if len(trades) and all(
        c in trades.columns
        for c in ("entry_price", "exit_price", "qty", "notional", "net_pnl", "fees_total")
    ):
        parts = decompose_trades(trades, costs)
        for col in (
            "true_gross_pnl_usdt",
            "fees_usdt",
            "slippage_usdt",
            "cost_total_usdt",
        ):
            trades[col] = parts[col].to_numpy()
    else:
        trades["true_gross_pnl_usdt"] = pd.Series(dtype="float64")
        trades["fees_usdt"] = pd.Series(dtype="float64")
        trades["slippage_usdt"] = pd.Series(dtype="float64")
        trades["cost_total_usdt"] = pd.Series(dtype="float64")

    bh = benchmark_buy_and_hold(labeled, settings, timeframe)
    config = {
        "strategy": strategy_name,
        "timeframe": timeframe,
        "fee_pct_per_side": float(settings.backtest.fee_pct),
        "slippage_pct_per_side": float(settings.backtest.slippage_pct),
        "initial_cash": float((research_config or settings.research).initial_cash),
        "sizing_mode": (research_config or settings.research).sizing_mode,
        "n_boot": n_boot,
        "seed": seed,
        "min_samples": min_samples,
    }
    return StrategyRegimeRun(
        strategy=strategy_name,
        trades=trades,
        metrics=dict(result.metrics),
        buy_hold_pct=float(bh.metrics["net_return_pct"]),
        config=config,
    )


# --------------------------------------------------------------------------- #
# Statistik per scope
# --------------------------------------------------------------------------- #
def _scope_summary(
    trades: pd.DataFrame,
    *,
    n_boot: int,
    seed: int,
    min_samples: int,
) -> dict[str, Any]:
    if trades is None or len(trades) == 0:
        return {
            "n_trades": 0,
            "win_rate_pct": None,
            "profit_factor_net": None,
            "expectancy_net_usdt": None,
            "expectancy_gross_usdt": None,
            "mean_return_pct": None,
            "median_return_pct": None,
            "ci_low_pct": None,
            "ci_high_pct": None,
            "hac_se_pct": None,
            "p_value": None,
            "evidence": "insufficient_evidence",
            "insufficient_evidence": True,
        }
    stats = trade_statistics(
        trades, n_boot=n_boot, seed=seed, min_samples=min_samples
    )
    ret = describe_values(
        trades["return_pct"].to_numpy(dtype="float64"),
        n_boot=n_boot,
        seed=seed,
        min_samples=min_samples,
    )
    return {
        "n_trades": int(len(trades)),
        "win_rate_pct": stats["win_rate_pct"],
        "profit_factor_net": stats["profit_factor_net"],
        "expectancy_net_usdt": stats["expectancy_net_usdt"],
        "expectancy_gross_usdt": stats["expectancy_gross_usdt"],
        "mean_return_pct": ret["mean"],
        "median_return_pct": ret["median"],
        "ci_low_pct": ret["ci_low"],
        "ci_high_pct": ret["ci_high"],
        "hac_se_pct": ret["hac_se"],
        "p_value": ret["p_value"],
        "effective_n": ret["effective_n"],
        "evidence": stats["evidence"],
        "insufficient_evidence": bool(stats["insufficient_evidence"]),
    }


def _difference(in_scope: dict[str, Any], out_scope: dict[str, Any]) -> dict[str, Any]:
    """Perbedaan rata-rata return per trade (in - out) via HAC SE dua sampel."""
    mean_in = in_scope.get("mean_return_pct")
    mean_out = out_scope.get("mean_return_pct")
    if mean_in is None or mean_out is None:
        return {"mean_diff_pct": None, "se": None, "t_stat": None, "p_value": None}
    diff = float(mean_in) - float(mean_out)
    se_in = in_scope.get("hac_se_pct")
    se_out = out_scope.get("hac_se_pct")
    if se_in is None or se_out is None:
        return {"mean_diff_pct": diff, "se": None, "t_stat": None, "p_value": None}
    se = float(np.sqrt(float(se_in) ** 2 + float(se_out) ** 2))
    if se <= 0.0:
        return {"mean_diff_pct": diff, "se": 0.0, "t_stat": None, "p_value": None}
    t_stat = diff / se
    return {
        "mean_diff_pct": diff,
        "se": se,
        "t_stat": t_stat,
        "p_value": t_p_value(t_stat),
    }


def _finalize_status(
    success_conditions: bool,
    insufficient: bool,
    p_adjusted: float | None,
    alpha: float,
) -> tuple[str, bool | None]:
    if insufficient:
        return STATUS_INSUFFICIENT, None
    if p_adjusted is None:
        return STATUS_NOT_SUPPORTED, False
    if success_conditions and p_adjusted < alpha:
        return STATUS_SUPPORTED, True
    return STATUS_NOT_SUPPORTED, False


def _regime_hypothesis(
    spec: HypothesisSpec,
    run: StrategyRegimeRun,
    *,
    in_mask: pd.Series,
    timeframe: str,
    config: dict[str, Any],
    n_boot: int,
    seed: int,
    min_samples: int,
    alpha: float,
) -> HypothesisResult:
    trades = run.trades
    valid = trades["decision_valid"].astype(bool) & trades[
        "decision_regime_valid"
    ].astype(bool)
    mask = in_mask.fillna(False).to_numpy(dtype=bool)
    in_trades = trades.loc[valid.to_numpy(dtype=bool) & mask]
    out_trades = trades.loc[valid.to_numpy(dtype=bool) & ~mask]

    in_scope = _scope_summary(
        in_trades, n_boot=n_boot, seed=seed, min_samples=min_samples
    )
    out_scope = _scope_summary(
        out_trades, n_boot=n_boot, seed=seed, min_samples=min_samples
    )
    diff = _difference(in_scope, out_scope)

    sufficient = in_scope["n_trades"] >= min_samples
    conditions = (
        sufficient
        and in_scope["mean_return_pct"] is not None
        and float(in_scope["mean_return_pct"]) > 0.0
        and out_scope["mean_return_pct"] is not None
        and float(in_scope["mean_return_pct"]) > float(out_scope["mean_return_pct"])
        and diff["p_value"] is not None
        and float(diff["p_value"]) < alpha
    )
    status, success = _finalize_status(
        conditions, not sufficient, diff["p_value"], alpha
    )

    explanation = (
        f"Sampel in-scope {in_scope['n_trades']} trade, out-of-scope "
        f"{out_scope['n_trades']} trade. Mean net return/trade in-scope "
        f"{_fmt(in_scope['mean_return_pct'])}% vs out-of-scope "
        f"{_fmt(out_scope['mean_return_pct'])}% (diff {_fmt(diff['mean_diff_pct'])} pp, "
        f"p={_fmt(diff['p_value'])}). Status sementara: {status}."
    )
    warnings: list[str] = []
    if not sufficient:
        warnings.append(
            f"Trade in-scope {in_scope['n_trades']} < min_samples {min_samples}."
        )

    return HypothesisResult(
        spec=spec,
        status=status,
        success=success,
        sample={
            "n_in": in_scope["n_trades"],
            "n_out": out_scope["n_trades"],
            "n_total": int(len(trades)),
        },
        metrics={
            "in_scope": in_scope,
            "out_scope": out_scope,
            "buy_hold_pct": run.buy_hold_pct,
            "strategy_metrics": {
                k: run.metrics.get(k)
                for k in (
                    "net_return_pct",
                    "gross_return_pct",
                    "num_trades",
                    "exposure_pct",
                    "turnover",
                )
            },
        },
        statistics={"difference": diff},
        p_value=diff["p_value"],
        p_value_adjusted=None,
        explanation=explanation,
        config={**config, "hypothesis": spec.id, "in_mask_rule": spec.regime_scope},
        warnings=warnings,
    )


def _bucket_by_rank(values: pd.Series, n_buckets: int) -> pd.Series:
    """Bucket seimbang berdasarkan peringkat (robust terhadap ties)."""
    n = len(values)
    if n_buckets < 2 or n == 0:
        return pd.Series(np.zeros(n, dtype="int64"), index=values.index)
    order = values.rank(method="first").to_numpy()
    buckets = np.floor((order - 1) * n_buckets / n).astype("int64")
    buckets = np.clip(buckets, 0, n_buckets - 1)
    return pd.Series(buckets, index=values.index)


def _holding_hypothesis(
    spec: HypothesisSpec,
    all_trades: pd.DataFrame,
    *,
    timeframe: str,
    config: dict[str, Any],
    n_boot: int,
    seed: int,
    min_samples: int,
    alpha: float,
    n_buckets: int = 3,
) -> HypothesisResult:
    trades = all_trades
    if len(trades) == 0:
        return HypothesisResult(
            spec=spec,
            status=STATUS_INSUFFICIENT,
            success=None,
            sample={"n_buckets": 0, "n_total": 0},
            metrics={},
            statistics={},
            p_value=None,
            p_value_adjusted=None,
            explanation="Tidak ada trade untuk dianalisis.",
            config={**config, "hypothesis": spec.id},
            warnings=["Tidak ada trade."],
        )

    work = trades.copy()
    work["holding_bucket"] = _bucket_by_rank(work["bars_held"], n_buckets)
    buckets: list[dict[str, Any]] = []
    for bucket in sorted(work["holding_bucket"].unique()):
        sub = work.loc[work["holding_bucket"] == bucket]
        summary = _scope_summary(
            sub, n_boot=n_boot, seed=seed, min_samples=min_samples
        )
        true_gross = float(sub["true_gross_pnl_usdt"].sum())
        cost = float(sub["cost_total_usdt"].sum())
        summary["bucket"] = int(bucket)
        summary["mean_bars_held"] = float(sub["bars_held"].mean())
        summary["min_bars_held"] = int(sub["bars_held"].min())
        summary["max_bars_held"] = int(sub["bars_held"].max())
        summary["true_gross_pnl_usdt"] = round(true_gross, 6)
        summary["cost_total_usdt"] = round(cost, 6)
        summary["cost_to_gross_edge"] = (
            round(cost / true_gross, 6) if true_gross > 0 else None
        )
        summary["net_expectancy_usdt"] = (
            round(float(sub["net_pnl"].mean()), 6) if len(sub) else None
        )
        buckets.append(summary)

    shortest = buckets[0] if buckets else {}
    longest = buckets[-1] if buckets else {}
    sufficient = (
        len(buckets) >= 2
        and shortest.get("n_trades", 0) >= min_samples
        and longest.get("n_trades", 0) >= min_samples
    )
    diff = _difference(longest, shortest)
    cost_lower = (
        shortest.get("cost_to_gross_edge") is not None
        and longest.get("cost_to_gross_edge") is not None
        and float(longest["cost_to_gross_edge"]) < float(shortest["cost_to_gross_edge"])
    )
    conditions = (
        sufficient
        and longest.get("mean_return_pct") is not None
        and shortest.get("mean_return_pct") is not None
        and float(longest["mean_return_pct"]) > float(shortest["mean_return_pct"])
        and cost_lower
        and diff["p_value"] is not None
        and float(diff["p_value"]) < alpha
    )
    status, success = _finalize_status(
        conditions, not sufficient, diff["p_value"], alpha
    )
    explanation = (
        f"Bucket holding terpendek (mean {shortest.get('mean_bars_held')} bar): "
        f"mean net return {_fmt(shortest.get('mean_return_pct'))}%, "
        f"cost/edge {_fmt(shortest.get('cost_to_gross_edge'))}. "
        f"Bucket terpanjang (mean {longest.get('mean_bars_held')} bar): "
        f"mean net return {_fmt(longest.get('mean_return_pct'))}%, "
        f"cost/edge {_fmt(longest.get('cost_to_gross_edge'))}. "
        f"Diff {_fmt(diff.get('mean_diff_pct'))} pp, p={_fmt(diff.get('p_value'))}. "
        f"Status sementara: {status}."
    )
    warnings: list[str] = []
    if not sufficient:
        warnings.append(
            "Bucket holding tidak memenuhi ukuran sampel minimum per bucket."
        )

    return HypothesisResult(
        spec=spec,
        status=status,
        success=success,
        sample={
            "n_buckets": len(buckets),
            "n_total": int(len(trades)),
            "bucket_sizes": [b["n_trades"] for b in buckets],
        },
        metrics={
            "buckets": buckets,
            "shortest_bucket": shortest,
            "longest_bucket": longest,
        },
        statistics={"difference": diff},
        p_value=diff["p_value"],
        p_value_adjusted=None,
        explanation=explanation,
        config={**config, "hypothesis": spec.id, "n_buckets": n_buckets},
        warnings=warnings,
    )


def _transition_hypothesis(
    spec: HypothesisSpec,
    all_trades: pd.DataFrame,
    *,
    forward_rows: list[dict[str, Any]],
    timeframe: str,
    config: dict[str, Any],
    n_boot: int,
    seed: int,
    min_samples: int,
    alpha: float,
) -> HypothesisResult:
    trades = all_trades
    valid = trades["decision_valid"].astype(bool) & trades[
        "decision_regime_valid"
    ].astype(bool)
    base = trades.loc[valid]
    is_transition = base["decision_regime_transition"].astype(bool)
    trans = base.loc[is_transition]
    stable = base.loc[~is_transition]

    trans_stats = _scope_summary(
        trans, n_boot=n_boot, seed=seed, min_samples=min_samples
    )
    stable_stats = _scope_summary(
        stable, n_boot=n_boot, seed=seed, min_samples=min_samples
    )
    diff = _difference(trans_stats, stable_stats)

    sufficient = trans_stats["n_trades"] >= min_samples
    conditions = (
        sufficient
        and trans_stats["mean_return_pct"] is not None
        and stable_stats["mean_return_pct"] is not None
        and float(trans_stats["mean_return_pct"]) < float(stable_stats["mean_return_pct"])
        and diff["p_value"] is not None
        and float(diff["p_value"]) < alpha
    )
    status, success = _finalize_status(
        conditions, not sufficient, diff["p_value"], alpha
    )
    explanation = (
        f"Trade pada bar transisi {trans_stats['n_trades']}, stabil "
        f"{stable_stats['n_trades']}. Mean net return/trade transisi "
        f"{_fmt(trans_stats['mean_return_pct'])}% vs stabil "
        f"{_fmt(stable_stats['mean_return_pct'])}% (diff "
        f"{_fmt(diff.get('mean_diff_pct'))} pp, p={_fmt(diff.get('p_value'))}). "
        f"Status sementara: {status}."
    )
    warnings: list[str] = []
    if not sufficient:
        warnings.append(
            f"Trade transisi {trans_stats['n_trades']} < min_samples {min_samples}."
        )

    return HypothesisResult(
        spec=spec,
        status=status,
        success=success,
        sample={
            "n_in": trans_stats["n_trades"],
            "n_out": stable_stats["n_trades"],
            "n_total": int(len(trades)),
        },
        metrics={
            "transition": trans_stats,
            "stable": stable_stats,
            "forward_return_by_state": forward_rows,
        },
        statistics={"difference": diff},
        p_value=diff["p_value"],
        p_value_adjusted=None,
        explanation=explanation,
        config={**config, "hypothesis": spec.id},
        warnings=warnings,
    )


# --------------------------------------------------------------------------- #
# Orkestrasi
# --------------------------------------------------------------------------- #
def _resolve_names(names: Sequence[str] | None) -> list[str]:
    available = available_strategies()
    resolved = [str(n).strip() for n in (names or DEFAULT_STRATEGIES) if str(n).strip()]
    unknown = [n for n in resolved if n not in available]
    if unknown:
        raise ValueError(f"Strategi tidak dikenal: {unknown}")
    return resolved


def run_regime_research(
    settings: Settings,
    dev_df: pd.DataFrame,
    strategy_names: Sequence[str] | None = None,
    timeframe: str | None = None,
    *,
    research_config: ResearchConfig | None = None,
    feature_config: FeatureConfig | None = None,
    regime_config: RegimeConfig | None = None,
    n_boot: int = DEFAULT_N_BOOT,
    alpha: float = DEFAULT_ALPHA,
    seed: int = DEFAULT_SEED,
    min_samples: int = DEFAULT_MIN_SAMPLES,
    ledger_path: str | Path | None = None,
    holding_buckets: int = 3,
) -> RegimeResearchReport:
    """Jalankan lima hipotesis regime pada development data (RESEARCH ONLY)."""
    timeframe = timeframe or settings.market.timeframe
    ensure_not_holdout(dev_df, ledger_path)
    if settings.runtime.live_trading_enabled:
        raise ValueError("Regime research tidak boleh dijalankan dengan live trading aktif")

    names = _resolve_names(strategy_names)

    labeled = add_regime_columns(
        dev_df,
        settings.strategy,
        timeframe=timeframe,
        features=feature_config,
        regime=regime_config,
    )
    labeled = add_transition_flags(labeled)

    assumptions = assumptions_from_settings(settings)
    base_config = {
        "timeframe": timeframe,
        "fee_pct_per_side": assumptions.fee_pct,
        "slippage_pct_per_side": assumptions.slippage_pct,
        "round_trip_pct": assumptions.round_trip_pct,
        "initial_cash": float((research_config or settings.research).initial_cash),
        "sizing_mode": (research_config or settings.research).sizing_mode,
        "n_boot": n_boot,
        "alpha": alpha,
        "seed": seed,
        "min_samples": min_samples,
    }

    runs: dict[str, StrategyRegimeRun] = {
        name: prepare_strategy_run(
            settings,
            labeled,
            name,
            timeframe=timeframe,
            research_config=research_config,
            assumptions=assumptions,
            n_boot=n_boot,
            seed=seed,
            min_samples=min_samples,
        )
        for name in names
    }

    results: list[HypothesisResult] = []
    warnings: list[str] = [
        "RESEARCH ONLY: hasil tidak valid untuk klaim keamanan atau profit live.",
        "Final holdout Tahap 4 tidak dipakai (guard hash ledger).",
        "Hipotesis & success criteria didefinisikan sebelum eksperimen; koreksi "
        "multiple testing Benjamini-Hochberg diterapkan pada p-value.",
    ]

    # H1: breakout di trending_high_vol
    spec = HYPOTHESIS_BY_ID["H1_breakout_trending_high_vol"]
    run = runs.get(spec.strategy)
    if run is None:
        warnings.append(f"H1 dilewati: strategi '{spec.strategy}' tidak dijalankan.")
    else:
        mask = run.trades["decision_trending"].astype(bool) & run.trades[
            "decision_high_vol"
        ].astype(bool)
        results.append(
            _regime_hypothesis(
                spec, run, in_mask=mask, timeframe=timeframe, config=base_config,
                n_boot=n_boot, seed=seed, min_samples=min_samples, alpha=alpha,
            )
        )

    # H2: momentum pada trending & arah naik
    spec = HYPOTHESIS_BY_ID["H2_momentum_persistent_direction"]
    run = runs.get(spec.strategy)
    if run is None:
        warnings.append(f"H2 dilewati: strategi '{spec.strategy}' tidak dijalankan.")
    else:
        mask = run.trades["decision_trending"].astype(bool) & (
            run.trades["decision_trend_direction"].astype(str) == "up"
        )
        results.append(
            _regime_hypothesis(
                spec, run, in_mask=mask, timeframe=timeframe, config=base_config,
                n_boot=n_boot, seed=seed, min_samples=min_samples, alpha=alpha,
            )
        )

    # H3: mean reversion pada ranging
    spec = HYPOTHESIS_BY_ID["H3_mean_reversion_ranging"]
    run = runs.get(spec.strategy)
    if run is None:
        warnings.append(f"H3 dilewati: strategi '{spec.strategy}' tidak dijalankan.")
    else:
        mask = run.trades["decision_ranging"].astype(bool)
        results.append(
            _regime_hypothesis(
                spec, run, in_mask=mask, timeframe=timeframe, config=base_config,
                n_boot=n_boot, seed=seed, min_samples=min_samples, alpha=alpha,
            )
        )

    # H4: holding lebih panjang (agregat semua strategi)
    spec = HYPOTHESIS_BY_ID["H4_longer_holding_cost"]
    pooled = pd.concat(
        [r.trades for r in runs.values() if len(r.trades)], ignore_index=True
    ) if runs else pd.DataFrame()
    if len(pooled):
        pooled = pooled.loc[
            pooled["decision_valid"].astype(bool)
        ].reset_index(drop=True)
    results.append(
        _holding_hypothesis(
            spec, pooled, timeframe=timeframe, config=base_config,
            n_boot=n_boot, seed=seed, min_samples=min_samples, alpha=alpha,
            n_buckets=holding_buckets,
        )
    )

    # H5: transisi regime
    spec = HYPOTHESIS_BY_ID["H5_regime_transition_avoid"]
    forward_rows: list[dict[str, Any]] = []
    if len(labeled):
        try:
            forward_rows = forward_return_table(
                labeled,
                horizons=(6, 24),
                group_cols=("transition_state",),
                n_boot=n_boot,
                alpha=alpha,
                seed=seed,
                min_samples=min_samples,
            )
        except Exception as exc:  # pragma: no cover - diagnostic context only
            warnings.append(f"Forward-return transisi dilewati: {exc}")
    results.append(
        _transition_hypothesis(
            spec, pooled, forward_rows=forward_rows, timeframe=timeframe,
            config=base_config, n_boot=n_boot, seed=seed,
            min_samples=min_samples, alpha=alpha,
        )
    )

    # Koreksi multiple comparisons atas lima hipotesis (yang punya p-value).
    pvalues = {
        res.spec.id: float(res.p_value)
        for res in results
        if res.p_value is not None and np.isfinite(res.p_value)
    }
    correction = multiple_comparisons(pvalues, method="bh", alpha=alpha)
    adjusted = correction["adjusted"]
    for res in results:
        res.p_value_adjusted = adjusted.get(res.spec.id)
        conditions = _conditions_met(res)
        insufficient = res.status == STATUS_INSUFFICIENT
        status, success = _finalize_status(
            conditions, insufficient, res.p_value_adjusted, alpha
        )
        res.status = status
        res.success = success
        if status != STATUS_SUPPORTED and res.p_value_adjusted is not None:
            res.explanation = (
                res.explanation.rstrip(".")
                + f". Setelah koreksi BH, p={_fmt(res.p_value_adjusted)}; status: {status}."
            )

    dataset_info = {
        "bars": int(len(dev_df)),
        "start_ts": int(dev_df["timestamp"].iloc[0]) if len(dev_df) else 0,
        "end_ts": int(dev_df["timestamp"].iloc[-1]) if len(dev_df) else 0,
        "sha256": dataset_hash(dev_df) if len(dev_df) else None,
        "timeframe": timeframe,
    }
    regime_info = regime_summary(labeled)

    return RegimeResearchReport(
        timeframe=timeframe,
        bars=int(len(dev_df)),
        start_ts=dataset_info["start_ts"],
        end_ts=dataset_info["end_ts"],
        regime=regime_info,
        dataset=dataset_info,
        results=results,
        multiple_comparisons=correction,
        config={**base_config, "strategies": names, "holding_buckets": holding_buckets},
        warnings=warnings,
    )


def _conditions_met(result: HypothesisResult) -> bool:
    """Rekonstruksi kondisi sukses (tanpa p) dari metrics yang tersimpan."""
    spec_id = result.spec.id
    metrics = result.metrics
    if spec_id in {
        "H1_breakout_trending_high_vol",
        "H2_momentum_persistent_direction",
        "H3_mean_reversion_ranging",
    }:
        in_scope = metrics.get("in_scope", {})
        out_scope = metrics.get("out_scope", {})
        if in_scope.get("n_trades", 0) < (result.config.get("min_samples") or 30):
            return False
        mi = in_scope.get("mean_return_pct")
        mo = out_scope.get("mean_return_pct")
        return mi is not None and mo is not None and float(mi) > 0 and float(mi) > float(mo)
    if spec_id == "H4_longer_holding_cost":
        short = metrics.get("shortest_bucket", {})
        long = metrics.get("longest_bucket", {})
        if short.get("n_trades", 0) < (result.config.get("min_samples") or 30):
            return False
        if long.get("n_trades", 0) < (result.config.get("min_samples") or 30):
            return False
        ms, ml = short.get("mean_return_pct"), long.get("mean_return_pct")
        cs, cl = short.get("cost_to_gross_edge"), long.get("cost_to_gross_edge")
        return (
            ms is not None
            and ml is not None
            and cs is not None
            and cl is not None
            and float(ml) > float(ms)
            and float(cl) < float(cs)
        )
    if spec_id == "H5_regime_transition_avoid":
        trans = metrics.get("transition", {})
        stable = metrics.get("stable", {})
        if trans.get("n_trades", 0) < (result.config.get("min_samples") or 30):
            return False
        mt = trans.get("mean_return_pct")
        ms = stable.get("mean_return_pct")
        return mt is not None and ms is not None and float(mt) < float(ms)
    return False
