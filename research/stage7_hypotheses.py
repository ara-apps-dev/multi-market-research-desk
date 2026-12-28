"""Hipotesis pasar Tahap 7 + uji statistik (RESEARCH ONLY — NOT VALIDATED FOR LIVE TRADING).

Modul ini mengimplementasikan tiga hipotesis yang sudah dibekukan pada
``data/stage7_hypothesis_design.md``:

- ``H7-1`` intraday session drift (kalender UTC, return 8 jam per sesi),
- ``H7-2`` overreaction reversal setelah pergerakan 24 jam ekstrem,
- ``H7-3`` distorsi likuiditas akhir pekan dan reversion hari Senin.

Prinsip:
1. Tidak ada look-ahead: sinyal hanya memakai bar ``<= t``; evaluasi forward
   return boleh memakai bar masa depan karena hanya untuk pengukuran.
2. Tidak ada optimasi parameter: seluruh ambang beku dan di-hash
   (``spec_sha256``) sebelum eksperimen.
3. Inferensi menghormati overlap: HAC/Newey-West dengan
   ``max_lag = max(bartlett_max_lag(n), horizon)`` dan moving-block bootstrap
   dengan ``block_size = horizon`` (perbaikan M1 audit Tahap 6).
4. Koreksi multiple testing dilakukan lintas tiga uji primer (BH, alpha 0,05).
5. Tidak ada klaim profitabilitas in-sample: status dev maksimum adalah
   ``EXPLORATORY_ONLY``.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from statistics import NormalDist
from typing import Any, Iterable, Mapping, Sequence

import numpy as np
import pandas as pd

from research.edge_statistics import (
    DEFAULT_ALPHA,
    DEFAULT_N_BOOT,
    DEFAULT_SEED,
    bartlett_max_lag,
    describe_values,
    multiple_comparisons,
    t_p_value,
)
from research.forward_returns import chronological_segments

STAGE7_LABEL = "RESEARCH ONLY"

# Status yang diizinkan oleh spesifikasi Tahap 7.
STATUS_NOT_SUPPORTED = "NOT_SUPPORTED"
STATUS_INSUFFICIENT_EVIDENCE = "INSUFFICIENT_EVIDENCE"
STATUS_EXPLORATORY_ONLY = "EXPLORATORY_ONLY"
STATUS_CONFIRMED_PREDICTIVE_VALUE = "CONFIRMED_PREDICTIVE_VALUE"
STATUS_POTENTIAL_GROSS_EDGE = "POTENTIAL_GROSS_EDGE"
STATUS_POTENTIAL_NET_EDGE = "POTENTIAL_NET_EDGE"
STATUS_NOT_VALIDATED_FOR_LIVE = "NOT_VALIDATED_FOR_LIVE"

ALLOWED_STATUSES = (
    STATUS_NOT_SUPPORTED,
    STATUS_INSUFFICIENT_EVIDENCE,
    STATUS_EXPLORATORY_ONLY,
    STATUS_CONFIRMED_PREDICTIVE_VALUE,
    STATUS_POTENTIAL_GROSS_EDGE,
    STATUS_POTENTIAL_NET_EDGE,
    STATUS_NOT_VALIDATED_FOR_LIVE,
)

# Sesi UTC (jam awal, jam akhir inklusif) — 8 bar per sesi pada timeframe 1h.
DEFAULT_SESSIONS: dict[str, tuple[int, int]] = {
    "asia": (0, 7),
    "europe": (8, 15),
    "us": (16, 23),
}
SESSION_HORIZON_BARS = 8

DEFAULT_QUANTILE_WINDOW = 720
DEFAULT_LOOKBACK_BARS = 24
DEFAULT_EVENT_GAP_BARS = 24
DEFAULT_EVENT_HORIZON_BARS = 72

DEFAULT_WEEKEND_MIN_WEEKS = 150
DEFAULT_EVENT_MIN_PER_TAIL = 200
DEFAULT_SESSION_MIN_DAYS = 1000

COST_MULTIPLIERS = (1.0, 1.5, 2.0, 3.0)

_NORMAL = NormalDist()


# --------------------------------------------------------------------------- #
# Freeze: spesifikasi & hash kanonik
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class HypothesisSpec:
    """Spesifikasi hipotesis yang dibekukan sebelum eksperimen."""

    id: str
    version: int
    title: str
    null: str
    alternative: str
    expected_sign: int  # +1 efek positif diharapkan, -1 negatif
    horizon_bars: int
    min_samples: int
    params: dict[str, Any] = field(default_factory=dict)
    costs: dict[str, float] = field(default_factory=dict)
    acceptance: str = ""
    rejection: str = ""

    def payload(self) -> dict[str, Any]:
        """Seluruh parameter beku yang masuk ke ``spec_sha256``."""
        return {
            "id": self.id,
            "version": int(self.version),
            "null": self.null,
            "alternative": self.alternative,
            "expected_sign": int(self.expected_sign),
            "horizon_bars": int(self.horizon_bars),
            "min_samples": int(self.min_samples),
            "params": self.params,
            "costs": self.costs,
            "acceptance": self.acceptance,
            "rejection": self.rejection,
        }

    def spec_sha256(self) -> str:
        return sha256_of(self.payload())


def canonical_json(obj: Any) -> str:
    """JSON kanonik: kunci terurut, tanpa spasi, float dinormalisasi."""
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), default=str)


def sha256_of(obj: Any) -> str:
    return hashlib.sha256(canonical_json(obj).encode("utf-8")).hexdigest()


def default_hypotheses(
    costs: Mapping[str, float] | None = None,
    *,
    session_min_days: int = DEFAULT_SESSION_MIN_DAYS,
    event_min_per_tail: int = DEFAULT_EVENT_MIN_PER_TAIL,
    weekend_min_weeks: int = DEFAULT_WEEKEND_MIN_WEEKS,
) -> list[HypothesisSpec]:
    """Tiga hipotesis primer dengan ambang beku (default sesuai desain)."""
    cost_map = {
        "fee_pct": float((costs or {}).get("fee_pct", 0.001)),
        "slippage_pct": float((costs or {}).get("slippage_pct", 0.0005)),
    }
    return [
        HypothesisSpec(
            id="H7-1",
            version=1,
            title="Intraday session drift (time-of-day risk premium)",
            null="mu_asia - (mu_europe + mu_us)/2 <= 0",
            alternative="mu_asia - (mu_europe + mu_us)/2 > 0",
            expected_sign=+1,
            horizon_bars=SESSION_HORIZON_BARS,
            min_samples=int(session_min_days),
            params={
                "sessions_utc": {k: list(v) for k, v in DEFAULT_SESSIONS.items()},
                "horizon_bars": SESSION_HORIZON_BARS,
                "observation_unit": "one_return_per_session_per_day",
                "entry": "open_first_bar_of_session",
                "exit": "close_last_bar_of_session",
                "min_samples": int(session_min_days),
            },
            costs=cost_map,
            acceptance=(
                "contrast asia-(eu+us)/2 > 0; p_adj < 0.05; CI low > 0; "
                "konsisten >= 3/5 segmen kronologis; net > 0 setelah 0.30% round trip"
            ),
            rejection=(
                "arah salah atau p_adj >= 0.05 atau < 3/5 segmen; "
                "efek teramati < MDE dilaporkan INSUFFICIENT_EVIDENCE"
            ),
        ),
        HypothesisSpec(
            id="H7-2",
            version=1,
            title="Overreaction reversal setelah pergerakan 24 jam ekstrem",
            null="mu_down - mu_up <= 0",
            alternative="mu_down - mu_up > 0",
            expected_sign=+1,
            horizon_bars=DEFAULT_EVENT_HORIZON_BARS,
            min_samples=int(event_min_per_tail),
            params={
                "lookback_bars": DEFAULT_LOOKBACK_BARS,
                "quantile_window": DEFAULT_QUANTILE_WINDOW,
                "q_low": 0.10,
                "q_high": 0.90,
                "quantile_shift": 1,
                "event_gap_bars": DEFAULT_EVENT_GAP_BARS,
                "entry_offset_bars": 1,
                "horizon_bars": DEFAULT_EVENT_HORIZON_BARS,
                "min_samples_per_tail": int(event_min_per_tail),
            },
            costs=cost_map,
            acceptance=(
                "contrast down-up > 0; p_adj < 0.05; down mean > 0; "
                "konsisten >= 3/5 segmen; net > 0 setelah 0.30% round trip"
            ),
            rejection=(
                "arah salah atau p_adj >= 0.05 atau < 3/5 segmen; "
                "efek teramati < MDE dilaporkan INSUFFICIENT_EVIDENCE"
            ),
        ),
        HypothesisSpec(
            id="H7-3",
            version=1,
            title="Distorsi likuiditas akhir pekan & reversion hari Senin",
            null="beta >= 0 pada regresi M = a + beta*W",
            alternative="beta < 0",
            expected_sign=-1,
            horizon_bars=24,
            min_samples=int(weekend_min_weeks),
            params={
                "weekend_window": ["Sat 00:00 UTC", "Sun 23:00 UTC"],
                "monday_window": ["Mon 00:00 UTC", "Mon 23:00 UTC"],
                "horizon_bars": 24,
                "observation_unit": "one_pair_per_week",
                "min_samples": int(weekend_min_weeks),
            },
            costs=cost_map,
            acceptance=(
                "slope < 0; p_adj < 0.05; CI high < 0; konsisten >= 3/5 segmen; "
                "net Monday return > 0 setelah 0.30% round trip"
            ),
            rejection=(
                "arah salah atau p_adj >= 0.05 atau < 3/5 segmen; "
                "efek teramati < MDE dilaporkan INSUFFICIENT_EVIDENCE"
            ),
        ),
    ]


def build_frozen_ledger(
    dev_df: pd.DataFrame,
    hypotheses: Sequence[HypothesisSpec],
    *,
    design_doc_sha256: str | None = None,
    seed: int = DEFAULT_SEED,
    source: str = "development (holdout tersegel)",
    ledger_path: str = "data/final_holdout_ledger.json",
) -> dict[str, Any]:
    """Ledger beku deterministik (``frozen_at_utc`` = akhir data dev)."""
    end_ts = int(dev_df["timestamp"].iloc[-1]) if len(dev_df) else 0
    frozen_at = (
        pd.Timestamp(end_ts, unit="ms", tz="UTC").isoformat() if end_ts else None
    )
    return {
        "stage": 7,
        "label": STAGE7_LABEL,
        "frozen_at_utc": frozen_at,
        "design_doc_sha256": design_doc_sha256,
        "seed": int(seed),
        "dataset": {
            "source": source,
            "dev_bars": int(len(dev_df)),
            "dev_start_ts": int(dev_df["timestamp"].iloc[0]) if len(dev_df) else 0,
            "dev_end_ts": end_ts,
        },
        "holdout": {"sealed": True, "ledger": ledger_path},
        "hypotheses": [
            {
                "id": spec.id,
                "version": int(spec.version),
                "spec_sha256": spec.spec_sha256(),
                "params": spec.params,
                "costs": spec.costs,
                "acceptance": spec.acceptance,
                "rejection": spec.rejection,
            }
            for spec in hypotheses
        ],
    }


def verify_frozen(
    ledger: Mapping[str, Any], hypotheses: Sequence[HypothesisSpec]
) -> None:
    """Tolak eksekusi bila spec tidak sama dengan yang dibekukan."""
    frozen = {h["id"]: h["spec_sha256"] for h in ledger.get("hypotheses", [])}
    for spec in hypotheses:
        expected = frozen.get(spec.id)
        actual = spec.spec_sha256()
        if expected is not None and expected != actual:
            raise ValueError(
                f"Spek {spec.id} berubah setelah freeze "
                f"(ledger={expected[:12]}…, sekarang={actual[:12]}…). "
                "Naikkan version dan batalkan status konfirmasi."
            )


# --------------------------------------------------------------------------- #
# Builder observasi (tanpa look-ahead)
# --------------------------------------------------------------------------- #
def _utc_parts(df: pd.DataFrame) -> tuple[pd.Series, np.ndarray, np.ndarray]:
    ts = pd.to_datetime(df["timestamp"], unit="ms", utc=True)
    return ts, ts.dt.hour.to_numpy(), ts.dt.day_of_week.to_numpy()


def session_drift_observations(
    df: pd.DataFrame,
    sessions: Mapping[str, Sequence[int]] | None = None,
) -> pd.DataFrame:
    """Return 8 jam per sesi UTC, satu baris per hari (sesi harus lengkap).

    Entry = ``open`` bar pertama sesi, exit = ``close`` bar terakhir sesi.
    Hari dengan sesi tidak lengkap (gap/warm-up) dibuang, bukan diisi.
    """
    sessions = sessions or {k: list(v) for k, v in DEFAULT_SESSIONS.items()}
    ts, hours, _ = _utc_parts(df)
    opens = df["open"].astype("float64").to_numpy()
    closes = df["close"].astype("float64").to_numpy()
    days = ts.dt.strftime("%Y-%m-%d").to_numpy()

    index_by_key: dict[tuple[str, int], int] = {}
    for i, (day, hour) in enumerate(zip(days, hours)):
        index_by_key[(str(day), int(hour))] = i

    rows: list[dict[str, Any]] = []
    for day in sorted(set(str(d) for d in days)):
        row: dict[str, Any] = {"date": day}
        complete = True
        for name, (start_h, end_h) in sessions.items():
            i_entry = index_by_key.get((day, int(start_h)))
            i_exit = index_by_key.get((day, int(end_h)))
            contiguous = (
                i_entry is not None
                and i_exit is not None
                and i_exit - i_entry == int(end_h) - int(start_h)
            )
            if not contiguous:
                complete = False
                row[name] = np.nan
                row[f"{name}_entry_idx"] = None
                row[f"{name}_exit_idx"] = None
                continue
            row[name] = (closes[i_exit] / opens[i_entry] - 1.0) * 100.0
            row[f"{name}_entry_idx"] = int(i_entry)
            row[f"{name}_exit_idx"] = int(i_exit)
        row["complete"] = bool(complete)
        rows.append(row)
    return pd.DataFrame(rows)


def overreaction_events(
    df: pd.DataFrame,
    *,
    lookback_bars: int = DEFAULT_LOOKBACK_BARS,
    quantile_window: int = DEFAULT_QUANTILE_WINDOW,
    q_low: float = 0.10,
    q_high: float = 0.90,
    event_gap_bars: int = DEFAULT_EVENT_GAP_BARS,
    entry_offset_bars: int = 1,
    horizon_bars: int = DEFAULT_EVENT_HORIZON_BARS,
) -> pd.DataFrame:
    """Event ekstrem 24 jam yang tidak bertumpang tindih (jarak >= 24 bar).

    ``r24(t) = close(t)/close(t-24) - 1``; kuantil rolling di-*shift 1* agar
    bar keputusan tidak memakai dirinya sendiri. Entry ``open(t+1)``, exit
    ``close(t+72)`` bila tersedia.
    """
    close = df["close"].astype("float64")
    open_ = df["open"].astype("float64")
    n = int(len(df))
    r24 = close / close.shift(int(lookback_bars)) - 1.0
    q_lo = (
        r24.rolling(int(quantile_window), min_periods=int(quantile_window))
        .quantile(float(q_low))
        .shift(1)
    )
    q_hi = (
        r24.rolling(int(quantile_window), min_periods=int(quantile_window))
        .quantile(float(q_high))
        .shift(1)
    )

    events: list[dict[str, Any]] = []
    last_idx = -10**12
    for t in range(n):
        rv = r24.iloc[t]
        lo = q_lo.iloc[t]
        hi = q_hi.iloc[t]
        if not np.isfinite(rv) or not np.isfinite(lo) or not np.isfinite(hi):
            continue
        if rv < lo:
            side = "down"
        elif rv > hi:
            side = "up"
        else:
            continue
        entry_idx = t + int(entry_offset_bars)
        exit_idx = t + int(horizon_bars)
        if entry_idx >= n or exit_idx >= n:
            continue
        if t - last_idx < int(event_gap_bars):
            continue
        last_idx = t
        fwd = (close.iloc[exit_idx] / open_.iloc[entry_idx] - 1.0) * 100.0
        events.append(
            {
                "signal_idx": int(t),
                "timestamp": int(df["timestamp"].iloc[t]),
                "side": side,
                "r24_pct": float(rv * 100.0),
                "q_low_pct": float(lo * 100.0),
                "q_high_pct": float(hi * 100.0),
                "entry_idx": int(entry_idx),
                "exit_idx": int(exit_idx),
                "fwd_pct": float(fwd),
            }
        )
    return pd.DataFrame(events)


def weekend_pairs(df: pd.DataFrame) -> pd.DataFrame:
    """Pasangan return akhir pekan ``W`` dan return Senin ``M`` per minggu.

    ``W = close(Sun 23:00)/open(Sat 00:00)-1`` dan
    ``M = close(Mon 23:00)/open(Mon 00:00)-1``. Minggu dengan bar tidak
    lengkap/kontigu dibuang.
    """
    ts, hours, weekdays = _utc_parts(df)
    opens = df["open"].astype("float64").to_numpy()
    closes = df["close"].astype("float64").to_numpy()
    days = ts.dt.strftime("%Y-%m-%d").to_numpy()
    index_by_key = {
        (str(day), int(hour)): i for i, (day, hour) in enumerate(zip(days, hours))
    }

    rows: list[dict[str, Any]] = []
    for i, (day, hour, weekday) in enumerate(zip(days, hours, weekdays)):
        if int(weekday) != 0 or int(hour) != 0:  # Senin 00:00 UTC
            continue
        monday = pd.Timestamp(str(day), tz="UTC")
        saturday = (monday - pd.Timedelta(days=2)).strftime("%Y-%m-%d")
        sunday = (monday - pd.Timedelta(days=1)).strftime("%Y-%m-%d")
        i_sat = index_by_key.get((saturday, 0))
        i_sun = index_by_key.get((sunday, 23))
        i_mon_open = index_by_key.get((str(day), 0))
        i_mon_close = index_by_key.get((str(day), 23))
        contiguous = (
            i_sat is not None
            and i_sun is not None
            and i_mon_open is not None
            and i_mon_close is not None
            and i_sun - i_sat == 47
            and i_mon_close - i_mon_open == 23
        )
        if not contiguous:
            continue
        rows.append(
            {
                "week": str(day),
                "W_pct": float((closes[i_sun] / opens[i_sat] - 1.0) * 100.0),
                "M_pct": float((closes[i_mon_close] / opens[i_mon_open] - 1.0) * 100.0),
                "sat_idx": int(i_sat),
                "sun_idx": int(i_sun),
                "mon_open_idx": int(i_mon_open),
                "mon_close_idx": int(i_mon_close),
            }
        )
    return pd.DataFrame(rows)


# --------------------------------------------------------------------------- #
# Statistik
# --------------------------------------------------------------------------- #
def hac_max_lag(n: int, horizon: int) -> int:
    """HAC lag yang menghormati horizon (perbaikan M1 audit)."""
    return int(max(bartlett_max_lag(int(n)), int(horizon)))


def describe_horizon(
    values: Iterable[float],
    horizon: int,
    *,
    n_boot: int = DEFAULT_N_BOOT,
    alpha: float = DEFAULT_ALPHA,
    seed: int = DEFAULT_SEED,
    min_samples: int = 30,
) -> dict[str, Any]:
    """``describe_values`` dengan HAC lag & block bootstrap sesuai horizon."""
    x = np.asarray(list(values), dtype="float64")
    x = x[np.isfinite(x)]
    n = int(len(x))
    lag = hac_max_lag(n, horizon)
    return describe_values(
        x,
        block_size=max(1, int(horizon)),
        n_boot=n_boot,
        alpha=alpha,
        seed=seed,
        min_samples=min_samples,
        max_lag=lag,
    )


def minimum_detectable_effect(se: float | None, *, alpha: float = 0.05, power: float = 0.8) -> float | None:
    """MDE dua sisi: ``(z_{1-alpha/2} + z_power) * SE``."""
    if se is None or not np.isfinite(se) or se <= 0:
        return None
    z_alpha = _NORMAL.inv_cdf(1.0 - alpha / 2.0)
    z_power = _NORMAL.inv_cdf(power)
    return float((z_alpha + z_power) * se)


def _two_sided_p(t_stat: float | None) -> float | None:
    return t_p_value(t_stat)


def ols_hac_slope(
    x: Iterable[float], y: Iterable[float], *, max_lag: int | None = None
) -> dict[str, Any]:
    """OLS ``y = a + b*x`` dengan HAC/Newey-West SE untuk slope ``b``."""
    xa = np.asarray(list(x), dtype="float64")
    ya = np.asarray(list(y), dtype="float64")
    mask = np.isfinite(xa) & np.isfinite(ya)
    xa, ya = xa[mask], ya[mask]
    n = int(len(xa))
    if n < 3:
        return {
            "n": n,
            "slope": None,
            "intercept": None,
            "hac_se": None,
            "t_stat": None,
            "p_value": None,
            "correlation": None,
        }
    X = np.column_stack([np.ones(n), xa])
    xtx_inv = np.linalg.pinv(X.T @ X)
    beta = xtx_inv @ (X.T @ ya)
    resid = ya - X @ beta
    if max_lag is None:
        max_lag = max(bartlett_max_lag(n), 4)
    lag = int(min(max(0, int(max_lag)), n - 1))
    score = X * resid[:, None]
    meat = score.T @ score
    for k in range(1, lag + 1):
        weight = 1.0 - k / (lag + 1.0)
        cross = score[k:].T @ score[:-k]
        meat = meat + weight * (cross + cross.T)
    cov = xtx_inv @ meat @ xtx_inv
    se_slope = float(np.sqrt(max(cov[1, 1], 0.0)))
    slope = float(beta[1])
    t_stat = slope / se_slope if se_slope > 0 else None
    corr = float(np.corrcoef(xa, ya)[0, 1]) if n > 2 else None
    return {
        "n": n,
        "slope": slope,
        "intercept": float(beta[0]),
        "hac_se": se_slope if se_slope > 0 else None,
        "t_stat": t_stat,
        "p_value": _two_sided_p(t_stat),
        "correlation": corr,
    }


def block_bootstrap_slope(
    x: Iterable[float],
    y: Iterable[float],
    *,
    block_size: int = 4,
    n_boot: int = DEFAULT_N_BOOT,
    alpha: float = DEFAULT_ALPHA,
    seed: int = DEFAULT_SEED,
) -> tuple[float | None, float | None]:
    """Moving-block bootstrap pasangan (x, y) untuk CI slope."""
    xa = np.asarray(list(x), dtype="float64")
    ya = np.asarray(list(y), dtype="float64")
    mask = np.isfinite(xa) & np.isfinite(ya)
    xa, ya = xa[mask], ya[mask]
    n = int(len(xa))
    if n < 4:
        return None, None
    block = int(max(1, min(block_size, n)))
    n_blocks = int(np.ceil(n / block))
    rng = np.random.default_rng(seed)
    starts = rng.integers(0, n - block + 1, size=(int(n_boot), n_blocks))
    offsets = np.arange(block)
    slopes: list[float] = []
    for row in starts:
        idx = (row[:, None] + offsets).reshape(-1)[:n]
        xb, yb = xa[idx], ya[idx]
        xm, ym = xb.mean(), yb.mean()
        denom = float(((xb - xm) ** 2).sum())
        if denom <= 0:
            continue
        slopes.append(float(((xb - xm) * (yb - ym)).sum() / denom))
    if not slopes:
        return None, None
    lo, hi = np.percentile(
        np.asarray(slopes), [100.0 * alpha / 2.0, 100.0 * (1.0 - alpha / 2.0)]
    )
    return float(lo), float(hi)


def _segment_values(values: Sequence[float], expected_sign: int, n_segments: int = 5) -> dict[str, Any]:
    arr = np.asarray(list(values), dtype="float64")
    arr = arr[np.isfinite(arr)]
    if len(arr) == 0:
        return {"n_segments": 0, "values": [], "consistent": 0}
    labels = chronological_segments(len(arr), n_segments)
    out: list[float | None] = []
    for seg in range(n_segments):
        sub = arr[labels == seg]
        out.append(float(np.mean(sub)) if len(sub) else None)
    consistent = sum(
        1 for v in out if v is not None and np.sign(v) == np.sign(expected_sign) and v != 0.0
    )
    return {"n_segments": int(n_segments), "values": out, "consistent": int(consistent)}


# --------------------------------------------------------------------------- #
# Uji per hipotesis
# --------------------------------------------------------------------------- #
def test_session_drift(
    df: pd.DataFrame,
    spec: HypothesisSpec,
    *,
    n_boot: int = DEFAULT_N_BOOT,
    alpha: float = DEFAULT_ALPHA,
    seed: int = DEFAULT_SEED,
) -> dict[str, Any]:
    """H7-1: kontras ``asia - (europe+us)/2`` per hari."""
    sessions = {k: tuple(v) for k, v in spec.params["sessions_utc"].items()}
    obs = session_drift_observations(df, sessions)
    complete = obs[obs["complete"]] if len(obs) else obs
    names = list(sessions)
    per_session: dict[str, dict[str, Any]] = {}
    for name in names:
        vals = complete[name].to_numpy(dtype="float64") if len(complete) else np.array([])
        vals = vals[np.isfinite(vals)]
        per_session[name] = describe_horizon(
            vals,
            spec.horizon_bars,
            n_boot=n_boot,
            alpha=alpha,
            seed=seed,
            min_samples=spec.min_samples,
        )

    contrast = np.array([], dtype="float64")
    if len(complete) and all(n in complete.columns for n in names):
        other = np.mean(
            np.column_stack([complete[n].to_numpy(dtype="float64") for n in names[1:]]),
            axis=1,
        )
        contrast = complete[names[0]].to_numpy(dtype="float64") - other
        contrast = contrast[np.isfinite(contrast)]

    stats = describe_horizon(
        contrast,
        spec.horizon_bars,
        n_boot=n_boot,
        alpha=alpha,
        seed=seed,
        min_samples=spec.min_samples,
    )
    segments = _segment_values(contrast, spec.expected_sign)
    # Edge long-only yang benar-benar dapat diperdagangkan: selama sesi Asia.
    # Kontras tetap menjadi uji statistik primer, tetapi net dihitung dari
    # return sesi Asia saja (BTC spot long-only, tanpa short).
    asia_stats = per_session.get(names[0], {})
    tradable = asia_stats.get("mean")
    return {
        "id": spec.id,
        "n_observations": int(len(complete)),
        "n_effective": stats.get("effective_n"),
        "primary_name": "session_contrast_asia_minus_eu_us",
        "primary": {
            "effect": stats.get("mean"),
            "hac_se": stats.get("hac_se"),
            "t_stat": stats.get("t_stat"),
            "p_value": stats.get("p_value"),
            "ci_low": stats.get("ci_low"),
            "ci_high": stats.get("ci_high"),
        },
        "gross": {
            "tradable_mean_pct": tradable,
            "tradable_ci_low_pct": asia_stats.get("ci_low"),
            "tradable_ci_high_pct": asia_stats.get("ci_high"),
            "tradable_session": names[0],
            "per_session": per_session,
            "unit": "percent_per_8h_session",
        },
        "segments": segments,
        "extras": {
            "n_complete_days": int(len(complete)),
            "sessions": {k: list(v) for k, v in sessions.items()},
        },
    }


def test_overreaction(
    df: pd.DataFrame,
    spec: HypothesisSpec,
    *,
    n_boot: int = DEFAULT_N_BOOT,
    alpha: float = DEFAULT_ALPHA,
    seed: int = DEFAULT_SEED,
) -> dict[str, Any]:
    """H7-2: kontras forward 72 jam ``down-tail - up-tail``."""
    p = spec.params
    events = overreaction_events(
        df,
        lookback_bars=int(p["lookback_bars"]),
        quantile_window=int(p["quantile_window"]),
        q_low=float(p["q_low"]),
        q_high=float(p["q_high"]),
        event_gap_bars=int(p["event_gap_bars"]),
        entry_offset_bars=int(p["entry_offset_bars"]),
        horizon_bars=int(p["horizon_bars"]),
    )
    down = events.loc[events["side"] == "down", "fwd_pct"].to_numpy(dtype="float64") if len(events) else np.array([])
    up = events.loc[events["side"] == "up", "fwd_pct"].to_numpy(dtype="float64") if len(events) else np.array([])
    down_stats = describe_horizon(down, spec.horizon_bars, n_boot=n_boot, alpha=alpha, seed=seed, min_samples=spec.min_samples)
    up_stats = describe_horizon(up, spec.horizon_bars, n_boot=n_boot, alpha=alpha, seed=seed, min_samples=spec.min_samples)

    effect = None
    se = None
    t_stat = None
    p_value = None
    ci_low = None
    ci_high = None
    if down_stats["mean"] is not None and up_stats["mean"] is not None:
        effect = float(down_stats["mean"]) - float(up_stats["mean"])
        if down_stats["hac_se"] is not None and up_stats["hac_se"] is not None:
            se = float(np.sqrt(down_stats["hac_se"] ** 2 + up_stats["hac_se"] ** 2))
            if se > 0:
                t_stat = effect / se
                p_value = _two_sided_p(t_stat)
                z = _NORMAL.inv_cdf(1.0 - alpha / 2.0)
                ci_low, ci_high = effect - z * se, effect + z * se

    segments = {"n_segments": 0, "values": [], "consistent": 0}
    if len(events):
        seg_labels = chronological_segments(len(events), 5)
        side_arr = events["side"].to_numpy()
        fwd_arr = events["fwd_pct"].to_numpy(dtype="float64")
        vals: list[float | None] = []
        for seg in range(5):
            mask = seg_labels == seg
            d = fwd_arr[mask & (side_arr == "down")]
            u = fwd_arr[mask & (side_arr == "up")]
            vals.append(float(np.mean(d) - np.mean(u)) if len(d) and len(u) else None)
        consistent = sum(1 for v in vals if v is not None and v > 0)
        segments = {"n_segments": 5, "values": vals, "consistent": int(consistent)}

    return {
        "id": spec.id,
        "n_observations": int(len(events)),
        "n_effective": down_stats.get("effective_n"),
        "primary_name": "overreaction_contrast_down_minus_up",
        "primary": {
            "effect": effect,
            "hac_se": se,
            "t_stat": t_stat,
            "p_value": p_value,
            "ci_low": ci_low,
            "ci_high": ci_high,
        },
        "gross": {
            "tradable_mean_pct": down_stats.get("mean"),
            "tradable_ci_low_pct": down_stats.get("ci_low"),
            "tradable_ci_high_pct": down_stats.get("ci_high"),
            "tradable_side": "down",
            "down_tail": down_stats,
            "up_tail": up_stats,
            "unit": "percent_per_72h_event",
        },
        "segments": segments,
        "extras": {
            "n_down": int(len(down)),
            "n_up": int(len(up)),
            "min_samples_per_tail": int(p["min_samples_per_tail"]),
        },
    }


def test_weekend(
    df: pd.DataFrame,
    spec: HypothesisSpec,
    *,
    n_boot: int = DEFAULT_N_BOOT,
    alpha: float = DEFAULT_ALPHA,
    seed: int = DEFAULT_SEED,
) -> dict[str, Any]:
    """H7-3: slope ``M = a + beta*W`` harus negatif."""
    pairs = weekend_pairs(df)
    x = pairs["W_pct"].to_numpy(dtype="float64") if len(pairs) else np.array([])
    y = pairs["M_pct"].to_numpy(dtype="float64") if len(pairs) else np.array([])
    lag = max(bartlett_max_lag(len(x)), 4) if len(x) else 4
    fit = ols_hac_slope(x, y, max_lag=lag)
    lo, hi = block_bootstrap_slope(x, y, block_size=4, n_boot=n_boot, alpha=alpha, seed=seed)

    seg_vals: list[float | None] = []
    if len(x) >= 15:
        labels = chronological_segments(len(x), 5)
        for seg in range(5):
            mask = labels == seg
            sub = ols_hac_slope(x[mask], y[mask], max_lag=4)
            seg_vals.append(sub["slope"])
    consistent = sum(1 for v in seg_vals if v is not None and v < 0)

    monday = describe_horizon(y, 24, n_boot=n_boot, alpha=alpha, seed=seed, min_samples=spec.min_samples)
    return {
        "id": spec.id,
        "n_observations": int(len(pairs)),
        "n_effective": float(len(pairs)),
        "primary_name": "weekend_monday_slope_beta",
        "primary": {
            "effect": fit["slope"],
            "hac_se": fit["hac_se"],
            "t_stat": fit["t_stat"],
            "p_value": fit["p_value"],
            "ci_low": lo,
            "ci_high": hi,
        },
        "gross": {
            "tradable_mean_pct": monday.get("mean"),
            "tradable_ci_low_pct": monday.get("ci_low"),
            "tradable_ci_high_pct": monday.get("ci_high"),
            "tradable_session": "monday",
            "monday": monday,
            "correlation": fit["correlation"],
            "unit": "percent_per_monday",
        },
        "segments": {"n_segments": 5, "values": seg_vals, "consistent": int(consistent)},
        "extras": {"n_weeks": int(len(pairs)), "intercept": fit["intercept"]},
    }


# --------------------------------------------------------------------------- #
# Orkestrasi uji + status
# --------------------------------------------------------------------------- #
_TEST_FUNCS = {
    "H7-1": test_session_drift,
    "H7-2": test_overreaction,
    "H7-3": test_weekend,
}


def run_hypothesis_tests(
    df: pd.DataFrame,
    hypotheses: Sequence[HypothesisSpec],
    *,
    n_boot: int = DEFAULT_N_BOOT,
    alpha: float = DEFAULT_ALPHA,
    seed: int = DEFAULT_SEED,
) -> list[dict[str, Any]]:
    """Jalankan tiga uji primer (deterministik untuk seed yang sama)."""
    results: list[dict[str, Any]] = []
    for spec in hypotheses:
        func = _TEST_FUNCS.get(spec.id)
        if func is None:
            raise ValueError(f"Tidak ada uji untuk hipotesis {spec.id!r}")
        out = func(df, spec, n_boot=n_boot, alpha=alpha, seed=seed)
        out.update(
            {
                "title": spec.title,
                "version": int(spec.version),
                "spec_sha256": spec.spec_sha256(),
                "null": spec.null,
                "alternative": spec.alternative,
                "expected_sign": int(spec.expected_sign),
                "horizon_bars": int(spec.horizon_bars),
                "min_samples": int(spec.min_samples),
                "acceptance": spec.acceptance,
                "rejection": spec.rejection,
                "costs_assumed": dict(spec.costs),
            }
        )
        results.append(out)
    return results


def _n_for_min_check(result: Mapping[str, Any], spec_id: str) -> tuple[bool, int]:
    if spec_id == "H7-2":
        n_down = int(result.get("extras", {}).get("n_down", 0))
        n_up = int(result.get("extras", {}).get("n_up", 0))
        return (min(n_down, n_up) >= int(result["min_samples"])), min(n_down, n_up)
    return int(result["n_observations"]) >= int(result["min_samples"]), int(result["n_observations"])


def apply_multiple_testing(
    results: Sequence[dict[str, Any]], *, alpha: float = DEFAULT_ALPHA
) -> dict[str, Any]:
    """BH lintas tiga uji primer; tempelkan ``p_adjusted`` ke tiap hasil."""
    raw = {
        r["id"]: r["primary"].get("p_value")
        for r in results
        if r["primary"].get("p_value") is not None
    }
    mt = multiple_comparisons(raw, method="bh", alpha=alpha)
    adjusted = mt["adjusted"]
    for r in results:
        r["p_adjusted"] = adjusted.get(r["id"])
        r["p_raw"] = mt["raw"].get(r["id"])
        r["rejected_multiple"] = bool(mt["rejected"].get(r["id"], False))
    return mt


def round_trip_pct(fee_pct: float, slippage_pct: float) -> float:
    return 100.0 * (2.0 * float(fee_pct) + 2.0 * float(slippage_pct))


def cost_sensitivity_table(
    gross_pct: float | None, round_trip: float, *, multipliers: Sequence[float] = COST_MULTIPLIERS
) -> dict[str, Any]:
    if gross_pct is None:
        return {f"{m:g}x": {"net_pct": None, "positive": None} for m in multipliers}
    out = {}
    for m in multipliers:
        net = float(gross_pct) - float(m) * float(round_trip)
        out[f"{m:g}x"] = {"net_pct": round(net, 6), "positive": bool(net > 0)}
    return out


def resolve_status(
    result: dict[str, Any],
    *,
    alpha: float = DEFAULT_ALPHA,
    forward_available: bool = False,
) -> tuple[str, str]:
    """Petakan hasil uji ke status resmi Tahap 7."""
    n_ok, n_used = _n_for_min_check(result, result["id"])
    p_adj = result.get("p_adjusted")
    effect = result["primary"].get("effect")
    expected_sign = int(result.get("expected_sign", 1))
    direction_ok = effect is not None and np.sign(effect) == np.sign(expected_sign)
    effect = float(effect) if effect is not None else 0.0
    abs_effect = abs(effect)

    se = result["primary"].get("hac_se")
    mde = minimum_detectable_effect(se, alpha=alpha)
    result["mde"] = mde
    result["mde_abs_effect"] = abs_effect

    if not n_ok or p_adj is None:
        reason = (
            f"sampel belum memadai: n={n_used} < min_samples={result['min_samples']}"
            if not n_ok
            else "p-value tidak tersedia"
        )
        return STATUS_INSUFFICIENT_EVIDENCE, reason

    if p_adj < alpha and direction_ok:
        if forward_available:
            return (
                STATUS_CONFIRMED_PREDICTIVE_VALUE,
                "signifikan pada periode independen (dev + forward)",
            )
        return (
            STATUS_EXPLORATORY_ONLY,
            "signifikan pada dev, tetapi belum ada periode independen untuk konfirmasi",
        )

    if p_adj < alpha and not direction_ok:
        return STATUS_NOT_SUPPORTED, "signifikan tetapi arah berlawanan dengan hipotesis"

    if mde is not None and abs_effect < mde:
        return (
            STATUS_INSUFFICIENT_EVIDENCE,
            f"efek teramati {abs_effect:.4f} < MDE {mde:.4f}; data belum cukup untuk menyimpulkan",
        )
    return STATUS_NOT_SUPPORTED, "tidak signifikan setelah koreksi multiple testing (p_adj >= alpha)"


def finalize_results(
    results: list[dict[str, Any]],
    *,
    round_trip: float,
    alpha: float = DEFAULT_ALPHA,
    forward_available: bool = False,
    cost_multipliers: Sequence[float] = COST_MULTIPLIERS,
) -> dict[str, Any]:
    """Hitung biaya, status, dan ringkasan lintas hipotesis."""
    mt = apply_multiple_testing(results, alpha=alpha)
    for r in results:
        tradable = r["gross"].get("tradable_mean_pct")
        sensitivity = cost_sensitivity_table(tradable, round_trip, multipliers=cost_multipliers)
        net = sensitivity.get(f"{1.0:g}x", {}).get("net_pct")
        # CI net = CI gross long-only dikurangi biaya deterministik (satu
        # round-trip per observasi). Ini yang dipakai acceptance "CI net low > 0".
        gross_lo = r["gross"].get("tradable_ci_low_pct")
        gross_hi = r["gross"].get("tradable_ci_high_pct")
        net_ci_low = round(float(gross_lo) - float(round_trip), 6) if gross_lo is not None else None
        net_ci_high = round(float(gross_hi) - float(round_trip), 6) if gross_hi is not None else None
        r["costs"] = {
            "fee_pct": float(r["costs_assumed"].get("fee_pct", 0.0)),
            "slippage_pct": float(r["costs_assumed"].get("slippage_pct", 0.0)),
            "round_trip_pct": round(float(round_trip), 6),
            "net_effect_pct": net,
            "net_ci_low_pct": net_ci_low,
            "net_ci_high_pct": net_ci_high,
            "net_ci_low_positive": bool(net_ci_low is not None and net_ci_low > 0.0),
        }
        r["cost_sensitivity"] = sensitivity
        status, reason = resolve_status(r, alpha=alpha, forward_available=forward_available)
        r["status"] = status
        r["status_reason"] = reason
        r.pop("_spec", None)
        r.pop("_primary_session", None)
    return {"multiple_testing": mt, "results": results}


__all__ = [
    "ALLOWED_STATUSES",
    "COST_MULTIPLIERS",
    "DEFAULT_SESSIONS",
    "HypothesisSpec",
    "STATUS_CONFIRMED_PREDICTIVE_VALUE",
    "STATUS_EXPLORATORY_ONLY",
    "STATUS_INSUFFICIENT_EVIDENCE",
    "STATUS_NOT_SUPPORTED",
    "STATUS_NOT_VALIDATED_FOR_LIVE",
    "STATUS_POTENTIAL_GROSS_EDGE",
    "STATUS_POTENTIAL_NET_EDGE",
    "STAGE7_LABEL",
    "apply_multiple_testing",
    "block_bootstrap_slope",
    "build_frozen_ledger",
    "canonical_json",
    "cost_sensitivity_table",
    "default_hypotheses",
    "describe_horizon",
    "finalize_results",
    "hac_max_lag",
    "minimum_detectable_effect",
    "ols_hac_slope",
    "overreaction_events",
    "resolve_status",
    "round_trip_pct",
    "run_hypothesis_tests",
    "session_drift_observations",
    "sha256_of",
    "test_overreaction",
    "test_session_drift",
    "test_weekend",
    "verify_frozen",
    "weekend_pairs",
]
