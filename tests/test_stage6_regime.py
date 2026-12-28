"""Test Stage 6: regime, forward return, decay, statistik, biaya, walk-forward.

Semua data bersifat sintetis dengan properti yang diketahui (tren naik/turun
persisten, sideways, lonjakan volatilitas, transisi regime). Tidak ada network
dan tidak menyentuh final holdout Tahap 4.

Catatan desain:
- Modul riset tidak diubah agar test lulus; test mengikuti API publiknya.
- Tidak ada look-ahead diuji dengan *truncation invariance*: fitur bar ``t``
  harus identik ketika bar masa depan dipotong.
"""

from __future__ import annotations

import dataclasses
import json
import tempfile
import unittest
from pathlib import Path

import numpy as np
import pandas as pd

from core.config import StrategyConfig
from market_data.resample import resample_ohlcv
from market_data.storage import dataset_hash
from research.cost_model import (
    CostAssumptions,
    assumptions_from_settings,
    cost_summary,
    decompose_trades,
    sensitivity_analysis,
    volatility_scaled_slippage_pct,
)
from research.edge_statistics import (
    EVIDENCE_INSUFFICIENT,
    describe_values,
    effective_sample_size,
    multiple_comparisons,
    trade_statistics,
)
from research.forward_returns import (
    chronological_segments,
    forward_return_frame,
    forward_return_table,
)
from research.market_regime import (
    REGIME_LABELS,
    WARMUP_LABEL,
    RegimeConfig,
    classify_regimes,
    regime_distribution,
    regime_run_lengths,
    regime_summary,
    regime_transition_stats,
)
from research.regime_features import (
    FEATURE_COLUMNS,
    FeatureConfig,
    compute_regime_features,
    drop_feature_warmup,
    feature_valid_mask,
    feature_warmup_bars,
)
from research.signal_decay import (
    DECAY_HORIZONS,
    DECAY_IMMEDIATE,
    DECAY_IMPROVES,
    DECAY_NOT_SIGNIFICANT,
    build_event_profiles,
    split_events,
    summarize_decay,
)
from research.walk_forward import (
    WalkForwardConfig,
    make_walk_forward_folds,
)
from research.research_walk_forward import ensure_not_holdout
from tests.helpers import HOUR_MS, START_MS, make_ohlcv, make_settings


def make_settings_for(strategy: StrategyConfig | None = None, **overrides):
    tmp = tempfile.mkdtemp()
    settings = make_settings(Path(tmp))
    if strategy is not None:
        settings = dataclasses.replace(settings, strategy=strategy)
    return settings


def trending_ohlcv(n: int = 600, drift: float = 0.0015) -> pd.DataFrame:
    """Tren deterministik persisten (vol=0) dengan ATR positif dari spread."""
    return make_ohlcv(n=n, drift=drift, vol=0.0, seed=1)


def volatile_burst_ohlcv(low_bars: int = 400, burst_bars: int = 200) -> pd.DataFrame:
    """Volatilitas rendah panjang lalu lonjakan volatilitas tajam."""
    rng = np.random.default_rng(11)
    steps = np.concatenate(
        [
            rng.normal(0.0, 0.0005, low_bars),
            rng.normal(0.0, 0.02, burst_bars),
        ]
    )
    close = 100.0 * np.exp(np.cumsum(steps))
    open_ = np.concatenate([[100.0], close[:-1]])
    spread = np.maximum(np.abs(close - open_), close * 0.0005)
    high = np.maximum(open_, close) + spread * 0.5
    low = np.minimum(open_, close) - spread * 0.5
    n = len(close)
    return pd.DataFrame(
        {
            "timestamp": START_MS + np.arange(n, dtype="int64") * HOUR_MS,
            "open": open_,
            "high": high,
            "low": low,
            "close": close,
            "volume": np.full(n, 100.0),
        }
    )


def calm_after_burst_ohlcv(burst_bars: int = 400, calm_bars: int = 200) -> pd.DataFrame:
    """Volatilitas tinggi panjang lalu mereda (memicu low_vol percentile)."""
    rng = np.random.default_rng(13)
    steps = np.concatenate(
        [
            rng.normal(0.0, 0.02, burst_bars),
            rng.normal(0.0, 0.0005, calm_bars),
        ]
    )
    close = 100.0 * np.exp(np.cumsum(steps))
    open_ = np.concatenate([[100.0], close[:-1]])
    spread = np.maximum(np.abs(close - open_), close * 0.0005)
    high = np.maximum(open_, close) + spread * 0.5
    low = np.minimum(open_, close) - spread * 0.5
    n = len(close)
    return pd.DataFrame(
        {
            "timestamp": START_MS + np.arange(n, dtype="int64") * HOUR_MS,
            "open": open_,
            "high": high,
            "low": low,
            "close": close,
            "volume": np.full(n, 100.0),
        }
    )


