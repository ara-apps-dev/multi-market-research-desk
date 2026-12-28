"""Statistik edge & inferensi (RESEARCH ONLY — NOT VALIDATED FOR LIVE TRADING).

Tujuan: membedakan tiga hal yang sering dicampur dalam laporan backtest:
1. expectancy observasi positif (mean return > 0),
2. signifikan secara statistik (CI/uji t dengan HAC/Newey-West),
3. tervalidasi out-of-sample (lihat :mod:`research.walk_forward`).

Observasi forward return saling overlap pada horizon > 1 bar, sehingga standard
error naif akan terlalu kecil. Modul ini menyediakan:
- HAC/Newey-West standard error (Bartlett kernel),
- effective sample size berbasis autokorelasi,
- moving-block bootstrap CI,
- koreksi multiple comparisons (Bonferroni & Benjamini-Hochberg),
- klasifikasi bukti eksplisit ``insufficient_evidence`` bila sampel terlalu kecil.

Semua fungsi deterministik untuk seed yang sama dan tidak memakai data masa
depan; input adalah deret observasi yang sudah dibentuk pemanggil.
"""

from __future__ import annotations

from statistics import NormalDist
from typing import Any, Iterable, Mapping

import numpy as np
import pandas as pd

DEFAULT_SEED = 7
DEFAULT_N_BOOT = 1000
DEFAULT_MIN_SAMPLES = 30
DEFAULT_MIN_EFFECTIVE = 30
DEFAULT_ALPHA = 0.05

_NORMAL = NormalDist()

EVIDENCE_INSUFFICIENT = "insufficient_evidence"
EVIDENCE_NEGATIVE = "negative_or_zero"
EVIDENCE_POSITIVE_WEAK = "positive_not_significant"
EVIDENCE_POSITIVE_IN_SAMPLE = "positive_significant_in_sample"
EVIDENCE_POSITIVE_OOS = "positive_significant_oos"


def _finite(values: Iterable[float]) -> np.ndarray:
    arr = np.asarray(list(values), dtype="float64")
    return arr[np.isfinite(arr)]


def _safe(value: Any, digits: int = 6) -> float | None:
    if value is None:
        return None
    try:
        out = float(value)
    except (TypeError, ValueError):
        return None
    if not np.isfinite(out):
        return None
    return round(out, digits)


def bartlett_max_lag(n: int) -> int:
    """Aturan Newey-West (1994) untuk panjang lag HAC."""
    if n < 2:
        return 0
    return int(np.floor(4.0 * (n / 100.0) ** (2.0 / 9.0)))


def autocorrelation(x: np.ndarray, lag: int) -> float | None:
    if lag <= 0 or len(x) <= lag:
        return None
    a = x[:-lag] - x.mean()
    b = x[lag:] - x.mean()
    denom = float(np.dot(x - x.mean(), x - x.mean()))
    if denom <= 0.0:
        return None
    return round(float(np.dot(a, b) / denom), 6)


def newey_west_se(values: Iterable[float], max_lag: int | None = None) -> float | None:
    """HAC/Newey-West standard error untuk rata-rata deret (Bartlett kernel)."""
    x = _finite(values)
    n = len(x)
    if n < 2:
        return None
    if max_lag is None:
        max_lag = bartlett_max_lag(n)
    max_lag = int(min(max(0, max_lag), n - 1))

    demeaned = x - x.mean()
    gamma0 = float(np.dot(demeaned, demeaned) / n)
    var = gamma0
    for k in range(1, max_lag + 1):
        gamma = float(np.dot(demeaned[k:], demeaned[:-k]) / n)
        weight = 1.0 - k / (max_lag + 1.0)
        var += 2.0 * weight * gamma
    var = max(var, 0.0)
    return _safe(np.sqrt(var / n))


def effective_sample_size(
    values: Iterable[float], max_lag: int | None = None
) -> float | None:
    """n_eff = n / (1 + 2*sum_k (1-k/(L+1)) * rho_k), dibatasi [1, n]."""
    x = _finite(values)
    n = len(x)
    if n < 3:
        return _safe(n)
    if max_lag is None:
        max_lag = bartlett_max_lag(n)
    max_lag = int(min(max(0, max_lag), n - 2))
    rho_sum = 0.0
    for k in range(1, max_lag + 1):
        rho = autocorrelation(x, k)
        if rho is None:
            break
        rho_sum += (1.0 - k / (max_lag + 1.0)) * rho
    factor = max(1.0, 1.0 + 2.0 * rho_sum)
    return _safe(min(float(n), n / factor))


