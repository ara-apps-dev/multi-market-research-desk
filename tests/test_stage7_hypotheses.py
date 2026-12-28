"""Test Tahap 7: hipotesis pasar & konfirmasi edge independen (RESEARCH ONLY).

Modul riset tidak diubah agar test lulus; test mengikuti API publiknya.
Mencakup 13 area wajib: data leakage, lookahead bias, chronological integrity,
deterministic results, holdout protection, hypothesis freeze, sample-size
validation, statistical calculation, multiple-testing correction, cost
sensitivity, research isolation, production files unchanged, live trading
disabled.
"""

from __future__ import annotations

import dataclasses
import unittest
from pathlib import Path

import numpy as np
import pandas as pd

from core.config import Settings
from core.paths import PROJECT_ROOT
from research.stage7 import render_confirmation, render_markdown, run_stage7
from research.stage7_hypotheses import (
    STATUS_EXPLORATORY_ONLY,
    STATUS_INSUFFICIENT_EVIDENCE,
    STATUS_NOT_SUPPORTED,
    HypothesisSpec,
    apply_multiple_testing,
    build_frozen_ledger,
    canonical_json,
    cost_sensitivity_table,
    default_hypotheses,
    describe_horizon,
    finalize_results,
    hac_max_lag,
    minimum_detectable_effect,
    ols_hac_slope,
    overreaction_events,
    resolve_status,
    round_trip_pct,
    run_hypothesis_tests,
    session_drift_observations,
    verify_frozen,
    weekend_pairs,
)
from tests.helpers import HOUR_MS, START_MS, make_ohlcv, make_settings


def _frame(n: int, *, seed: int = 7, drift: float = 0.0, vol: float = 0.004) -> pd.DataFrame:
    df = make_ohlcv(n=n, start_price=30_000.0, drift=drift, vol=vol, seed=seed)
    df["timestamp"] = START_MS + np.arange(n, dtype="int64") * HOUR_MS
    return df


def _fake_result(**overrides) -> dict:
    base = {
        "id": "H7-1",
        "n_observations": 1200,
        "min_samples": 1000,
        "primary": {"effect": 0.05, "hac_se": 0.02, "p_value": 0.001},
        "p_adjusted": 0.001,
        "expected_sign": 1,
        "extras": {},
    }
    base.update(overrides)
    return base


class TestNoLookaheadAndLeakage(unittest.TestCase):
    """Area 1-2: data leakage & lookahead bias."""

    def test_session_truncation_invariance(self):
        df = _frame(24 * 20)
        full = session_drift_observations(df)
        # Potong tepat di akhir hari ke-10 (indeks 9).
        cut = 24 * 10
        part = session_drift_observations(df.iloc[:cut].reset_index(drop=True))
        day = full["date"].iloc[9]
        row_full = full[full["date"] == day].iloc[0]
        row_part = part[part["date"] == day].iloc[0]
        for col in ("asia", "europe", "us"):
            self.assertAlmostEqual(row_full[col], row_part[col], places=10)

    def test_session_ignores_missing_bar(self):
        df = _frame(24 * 5).drop(index=3).reset_index(drop=True)
        obs = session_drift_observations(df)
        # Hari pertama kehilangan satu bar di sesi Asia (jam 03) -> tidak lengkap.
        first = obs.iloc[0]
        self.assertFalse(bool(first["complete"]))
        self.assertTrue(np.isnan(first["asia"]))

    def test_overreaction_event_alignment(self):
        df = _frame(2000, vol=0.01)
        events = overreaction_events(df, horizon_bars=72, entry_offset_bars=1, event_gap_bars=24)
        self.assertGreater(len(events), 0)
        for _, ev in events.iterrows():
            self.assertEqual(int(ev["entry_idx"]), int(ev["signal_idx"]) + 1)
            self.assertEqual(int(ev["exit_idx"]), int(ev["signal_idx"]) + 72)
        sig = events["signal_idx"].to_numpy()
        if len(sig) > 1:
            self.assertTrue(np.all(np.diff(sig) >= 24))

    def test_overreaction_truncation_invariance(self):
        df = _frame(2000, vol=0.01)
        events = overreaction_events(df)
        cut = int(events["exit_idx"].max()) + 1 if len(events) else 1000
        part = overreaction_events(df.iloc[:cut].reset_index(drop=True))
        cols = ["signal_idx", "side", "entry_idx", "exit_idx", "fwd_pct"]
        a = events[events["exit_idx"] < cut][cols].reset_index(drop=True)
        b = part[part["exit_idx"] < cut][cols].reset_index(drop=True)
        pd.testing.assert_frame_equal(a, b, check_dtype=False)

    def test_quantile_thresholds_use_past_only(self):
        """Lonjakan besar di masa depan tidak boleh mengubah ambang masa lalu."""
        df = _frame(1200)
        base = _frame(1200)
        # Ubah bar terakhir menjadi lonjakan ekstrem (masa depan).
        df.loc[df.index[-1], "close"] = df["close"].iloc[-2] * 3.0
        df.loc[df.index[-1], "high"] = df["close"].iloc[-1]
        e_base = overreaction_events(base, quantile_window=720, lookback_bars=24)
        e_mod = overreaction_events(df, quantile_window=720, lookback_bars=24)
        # Hanya event dengan exit_idx < n-1 yang tidak tersentuh bar masa depan.
        common = min(len(e_base), len(e_mod))
        for i in range(common):
            if int(e_base["exit_idx"].iloc[i]) < len(base) - 1:
                self.assertAlmostEqual(
                    float(e_base["q_high_pct"].iloc[i]),
                    float(e_mod["q_high_pct"].iloc[i]),
                    places=8,
                )

    def test_weekend_pair_alignment(self):
        df = _frame(24 * 21)
        pairs = weekend_pairs(df)
        self.assertGreaterEqual(len(pairs), 2)
        for _, row in pairs.iterrows():
            sat = df.iloc[int(row["sat_idx"])]
            sun = df.iloc[int(row["sun_idx"])]
            expected_w = (sun["close"] / sat["open"] - 1.0) * 100.0
            self.assertAlmostEqual(float(row["W_pct"]), expected_w, places=8)
            mon_open = df.iloc[int(row["mon_open_idx"])]
            mon_close = df.iloc[int(row["mon_close_idx"])]
            expected_m = (mon_close["close"] / mon_open["open"] - 1.0) * 100.0
            self.assertAlmostEqual(float(row["M_pct"]), expected_m, places=8)