def transition_ohlcv(segment_bars: int = 120) -> pd.DataFrame:
    """Empat segmen: bullish, bearish, sideways low-vol, sideways high-vol."""
    from tests.helpers import regime_ohlcv

    return regime_ohlcv(segment_bars=segment_bars)


def sample_trades(entry_ref: float, exit_ref: float, qty: float = 0.1) -> pd.DataFrame:
    """Trade tunggal yang konsisten dengan akuntansi broker (gross/net)."""
    fee = 0.001
    slip = 0.0005
    entry_fill = entry_ref * (1.0 + slip)
    exit_fill = exit_ref * (1.0 - slip)
    notional = qty * entry_fill
    entry_fee = notional * fee
    exit_fee = qty * exit_fill * fee
    fees_total = entry_fee + exit_fee
    gross_pnl = qty * exit_fill - notional
    net_pnl = gross_pnl - fees_total
    return pd.DataFrame(
        [
            {
                "entry_price": entry_fill,
                "exit_price": exit_fill,
                "qty": qty,
                "notional": notional,
                "entry_fee": entry_fee,
                "exit_fee": exit_fee,
                "fees_total": fees_total,
                "gross_pnl": gross_pnl,
                "net_pnl": net_pnl,
                "return_pct": 100.0 * net_pnl / notional,
                "bars_held": 5,
            }
        ]
    )


class Stage6SyntheticFixturesTest(unittest.TestCase):
    """Fixture sintetis memang memiliki properti yang diklaim."""

    def test_trend_direction_properties(self) -> None:
        up = trending_ohlcv(600, drift=0.0015)
        down = trending_ohlcv(600, drift=-0.0015)
        self.assertTrue((up["close"].diff().dropna() > 0).all())
        self.assertTrue((down["close"].diff().dropna() < 0).all())
        self.assertTrue((up["high"] >= up["close"]).all())
        self.assertTrue((up["low"] <= up["close"]).all())

    def test_vol_burst_has_higher_realized_vol(self) -> None:
        df = volatile_burst_ohlcv(low_bars=400, burst_bars=200)
        ret = np.log(df["close"]).diff()
        low_vol = float(ret.iloc[1:400].std())
        burst_vol = float(ret.iloc[420:600].std())
        self.assertGreater(burst_vol, low_vol * 5.0)


class Stage6FeatureTests(unittest.TestCase):
    def setUp(self) -> None:
        self.settings = make_settings_for()
        self.cfg = self.settings.strategy
        self.df = trending_ohlcv(500)

    def test_feature_warmup_covers_all_windows(self) -> None:
        features = FeatureConfig()
        warmup = feature_warmup_bars(self.cfg, features)
        self.assertGreaterEqual(warmup, features.vol_lookback)
        self.assertGreaterEqual(warmup, features.persistence_window)
        self.assertGreaterEqual(warmup, features.slope_window + 1)

    def test_feature_warmup_invalid_config(self) -> None:
        with self.assertRaises(ValueError):
            FeatureConfig(slope_window=1)
        with self.assertRaises(ValueError):
            FeatureConfig(vol_lookback=0)

    def test_timestamp_alignment_preserved(self) -> None:
        enriched = compute_regime_features(self.df, self.cfg)
        self.assertEqual(len(enriched), len(self.df))
        np.testing.assert_array_equal(
            enriched["timestamp"].to_numpy(), self.df["timestamp"].to_numpy()
        )
        self.assertEqual(enriched.index.tolist(), self.df.index.tolist())

    def test_all_feature_columns_present(self) -> None:
        enriched = compute_regime_features(self.df, self.cfg)
        for col in FEATURE_COLUMNS:
            self.assertIn(col, enriched.columns)

    def test_warmup_rows_invalid_then_valid(self) -> None:
        enriched = compute_regime_features(self.df, self.cfg)
        mask = feature_valid_mask(enriched)
        warmup = feature_warmup_bars(self.cfg)
        self.assertFalse(bool(mask.iloc[:warmup].any()))
        self.assertTrue(bool(mask.iloc[warmup:].all()))

    def test_missing_observations_are_not_interpolated(self) -> None:
        enriched = compute_regime_features(self.df, self.cfg)
        corrupt = enriched.copy()
        corrupt.loc[corrupt.index[300], "adx"] = np.nan
        mask = feature_valid_mask(corrupt)
        self.assertFalse(bool(mask.iloc[300]))
        dropped = drop_feature_warmup(corrupt)
        self.assertNotIn(corrupt.index[300], dropped.index)

    def test_feature_valid_mask_requires_columns(self) -> None:
        with self.assertRaises(KeyError):
            feature_valid_mask(self.df)

    def test_no_lookahead_truncation_invariance(self) -> None:
        full = compute_regime_features(self.df, self.cfg)
        trunc = compute_regime_features(self.df.iloc[:-60].copy(), self.cfg)
        common = trunc.index
        for col in FEATURE_COLUMNS:
            left = full.loc[common, col].to_numpy(dtype="float64")
            right = trunc[col].to_numpy(dtype="float64")
            np.testing.assert_allclose(left, right, rtol=1e-12, atol=1e-12, equal_nan=True)

    def test_feature_reproducible(self) -> None:
        a = compute_regime_features(self.df, self.cfg)
        b = compute_regime_features(self.df, self.cfg)
        pd.testing.assert_frame_equal(a, b)