def t_p_value(t_stat: float | None) -> float | None:
    """p-value dua sisi dengan aproksimasi normal (n besar)."""
    if t_stat is None or not np.isfinite(t_stat):
        return None
    return _safe(2.0 * (1.0 - _NORMAL.cdf(abs(float(t_stat)))))


def bootstrap_mean_ci(
    values: Iterable[float],
    block_size: int = 1,
    n_boot: int = DEFAULT_N_BOOT,
    alpha: float = DEFAULT_ALPHA,
    seed: int = DEFAULT_SEED,
) -> tuple[float | None, float | None]:
    """Moving-block bootstrap CI untuk rata-rata (block_size=1 → IID bootstrap)."""
    x = _finite(values)
    n = len(x)
    if n < 2:
        return None, None
    block = int(max(1, min(block_size, n)))
    n_blocks = int(np.ceil(n / block))
    cells = n_blocks * block
    max_cells = 5_000_000
    boots = int(max(200, min(n_boot, max_cells // max(1, cells))))

    rng = np.random.default_rng(seed)
    starts = rng.integers(0, n - block + 1, size=(boots, n_blocks))
    offsets = np.arange(block)
    index = (starts[:, :, None] + offsets).reshape(boots, -1)[:, :n]
    means = x[index].mean(axis=1)
    lo, hi = np.percentile(means, [100.0 * alpha / 2.0, 100.0 * (1.0 - alpha / 2.0)])
    return _safe(lo), _safe(hi)


def profit_factor(values: Iterable[float]) -> float | None:
    x = _finite(values)
    if len(x) == 0:
        return None
    gains = float(x[x > 0].sum())
    losses = float(-x[x < 0].sum())
    if losses <= 0.0:
        return None
    return _safe(gains / losses)


def describe_values(
    values: Iterable[float],
    *,
    block_size: int = 1,
    n_boot: int = DEFAULT_N_BOOT,
    alpha: float = DEFAULT_ALPHA,
    seed: int = DEFAULT_SEED,
    min_samples: int = DEFAULT_MIN_SAMPLES,
    min_effective: int = DEFAULT_MIN_EFFECTIVE,
    max_lag: int | None = None,
) -> dict[str, Any]:
    """Ringkasan distribusi + inferensi HAC + bootstrap CI + klasifikasi bukti."""
    x = _finite(values)
    n = len(x)
    if n == 0:
        return {
            "n": 0,
            "mean": None,
            "median": None,
            "std": None,
            "skew": None,
            "kurtosis": None,
            "pct_positive": None,
            "pct_negative": None,
            "percentiles": {},
            "ci_low": None,
            "ci_high": None,
            "hac_se": None,
            "t_stat": None,
            "p_value": None,
            "effective_n": 0.0,
            "insufficient_evidence": True,
            "evidence": EVIDENCE_INSUFFICIENT,
        }

    mean = float(x.mean())
    std = float(x.std(ddof=1)) if n > 1 else 0.0
    se = newey_west_se(x, max_lag=max_lag)
    t_stat = _safe(mean / se) if se not in (None, 0.0) else None
    p_value = t_p_value(t_stat)
    eff_n = effective_sample_size(x, max_lag=max_lag) or float(n)
    lo, hi = bootstrap_mean_ci(
        x, block_size=block_size, n_boot=n_boot, alpha=alpha, seed=seed
    )
    series = pd.Series(x)
    percentiles = {
        f"p{int(q)}": _safe(np.percentile(x, q)) for q in (5, 25, 50, 75, 95)
    }
    evidence = evidence_class(
        mean=mean,
        p_value=p_value,
        n=n,
        effective_n=eff_n,
        alpha=alpha,
        min_samples=min_samples,
        min_effective=min_effective,
    )
    return {
        "n": int(n),
        "mean": _safe(mean),
        "median": _safe(np.median(x)),
        "std": _safe(std),
        "skew": _safe(series.skew()) if n > 2 else None,
        "kurtosis": _safe(series.kurt()) if n > 3 else None,
        "pct_positive": _safe(100.0 * float(np.mean(x > 0))),
        "pct_negative": _safe(100.0 * float(np.mean(x < 0))),
        "percentiles": percentiles,
        "ci_low": lo,
        "ci_high": hi,
        "hac_se": se,
        "t_stat": t_stat,
        "p_value": p_value,
        "effective_n": _safe(eff_n),
        "insufficient_evidence": bool(
            n < min_samples or eff_n < min_effective or p_value is None
        ),
        "evidence": evidence,
    }


def evidence_class(
    mean: float | None,
    p_value: float | None,
    n: int,
    effective_n: float,
    *,
    alpha: float = DEFAULT_ALPHA,
    min_samples: int = DEFAULT_MIN_SAMPLES,
    min_effective: int = DEFAULT_MIN_EFFECTIVE,
    oos_validated: bool = False,
) -> str:
    """Klasifikasi bukti eksplisit; tidak pernah menyimpulkan profitabilitas OOS."""
    if mean is None or p_value is None or n < min_samples or effective_n < min_effective:
        return EVIDENCE_INSUFFICIENT
    if mean <= 0.0:
        return EVIDENCE_NEGATIVE
    if p_value >= alpha:
        return EVIDENCE_POSITIVE_WEAK
    if oos_validated:
        return EVIDENCE_POSITIVE_OOS
    return EVIDENCE_POSITIVE_IN_SAMPLE


def trade_statistics(
    trades: pd.DataFrame,
    *,
    pnl_col: str = "net_pnl",
    return_col: str = "return_pct",
    gross_col: str | None = "gross_pnl",
    block_size: int = 1,
    n_boot: int = DEFAULT_N_BOOT,
    seed: int = DEFAULT_SEED,
    min_samples: int = DEFAULT_MIN_SAMPLES,
    min_effective: int = DEFAULT_MIN_EFFECTIVE,
) -> dict[str, Any]:
    """Statistik expectancy per trade (net) plus pembanding gross.

    Win rate dilaporkan tetapi bukan dasar kesimpulan; keputusan memakai
    expectancy net dan signifikansinya.
    """
    if trades is None or len(trades) == 0:
        return {
            "n_trades": 0,
            "win_rate_pct": None,
            "profit_factor_net": None,
            "profit_factor_gross": None,
            "expectancy_net_usdt": None,
            "expectancy_gross_usdt": None,
            "avg_return_pct": None,
            "empty": True,
            "insufficient_evidence": True,
            "evidence": EVIDENCE_INSUFFICIENT,
            "distribution_net_pnl": describe_values([]),
        }

    if pnl_col not in trades.columns:
        raise KeyError(f"kolom '{pnl_col}' tidak ada pada trades")
    net = trades[pnl_col].to_numpy(dtype="float64")
    stats = describe_values(
        net,
        block_size=block_size,
        n_boot=n_boot,
        seed=seed,
        min_samples=min_samples,
        min_effective=min_effective,
    )
    out: dict[str, Any] = {
        "n_trades": int(len(trades)),
        "win_rate_pct": _safe(100.0 * float(np.mean(net[np.isfinite(net)] > 0)))
        if np.isfinite(net).any()
        else None,
        "profit_factor_net": profit_factor(net),
        "profit_factor_gross": profit_factor(trades[gross_col])
        if gross_col and gross_col in trades.columns
        else None,
        "expectancy_net_usdt": stats["mean"],
        "expectancy_gross_usdt": _safe(trades[gross_col].mean())
        if gross_col and gross_col in trades.columns
        else None,
        "avg_return_pct": _safe(trades[return_col].mean())
        if return_col in trades.columns
        else None,
        "empty": False,
        "insufficient_evidence": stats["insufficient_evidence"],
        "evidence": stats["evidence"],
        "distribution_net_pnl": stats,
    }
    return out


def bonferroni(pvalues: Mapping[str, float]) -> dict[str, float]:
    m = len(pvalues)
    return {k: _safe(min(1.0, float(v) * m)) for k, v in pvalues.items()}


def benjamini_hochberg(pvalues: Mapping[str, float]) -> dict[str, float]:
    items = sorted(
        ((k, float(v)) for k, v in pvalues.items() if np.isfinite(v)),
        key=lambda kv: kv[1],
    )
    m = len(items)
    adjusted: dict[str, float] = {}
    running = 1.0
    for rank in range(m, 0, -1):
        key, p = items[rank - 1]
        running = min(running, p * m / rank)
        adjusted[key] = _safe(min(1.0, running))
    return adjusted


def multiple_comparisons(
    pvalues: Mapping[str, float],
    method: str = "bh",
    alpha: float = DEFAULT_ALPHA,
) -> dict[str, Any]:
    """Koreksi multiple hypothesis testing; kembalikan p asli & p terkoreksi."""
    clean = {k: float(v) for k, v in pvalues.items() if v is not None and np.isfinite(v)}
    if method not in ("bh", "bonferroni"):
        raise ValueError(f"method tidak dikenal: {method!r} (pilihan: 'bh', 'bonferroni')")
    adjusted = benjamini_hochberg(clean) if method == "bh" else bonferroni(clean)
    return {
        "method": method,
        "alpha": alpha,
        "n_tests": len(clean),
        "raw": {k: _safe(v) for k, v in clean.items()},
        "adjusted": adjusted,
        "rejected": {k: bool(v is not None and v < alpha) for k, v in adjusted.items()},
    }