class TestChronologyAndDeterminism(unittest.TestCase):
    """Area 3-4: chronological integrity & deterministic results."""

    def test_segments_chronological(self):
        df = _frame(24 * 200, vol=0.006)
        hyps = default_hypotheses(session_min_days=30, event_min_per_tail=20, weekend_min_weeks=10)
        results = run_hypothesis_tests(df, hyps, n_boot=100, seed=7)
        for r in results:
            seg = r["segments"]
            if seg.get("values"):
                self.assertEqual(len(seg["values"]), 5)

    def test_deterministic_same_seed(self):
        df = _frame(2500, vol=0.006)
        hyps = default_hypotheses(session_min_days=30, event_min_per_tail=20, weekend_min_weeks=10)
        a = run_hypothesis_tests(df, hyps, n_boot=150, seed=11)
        b = run_hypothesis_tests(df, hyps, n_boot=150, seed=11)
        self.assertEqual(canonical_json(a), canonical_json(b))

    def test_ledger_deterministic_frozen_at(self):
        df = _frame(24 * 10)
        hyps = default_hypotheses()
        one = build_frozen_ledger(df, hyps, seed=7)
        two = build_frozen_ledger(df, hyps, seed=7)
        self.assertEqual(one["frozen_at_utc"], two["frozen_at_utc"])
        self.assertEqual(one["hypotheses"], two["hypotheses"])
        expected = pd.Timestamp(int(df["timestamp"].iloc[-1]), unit="ms", tz="UTC").isoformat()
        self.assertEqual(one["frozen_at_utc"], expected)


class TestHoldoutAndFreeze(unittest.TestCase):
    """Area 5-6: holdout protection & hypothesis freeze."""

    def test_verify_frozen_rejects_changed_spec(self):
        df = _frame(24 * 10)
        hyps = default_hypotheses()
        ledger = build_frozen_ledger(df, hyps)
        verify_frozen(ledger, hyps)  # tidak raise

        original = hyps[0]
        changed = HypothesisSpec(
            id=original.id,
            version=original.version,
            title=original.title,
            null=original.null,
            alternative=original.alternative,
            expected_sign=original.expected_sign,
            horizon_bars=original.horizon_bars + 1,  # ubah parameter beku
            min_samples=original.min_samples,
            params=original.params,
            costs=original.costs,
            acceptance=original.acceptance,
            rejection=original.rejection,
        )
        with self.assertRaises(ValueError):
            verify_frozen(ledger, [changed])

    def test_holdout_hash_rejected(self):
        from research.research_walk_forward import ensure_not_holdout
        from market_data.storage import dataset_hash
        import json
        import tempfile

        df = _frame(24 * 5)
        ledger_path = Path(tempfile.mkdtemp()) / "holdout.json"
        ledger_path.write_text(
            json.dumps([{"sha256": dataset_hash(df), "bars": len(df)}]), encoding="utf-8"
        )
        with self.assertRaises(ValueError):
            ensure_not_holdout(df, ledger_path)

    def test_run_stage7_holdout_guard(self):
        import json
        import tempfile
        from market_data.storage import dataset_hash

        tmp = Path(tempfile.mkdtemp())
        df = _frame(24 * 8)
        ledger_path = tmp / "holdout.json"
        ledger_path.write_text(
            json.dumps([{"sha256": dataset_hash(df), "bars": len(df)}]), encoding="utf-8"
        )
        settings = make_settings(tmp)
        with self.assertRaises(ValueError):
            run_stage7(settings, df, ledger_path=ledger_path, n_boot=50)