class Stage6RegimeClassificationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.settings = make_settings_for()
        self.cfg = self.settings.strategy

    def _labeled(self, df: pd.DataFrame) -> pd.DataFrame:
        enriched = compute_regime_features(df, self.cfg)
        return classify_regimes(enriched)

    def test_trending_uptrend_detected(self) -> None:
        labeled = self._labeled(trending_ohlcv(600, drift=0.0015))
        valid = labeled[labeled["regime_valid"]]
        self.assertTrue(bool(valid["trending"].any()))
        self.assertTrue(bool((valid["trend_direction"] == "up").any()))

    def test_trending_downtrend_direction(self) -> None:
        labeled = self._labeled(trending_ohlcv(600, drift=-0.0015))
        valid = labeled[labeled["regime_valid"]]
        self.assertTrue(bool(valid["trending"].any()))
        self.assertTrue(bool((valid["trend_direction"] == "down").any()))

    def test_flat_prices_not_trending(self) -> None:
        from tests.helpers import flat_ohlcv

        labeled = self._labeled(flat_ohlcv(400))
        valid = labeled[labeled["regime_valid"]]
        self.assertFalse(bool(valid["trending"].any()))

    def test_trending_and_ranging_mutually_exclusive(self) -> None:
        labeled = self._labeled(transition_ohlcv(120))
        both = labeled["trending"] & labeled["ranging"]
        self.assertFalse(bool(both.any()))

    def test_high_vol_flag_on_burst(self) -> None:
        labeled = self._labeled(volatile_burst_ohlcv())
        self.assertTrue(bool(labeled["high_vol"].any()))

    def test_low_vol_flag_after_burst_calms(self) -> None:
        labeled = self._labeled(calm_after_burst_ohlcv())
        self.assertTrue(bool(labeled["low_vol"].any()))

    def test_label_precedence_and_dtype(self) -> None:
        labeled = self._labeled(transition_ohlcv(120))
        valid = labeled["regime_valid"].astype(bool)
        for col in ("trending", "ranging", "high_vol", "low_vol", "regime_valid"):
            self.assertEqual(str(labeled[col].dtype), "bool")

        for idx, row in labeled[valid].iterrows():
            label = str(row["regime_label"])
            trend_part = label.split("_")[0]
            if row["trending"]:
                self.assertEqual(trend_part, "trending")
            elif row["ranging"]:
                self.assertEqual(trend_part, "ranging")
            else:
                self.assertEqual(trend_part, "neutral")
            if row["high_vol"]:
                self.assertTrue(label.endswith("high_vol"))
            elif row["low_vol"]:
                self.assertTrue(label.endswith("low_vol"))
            else:
                self.assertTrue(label.endswith("normal_vol"))

    def test_warmup_rows_labeled_warmup(self) -> None:
        labeled = self._labeled(transition_ohlcv(120))
        warmup = feature_warmup_bars(self.cfg)
        first = labeled.iloc[:warmup]
        self.assertTrue((first["regime_label"].astype(str) == WARMUP_LABEL).all())
        for col in ("trending", "ranging", "high_vol", "low_vol"):
            self.assertFalse(bool(first[col].any()))

    def test_classify_requires_feature_columns(self) -> None:
        with self.assertRaises(KeyError):
            classify_regimes(transition_ohlcv(10))

    def test_regime_config_validation(self) -> None:
        with self.assertRaises(ValueError):
            RegimeConfig(adx_trend_min=101.0)
        with self.assertRaises(ValueError):
            RegimeConfig(vol_percentile_low=80.0, vol_percentile_high=75.0)

    def test_distribution_and_transitions_consistent(self) -> None:
        labeled = self._labeled(transition_ohlcv(120))
        dist = regime_distribution(labeled)
        self.assertEqual(dist["valid_bars"] + dist["warmup_bars"], dist["total_bars"])
        pct_sum = sum(v["pct"] for v in dist["labels"].values())
        self.assertAlmostEqual(pct_sum, 100.0, places=2)
        for label in REGIME_LABELS:
            self.assertIn(label, dist["labels"])

        transitions = regime_transition_stats(labeled)
        for src, row in transitions["counts"].items():
            self.assertAlmostEqual(row.get(src, 0), 0, msg="self-transition tidak dihitung")
            probs = transitions["probabilities"][src]
            if sum(row.values()) > 0:
                self.assertAlmostEqual(sum(probs.values()), 1.0, places=3)

        runs = regime_run_lengths(labeled)
        self.assertTrue(runs)
        for stats in runs.values():
            self.assertGreaterEqual(stats["runs"], 1)
            self.assertGreaterEqual(stats["mean_bars"], 1.0)

        summary = regime_summary(labeled)
        self.assertIn("distribution", summary)
        json.dumps(summary)  # harus JSON-serializable


class Stage6ForwardReturnTests(unittest.TestCase):
    def setUp(self) -> None:
        self.df = make_ohlcv(300)

    def test_tail_nan_count(self) -> None:
        horizons = (1, 3, 6)
        fwd = forward_return_frame(self.df, horizons=horizons)
        for h in horizons:
            col = fwd[f"fwd_ret_{h}_pct"]
            self.assertEqual(int(col.isna().sum()), h)
        self.assertEqual(int(fwd["fwd_ret_1_pct"].notna().sum()), len(self.df) - 1)

    def test_next_open_base_definition(self) -> None:
        fwd = forward_return_frame(self.df, horizons=(1,), base="next_open")
        expected = (self.df["close"].shift(-1) / self.df["open"].shift(-1) - 1.0) * 100.0
        np.testing.assert_allclose(
            fwd["fwd_ret_1_pct"].to_numpy(),
            expected.to_numpy(),
            rtol=1e-12,
            atol=1e-12,
            equal_nan=True,
        )

    def test_close_base_definition(self) -> None:
        fwd = forward_return_frame(self.df, horizons=(3,), base="close")
        expected = (self.df["close"].shift(-3) / self.df["close"] - 1.0) * 100.0
        np.testing.assert_allclose(
            fwd["fwd_ret_3_pct"].to_numpy(),
            expected.to_numpy(),
            rtol=1e-12,
            atol=1e-12,
            equal_nan=True,
        )

    def test_invalid_base_and_horizon(self) -> None:
        with self.assertRaises(ValueError):
            forward_return_frame(self.df, horizons=(1,), base="nope")
        with self.assertRaises(ValueError):
            forward_return_frame(self.df, horizons=(0,))

    def test_chronological_segments_partition(self) -> None:
        segments = chronological_segments(103, n_segments=5)
        self.assertEqual(len(segments), 103)
        self.assertEqual(sorted(set(segments.tolist())), [0, 1, 2, 3, 4])
        self.assertTrue((np.diff(segments) >= 0).all())

    def test_forward_table_excludes_warmup(self) -> None:
        settings = make_settings_for()
        enriched = compute_regime_features(self.df, settings.strategy)
        labeled = classify_regimes(enriched)
        rows = forward_return_table(
            labeled, horizons=(1, 6), group_cols=("regime_label",)
        )
        groups = {row["group"]["regime_label"] for row in rows}
        self.assertNotIn(WARMUP_LABEL, groups)
        for row in rows:
            self.assertIn("ci_low", row)
            self.assertIn("effective_n", row)