class TestStatisticsAndStatus(unittest.TestCase):
    """Area 7-9: sample-size, statistical calculation, multiple testing."""

    def test_hac_lag_respects_horizon(self):
        self.assertGreaterEqual(hac_max_lag(35, 72), 72)
        self.assertGreaterEqual(hac_max_lag(35_039, 8), 8)

    def test_mde_monotonic_and_none(self):
        self.assertIsNone(minimum_detectable_effect(0.0))
        self.assertIsNone(minimum_detectable_effect(None))
        self.assertLess(minimum_detectable_effect(0.01), minimum_detectable_effect(0.10))

    def test_ols_slope_recovery(self):
        rng = np.random.default_rng(3)
        x = rng.normal(0.0, 1.0, 500)
        y = 2.0 * x + 1.0 + rng.normal(0.0, 0.05, 500)
        fit = ols_hac_slope(x, y)
        self.assertAlmostEqual(fit["slope"], 2.0, delta=0.05)
        self.assertAlmostEqual(fit["intercept"], 1.0, delta=0.05)
        self.assertGreater(fit["correlation"], 0.99)

    def test_describe_horizon_mean_matches(self):
        values = np.array([0.1, -0.2, 0.3, 0.05, -0.01] * 20)
        out = describe_horizon(values, 8, n_boot=100, seed=7)
        self.assertAlmostEqual(out["mean"], float(values.mean()), places=10)

    def test_sample_size_insufficient(self):
        result = _fake_result(n_observations=10, min_samples=1000, p_adjusted=0.001)
        status, _ = resolve_status(result)
        self.assertEqual(status, STATUS_INSUFFICIENT_EVIDENCE)

    def test_direction_reversal_not_supported(self):
        result = _fake_result(
            n_observations=1200, min_samples=1000, p_adjusted=0.01,
            primary={"effect": -0.5, "hac_se": 0.02, "p_value": 0.001},
        )
        status, _ = resolve_status(result, forward_available=False)
        self.assertEqual(status, STATUS_NOT_SUPPORTED)

    def test_significant_dev_is_exploratory_only(self):
        result = _fake_result(
            n_observations=1200, min_samples=1000, p_adjusted=0.01,
            primary={"effect": 0.5, "hac_se": 0.02, "p_value": 0.001},
        )
        status, _ = resolve_status(result, forward_available=False)
        self.assertEqual(status, STATUS_EXPLORATORY_ONLY)

    def test_effect_below_mde_is_insufficient(self):
        result = _fake_result(
            n_observations=1200, min_samples=1000, p_adjusted=0.5,
            primary={"effect": 0.01, "hac_se": 10.0, "p_value": 0.9},
        )
        status, _ = resolve_status(result)
        self.assertEqual(status, STATUS_INSUFFICIENT_EVIDENCE)

    def test_effect_above_mde_not_significant(self):
        result = _fake_result(
            n_observations=1200, min_samples=1000, p_adjusted=0.5,
            primary={"effect": 1.0, "hac_se": 0.1, "p_value": 0.9},
        )
        status, _ = resolve_status(result)
        self.assertEqual(status, STATUS_NOT_SUPPORTED)

    def test_multiple_testing_adjustment(self):
        results = [
            {"id": "H7-1", "primary": {"p_value": 0.01}},
            {"id": "H7-2", "primary": {"p_value": 0.04}},
            {"id": "H7-3", "primary": {"p_value": 0.20}},
        ]
        mt = apply_multiple_testing(results, alpha=0.05)
        self.assertEqual(mt["method"], "bh")
        for r in results:
            self.assertGreaterEqual(r["p_adjusted"], r["p_raw"] - 1e-12)
        self.assertTrue(results[0]["rejected_multiple"])
        self.assertFalse(results[2]["rejected_multiple"])


class TestCostSensitivity(unittest.TestCase):
    """Area 10: cost sensitivity."""

    def test_round_trip_value(self):
        self.assertAlmostEqual(round_trip_pct(0.001, 0.0005), 0.30, places=10)

    def test_net_decreases_with_multiplier(self):
        table = cost_sensitivity_table(0.5, 0.3, multipliers=(1.0, 1.5, 2.0, 3.0))
        self.assertAlmostEqual(table["1x"]["net_pct"], 0.2, places=10)
        self.assertAlmostEqual(table["2x"]["net_pct"], -0.1, places=10)
        self.assertTrue(table["1x"]["positive"])
        self.assertFalse(table["2x"]["positive"])

    def test_finalize_attaches_net_ci(self):
        df = _frame(2500, vol=0.006)
        hyps = default_hypotheses(session_min_days=30, event_min_per_tail=20, weekend_min_weeks=10)
        results = run_hypothesis_tests(df, hyps, n_boot=100, seed=7)
        finalized = finalize_results(results, round_trip=0.3)
        for r in finalized["results"]:
            self.assertIn("net_ci_low_pct", r["costs"])
            self.assertIn("net_ci_low_positive", r["costs"])
            self.assertIn("status", r)