class Stage6EdgeStatisticsTests(unittest.TestCase):
    def test_empty_values_insufficient(self) -> None:
        stats = describe_values([])
        self.assertEqual(stats["n"], 0)
        self.assertTrue(stats["insufficient_evidence"])
        self.assertEqual(stats["evidence"], EVIDENCE_INSUFFICIENT)

    def test_small_sample_insufficient(self) -> None:
        stats = describe_values([0.1, 0.2, 0.3])
        self.assertTrue(stats["insufficient_evidence"])

    def test_bootstrap_ci_brackets_mean(self) -> None:
        rng = np.random.default_rng(3)
        x = rng.normal(0.2, 1.0, 400)
        stats = describe_values(x, n_boot=300, seed=7)
        self.assertLess(stats["ci_low"], stats["ci_high"])
        self.assertGreaterEqual(stats["mean"], stats["ci_low"])
        self.assertLessEqual(stats["mean"], stats["ci_high"])
        for key in ("p5", "p25", "p50", "p75", "p95"):
            self.assertIn(key, stats["percentiles"])

    def test_effective_n_drops_with_autocorrelation(self) -> None:
        rng = np.random.default_rng(0)
        iid = rng.normal(size=2000)
        blocked = np.repeat(rng.normal(size=100), 20)
        eff_iid = effective_sample_size(iid)
        eff_block = effective_sample_size(blocked)
        self.assertIsNotNone(eff_iid)
        self.assertIsNotNone(eff_block)
        self.assertGreater(eff_iid, 0.7 * len(iid))
        self.assertLess(eff_block, 0.5 * len(blocked))

    def test_multiple_comparisons_monotone(self) -> None:
        raw = {"a": 0.01, "b": 0.04, "c": 0.5}
        bh = multiple_comparisons(raw, method="bh")
        bonf = multiple_comparisons(raw, method="bonferroni")
        self.assertEqual(bh["n_tests"], 3)
        for key in raw:
            self.assertGreaterEqual(bh["adjusted"][key], raw[key] - 1e-12)
            self.assertGreaterEqual(bonf["adjusted"][key], raw[key] - 1e-12)
        self.assertAlmostEqual(bh["adjusted"]["a"], 0.03, places=6)
        self.assertAlmostEqual(bonf["adjusted"]["c"], 1.0, places=6)
        with self.assertRaises(ValueError):
            multiple_comparisons(raw, method="unknown")

    def test_trade_statistics_empty(self) -> None:
        stats = trade_statistics(pd.DataFrame())
        self.assertTrue(stats["empty"])
        self.assertEqual(stats["n_trades"], 0)
        self.assertTrue(stats["insufficient_evidence"])


class Stage6SignalDecayTests(unittest.TestCase):
    def setUp(self) -> None:
        self.settings = make_settings_for()
        self.df = make_ohlcv(400, drift=0.0005)

    def _events(self, df: pd.DataFrame | None = None) -> pd.DataFrame:
        data = (df if df is not None else self.df).copy()
        data["entry_signal"] = False
        data.loc[data.index[200], "entry_signal"] = True
        data.loc[data.index[260], "entry_signal"] = True
        return build_event_profiles(data, "entry_signal", horizons=DECAY_HORIZONS)

    def test_missing_signal_column_raises(self) -> None:
        with self.assertRaises(KeyError):
            build_event_profiles(self.df, "tidak_ada")

    def test_event_profiles_have_expected_columns(self) -> None:
        events = self._events()
        self.assertEqual(len(events), 2)
        for h in (1, 3, 6):
            for prefix in ("fwd_ret", "mfe", "mae"):
                self.assertIn(f"{prefix}_{h}_pct", events.columns)
            for prefix in ("time_to_mfe", "time_to_mae"):
                self.assertIn(f"{prefix}_{h}", events.columns)

    def test_mfe_mae_bounds(self) -> None:
        events = self._events()
        for h in (1, 3, 6, 12):
            mfe = events[f"mfe_{h}_pct"].to_numpy()
            mae = events[f"mae_{h}_pct"].to_numpy()
            fwd = events[f"fwd_ret_{h}_pct"].to_numpy()
            self.assertTrue((mfe >= mae).all())
            self.assertTrue((mfe >= fwd - 1e-9).all())
            self.assertTrue((mae <= fwd + 1e-9).all())
            for val in events[f"time_to_mfe_{h}"]:
                self.assertGreaterEqual(int(val), 1)
                self.assertLessEqual(int(val), h)

    def test_event_entry_uses_next_open(self) -> None:
        events = self._events()
        self.assertEqual(int(events["event_index"].iloc[0]), 200)
        expected_entry = float(self.df["open"].iloc[201])
        self.assertAlmostEqual(float(events["entry_price"].iloc[0]), expected_entry)
        self.assertEqual(int(events["entry_ts"].iloc[0]), int(START_MS + 201 * HOUR_MS))

    def test_split_events_chronological_no_overlap(self) -> None:
        events = self._events()
        discovery, confirmation = split_events(events, discovery_ratio=0.5)
        self.assertEqual(len(discovery) + len(confirmation), len(events))
        self.assertLess(
            int(discovery["event_index"].max()),
            int(confirmation["event_index"].min()),
        )
        with self.assertRaises(ValueError):
            split_events(events, discovery_ratio=1.5)

    def test_summarize_decay_classification_in_allowed_set(self) -> None:
        events = self._events()
        summary = summarize_decay(events, horizons=(1, 3, 6, 12), n_boot=200, seed=7)
        allowed = {
            DECAY_IMMEDIATE,
            DECAY_IMPROVES,
            DECAY_NOT_SIGNIFICANT,
        }
        classification = summary["classification"]
        self.assertTrue(
            classification in allowed or classification.startswith("fades_after_")
        )
        self.assertEqual(summary["multiple_comparisons"]["method"], "bh")
        json.dumps(summary)


class Stage6CostModelTests(unittest.TestCase):
    def setUp(self) -> None:
        self.settings = make_settings_for()

    def test_default_round_trip(self) -> None:
        costs = CostAssumptions()
        self.assertAlmostEqual(costs.round_trip_pct, 0.3, places=6)

    def test_assumptions_from_settings(self) -> None:
        costs = assumptions_from_settings(self.settings)
        self.assertAlmostEqual(costs.fee_pct, 0.001)
        self.assertAlmostEqual(costs.slippage_pct, 0.0005)
        self.assertAlmostEqual(costs.round_trip_pct, 0.3, places=6)

    def test_cost_assumptions_validation(self) -> None:
        with self.assertRaises(ValueError):
            CostAssumptions(fee_pct=-0.1)
        with self.assertRaises(ValueError):
            CostAssumptions().scaled(-1.0, 1.0)

    def test_decompose_reconciles_broker_accounting(self) -> None:
        trades = sample_trades(100.0, 110.0)
        parts = decompose_trades(trades)
        residual = (
            parts["true_gross_pnl_usdt"]
            - parts["cost_total_usdt"]
            - parts["net_pnl_usdt"]
        )
        self.assertLess(abs(float(residual.iloc[0])), 1e-6)
        self.assertGreater(float(parts["true_gross_pnl_usdt"].iloc[0]), 0.0)
        self.assertGreater(float(parts["slippage_usdt"].iloc[0]), 0.0)
        self.assertGreater(float(parts["fees_usdt"].iloc[0]), 0.0)

    def test_decompose_requires_columns(self) -> None:
        with self.assertRaises(KeyError):
            decompose_trades(pd.DataFrame([{"entry_price": 1.0}]))

    def test_cost_summary_positive_edge(self) -> None:
        trades = sample_trades(100.0, 110.0)
        summary = cost_summary(trades, 10.0, 50.0)
        self.assertTrue(summary["gross_edge_positive"])
        self.assertIsNotNone(summary["cost_to_gross_edge"])
        self.assertGreater(summary["cost_to_gross_edge"], 0.0)
        self.assertAlmostEqual(summary["assumptions"]["round_trip_pct"], 0.3, places=6)

    def test_cost_summary_negative_edge_has_no_ratio(self) -> None:
        trades = sample_trades(110.0, 100.0)
        summary = cost_summary(trades, 10.0, 50.0)
        self.assertFalse(summary["gross_edge_positive"])
        self.assertIsNone(summary["cost_to_gross_edge"])

    def test_empty_trades_cost_summary(self) -> None:
        summary = cost_summary(pd.DataFrame(), 10.0, 0.0)
        self.assertEqual(summary["num_trades"], 0)
        self.assertEqual(summary["gross_return_pct"], 0.0)
        self.assertEqual(summary["turnover"], 0.0)

    def test_sensitivity_monotone_and_gross_constant(self) -> None:
        trades = sample_trades(100.0, 120.0)
        rows = sensitivity_analysis(
            trades,
            10.0,
            50.0,
            fee_multipliers=(0.5, 1.0, 2.0),
            slippage_multipliers=(0.5, 1.0, 2.0),
        )
        self.assertEqual(len(rows), 9)
        gross = {row["gross_return_pct"] for row in rows}
        self.assertEqual(len(gross), 1)
        low = next(
            r
            for r in rows
            if r["fee_multiplier"] == 0.5 and r["slippage_multiplier"] == 0.5
        )
        high = next(
            r
            for r in rows
            if r["fee_multiplier"] == 2.0 and r["slippage_multiplier"] == 2.0
        )
        self.assertGreater(low["net_return_pct"], high["net_return_pct"])
        self.assertGreater(
            high["cost_to_gross_edge"], low["cost_to_gross_edge"]
        )

    def test_volatility_scaled_slippage(self) -> None:
        self.assertAlmostEqual(
            volatility_scaled_slippage_pct(0.0005, None), 0.0005
        )
        self.assertAlmostEqual(
            volatility_scaled_slippage_pct(0.0005, 1.0, reference_atr_pct=0.5),
            0.001,
        )
        self.assertAlmostEqual(
            volatility_scaled_slippage_pct(0.0005, 100.0, reference_atr_pct=0.5),
            0.0015,
        )
        with self.assertRaises(ValueError):
            volatility_scaled_slippage_pct(-0.0001, 1.0)