class TestIsolationAndProductionSafety(unittest.TestCase):
    """Area 11-13: research isolation, production files, live disabled."""

    def test_no_production_imports_in_research_modules(self):
        forbidden = (
            "from execution",
            "import execution",
            "from strategies",
            "import strategies",
            "from risk",
            "import risk",
            "ccxt",
            "lightgbm",
            "broker",
        )
        for rel in ("research/stage7.py", "research/stage7_hypotheses.py"):
            text = (PROJECT_ROOT / rel).read_text(encoding="utf-8")
            for token in forbidden:
                self.assertNotIn(token, text, msg=f"{rel} mengimpor {token!r}")

    def test_live_trading_guard(self):
        import tempfile

        tmp = Path(tempfile.mkdtemp())
        settings = make_settings(tmp)
        live = dataclasses.replace(
            settings,
            runtime=dataclasses.replace(settings.runtime, live_trading_enabled=True),
        )
        with self.assertRaises(ValueError):
            run_stage7(live, _frame(24 * 8), ledger_path=tmp / "l.json", n_boot=50)

    def test_production_config_values_unchanged(self):
        settings = make_settings(Path("/tmp"))
        self.assertFalse(settings.runtime.live_trading_enabled)
        self.assertFalse(settings.ml.enabled)
        self.assertAlmostEqual(settings.backtest.fee_pct, 0.001)
        self.assertAlmostEqual(settings.backtest.slippage_pct, 0.0005)

    def test_run_stage7_does_not_mutate_settings(self):
        import tempfile

        tmp = Path(tempfile.mkdtemp())
        settings = make_settings(tmp)
        before = dataclasses.asdict(settings)
        report = run_stage7(settings, _frame(24 * 12), ledger_path=tmp / "l.json", n_boot=50, seed=7)
        after = dataclasses.asdict(settings)
        self.assertEqual(before, after)
        self.assertEqual(report.label, "RESEARCH ONLY")
        self.assertFalse(report.data_integrity["holdout_data_read"])
        self.assertEqual(report.verdict["live_status"], "NOT_VALIDATED_FOR_LIVE")

    def test_render_markdown_has_required_answers(self):
        import tempfile

        tmp = Path(tempfile.mkdtemp())
        settings = make_settings(tmp)
        report = run_stage7(settings, _frame(24 * 20, vol=0.006), ledger_path=tmp / "l.json", n_boot=50, seed=7)
        md = render_markdown(report)
        self.assertIn("NOT VALIDATED FOR LIVE TRADING", md)
        self.assertIn("Sepuluh pertanyaan wajib", md)
        for n in range(1, 11):
            self.assertIn(f"{n}_", md)

    def test_render_confirmation_declares_no_confirmation(self):
        import tempfile

        tmp = Path(tempfile.mkdtemp())
        settings = make_settings(tmp)
        report = run_stage7(settings, _frame(24 * 20, vol=0.006), ledger_path=tmp / "l.json", n_boot=50, seed=7)
        md = render_confirmation(report)
        self.assertIn("HYPOTHESIS CONFIRMATION REPORT", md)
        self.assertIn("NOT VALIDATED FOR LIVE TRADING", md)
        self.assertIn("`NOT_AVAILABLE`", md)
        self.assertIn("Holdout Stage 4 dibuka: `False`", md)
        self.assertIn("tidak ada klaim konfirmasi", md)
        self.assertNotIn("Status konfirmasi: `CONFIRMED", md)
        self.assertIn("Tidak ada hipotesis yang berstatus `CONFIRMED_PREDICTIVE_VALUE`", md)
        for hid in ("H7-1", "H7-2", "H7-3"):
            self.assertIn(hid, md)

    def test_confirmation_is_deterministic(self):
        import tempfile

        tmp = Path(tempfile.mkdtemp())
        settings = make_settings(tmp)
        frame = _frame(24 * 20, vol=0.006)
        a = render_confirmation(run_stage7(settings, frame, ledger_path=tmp / "a.json", n_boot=50, seed=7))
        b = render_confirmation(run_stage7(settings, frame, ledger_path=tmp / "b.json", n_boot=50, seed=7))
        self.assertEqual(a, b)


if __name__ == "__main__":
    unittest.main()