class Stage6WalkForwardFoldTests(unittest.TestCase):
    def test_expanding_folds_are_chronological_and_contiguous(self) -> None:
        cfg = WalkForwardConfig(
            n_folds=3, mode="expanding", min_train_bars=200, test_bars=300
        )
        folds = make_walk_forward_folds(2000, "1h", cfg, purge_bars=10)
        self.assertEqual(len(folds), 3)
        for i, fold in enumerate(folds):
            self.assertEqual(fold.train_start, 0)
            self.assertEqual(fold.train_end, fold.test_start - 10)
            self.assertEqual(fold.purge_bars, 10)
            self.assertEqual(fold.test_bars, 300)
            if i > 0:
                self.assertEqual(fold.test_start, folds[i - 1].test_end)
                self.assertGreater(fold.train_bars, folds[i - 1].train_bars)

    def test_rolling_folds_have_fixed_train_window(self) -> None:
        cfg = WalkForwardConfig(
            n_folds=3, mode="rolling", min_train_bars=200, test_bars=300
        )
        folds = make_walk_forward_folds(2000, "1h", cfg, purge_bars=10)
        widths = [fold.train_bars for fold in folds[1:]]
        self.assertEqual(len(set(widths)), 1)
        self.assertLessEqual(folds[-1].test_end, 2000)

    def test_embargo_added_to_gap(self) -> None:
        cfg = WalkForwardConfig(
            n_folds=2,
            mode="expanding",
            min_train_bars=100,
            test_bars=200,
            purge_bars=10,
            embargo_bars=7,
        )
        folds = make_walk_forward_folds(1000, "1h", cfg)
        self.assertEqual(folds[0].purge_bars, 10)
        self.assertEqual(folds[0].embargo_bars, 7)
        self.assertEqual(folds[0].train_end, folds[0].test_start - 17)

    def test_explicit_purge_overrides_kwarg(self) -> None:
        cfg = WalkForwardConfig(
            n_folds=2,
            mode="expanding",
            min_train_bars=100,
            test_bars=200,
            purge_bars=5,
        )
        folds = make_walk_forward_folds(1000, "1h", cfg, purge_bars=50)
        self.assertEqual(folds[0].purge_bars, 5)

    def test_config_validation(self) -> None:
        with self.assertRaises(ValueError):
            WalkForwardConfig(n_folds=1)
        with self.assertRaises(ValueError):
            WalkForwardConfig(mode="random")
        with self.assertRaises(ValueError):
            WalkForwardConfig(test_bars=0)
        with self.assertRaises(ValueError):
            WalkForwardConfig(purge_bars=-1)
        with self.assertRaises(ValueError):
            WalkForwardConfig(embargo_bars=-1)

    def test_insufficient_data_raises(self) -> None:
        cfg = WalkForwardConfig(
            n_folds=3, mode="expanding", min_train_bars=500, test_bars=300
        )
        with self.assertRaises(ValueError):
            make_walk_forward_folds(600, "1h", cfg, purge_bars=10)

    def test_fold_dict_roundtrip(self) -> None:
        cfg = WalkForwardConfig(
            n_folds=2, mode="expanding", min_train_bars=100, test_bars=200
        )
        folds = make_walk_forward_folds(1000, "1h", cfg, purge_bars=5)
        data = folds[0].to_dict()
        self.assertEqual(data["train_bars"], data["train_end"] - data["train_start"])
        self.assertEqual(data["test_bars"], data["test_end"] - data["test_start"])
        self.assertEqual(data["purge_bars"], 5)


class Stage6HoldoutIsolationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.df = make_ohlcv(120)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_matching_hash_is_rejected(self) -> None:
        ledger = self.root / "ledger.json"
        ledger.write_text(json.dumps([{"sha256": dataset_hash(self.df)}]), encoding="utf-8")
        with self.assertRaises(ValueError):
            ensure_not_holdout(self.df, ledger)

    def test_non_matching_hash_passes(self) -> None:
        ledger = self.root / "ledger.json"
        ledger.write_text(json.dumps([{"sha256": "0" * 64}]), encoding="utf-8")
        ensure_not_holdout(self.df, ledger)  # tidak boleh raise

    def test_missing_ledger_passes(self) -> None:
        ensure_not_holdout(self.df, self.root / "tidak_ada.json")

    def test_invalid_ledger_json_passes(self) -> None:
        ledger = self.root / "ledger.json"
        ledger.write_text("{bukan json", encoding="utf-8")
        ensure_not_holdout(self.df, ledger)


class Stage6MultiTimeframeTests(unittest.TestCase):
    def test_resample_4h_alignment_and_aggregation(self) -> None:
        df = make_ohlcv(402)
        resampled = resample_ohlcv(df, "4h", source_timeframe="1h")
        self.assertEqual(len(resampled), 100)
        self.assertEqual(resampled.attrs["bars_per_bucket"], 4)
        self.assertEqual(resampled.attrs["dropped_partial_buckets"], 1)

        first = df.iloc[0:4]
        self.assertAlmostEqual(float(resampled["open"].iloc[0]), float(first["open"].iloc[0]))
        self.assertAlmostEqual(float(resampled["close"].iloc[0]), float(first["close"].iloc[-1]))
        self.assertAlmostEqual(float(resampled["high"].iloc[0]), float(first["high"].max()))
        self.assertAlmostEqual(float(resampled["low"].iloc[0]), float(first["low"].min()))
        self.assertAlmostEqual(float(resampled["volume"].iloc[0]), float(first["volume"].sum()))

    def test_resampled_timestamps_aligned_to_bucket_grid(self) -> None:
        df = make_ohlcv(400)
        resampled = resample_ohlcv(df, "4h", source_timeframe="1h")
        ts = resampled["timestamp"].to_numpy(dtype="int64")
        self.assertTrue((ts % (4 * HOUR_MS) == 0).all())
        self.assertTrue((np.diff(ts) == 4 * HOUR_MS).all())

    def test_resample_rejects_smaller_target(self) -> None:
        with self.assertRaises(ValueError):
            resample_ohlcv(make_ohlcv(50), "1h", source_timeframe="4h")


class Stage6ReproducibilityTests(unittest.TestCase):
    def test_repeated_runs_identical(self) -> None:
        settings = make_settings_for()
        df = make_ohlcv(300)
        features_a = compute_regime_features(df, settings.strategy)
        features_b = compute_regime_features(df, settings.strategy)
        pd.testing.assert_frame_equal(features_a, features_b)

        stats_a = describe_values(np.random.default_rng(5).normal(size=200), seed=7)
        stats_b = describe_values(np.random.default_rng(5).normal(size=200), seed=7)
        self.assertEqual(stats_a, stats_b)

        fwd_a = forward_return_frame(df, horizons=(1, 6))
        fwd_b = forward_return_frame(df, horizons=(1, 6))
        pd.testing.assert_frame_equal(fwd_a, fwd_b)

    def test_event_profiles_deterministic(self) -> None:
        df = make_ohlcv(300)
        df["entry_signal"] = False
        df.loc[df.index[100], "entry_signal"] = True
        first = build_event_profiles(df, "entry_signal", horizons=(1, 3, 6))
        second = build_event_profiles(df, "entry_signal", horizons=(1, 3, 6))
        pd.testing.assert_frame_equal(first, second)


if __name__ == "__main__":
    unittest.main()
