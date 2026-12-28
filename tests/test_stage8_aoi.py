"""Phase C.2 — Multi-Timeframe AOI Mapping Validation (Stage 8).

Cakupan terotorisasi: validasi engine AOI yang sudah ada (``analysis/aoi.py``)
sebagai fondasi peta AOI independen per timeframe (H1/M15/M5/M1). Hanya
riset/analisis/visualisasi: tidak ada order, eksekusi, live/paper trading,
ML, atau algoritma AOI baru.

Area validasi:
A. AOI detection (tipe terimplementasi, bias, tidak fabricate tanpa bukti)
B. AOI geometry/identity (field, batas lebar, ID deterministik, urutan)
C. AOI lifecycle (FRESH/TESTED/USED/INVALIDATED, touch, freshness)
D. Nearest AOI contract (predicate eligibility, ranking, batas harga)
E. Multi-timeframe mapping (peta independen per TF, agregasi snapshot)
F. Multi-timeframe confluence (inspeksi kapabilitas yang ada)
G. Temporal correctness (tanpa lookahead, as-of reproducibility)
H. Determinism & edge cases

Semua fixture sintetis dan deterministik; tanpa jaringan.
"""

from __future__ import annotations

import json
import math
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
import pandas as pd

from analysis import aoi as aoi_module
from analysis import opportunity as opportunity_module
from analysis import warnings as warnings_module
from analysis.aoi import AOIReport, generate_aois
from analysis.mtf import DISPLAY, MTF_TIMEFRAMES, TF_MS, iso_utc
from analysis.snapshot import MAX_AOIS_PER_TF
from analysis.stage8 import build_diagnostic, run_analysis
from analysis.structure import analyze_structure
from forward.manifest import partition_path
from market_data.storage import save_ohlcv
from tests.helpers import START_MS, make_ohlcv

_REQUIRED_FIELDS = {
    "id",
    "timeframe",
    "display_timeframe",
    "type",
    "bias",
    "upper",
    "lower",
    "mid",
    "created_at",
    "created_at_utc",
    "source_event",
    "reason",
    "strength_score",
    "freshness",
    "touch_count",
    "status",
    "width_atr",
    "invalidation",
}
_OPTIONAL_FIELDS = {"leg_atr", "pivots", "equal_kind"}
_ALLOWED_FIELDS = _REQUIRED_FIELDS | _OPTIONAL_FIELDS


def _frame(highs, lows, closes, tf: str = "1h") -> pd.DataFrame:
    highs_arr = np.asarray(highs, dtype="float64")
    lows_arr = np.asarray(lows, dtype="float64")
    closes_arr = np.asarray(closes, dtype="float64")
    n = len(highs_arr)
    return pd.DataFrame(
        {
            "timestamp": START_MS + np.arange(n, dtype="int64") * TF_MS[tf],
            "open": closes_arr,
            "high": highs_arr,
            "low": lows_arr,
            "close": closes_arr,
            "volume": np.full(n, 1.0),
        }
    )


def _ts(index: int, tf: str = "1h") -> int:
    return START_MS + index * TF_MS[tf]


def _flat(n: int = 40, price: float = 100.0, spread: float = 1.0, tf: str = "1h") -> pd.DataFrame:
    return _frame(
        [price + spread] * n,
        [price - spread] * n,
        [price] * n,
        tf=tf,
    )


def _equal_highs_frame() -> pd.DataFrame:
    df = _flat()
    df.loc[5, "high"] = 105.0
    df.loc[15, "high"] = 105.0
    return df


def _equal_lows_frame() -> pd.DataFrame:
    df = _flat()
    df.loc[5, "low"] = 95.0
    df.loc[15, "low"] = 95.0
    return df


def _demand_frame() -> pd.DataFrame:
    n = 44
    highs = [100.4] * n
    lows = [99.6] * n
    closes = [100.0] * n
    for i in range(10, 21):
        close = 100.0 + (i - 10) * 0.6
        closes[i] = close
        highs[i] = close + 0.4
        lows[i] = close - 0.4
    lows[10] = 99.0
    highs[20] = 107.0
    for i in range(21, n):
        closes[i] = 106.0
        highs[i] = 106.4
        lows[i] = 105.6
    return _frame(highs, lows, closes)


def _supply_frame() -> pd.DataFrame:
    n = 44
    highs = [100.4] * n
    lows = [99.6] * n
    closes = [100.0] * n
    for i in range(10, 21):
        close = 100.0 - (i - 10) * 0.6
        closes[i] = close
        highs[i] = close + 0.4
        lows[i] = close - 0.4
    highs[10] = 101.0
    lows[20] = 93.0
    for i in range(21, n):
        closes[i] = 94.0
        highs[i] = 94.4
        lows[i] = 93.6
    return _frame(highs, lows, closes)


def _breakout_retest_frame() -> pd.DataFrame:
    highs = [101.0] * 40
    lows = [99.0] * 40
    closes = [100.0] * 40
    highs[25] = 103.0
    closes[25] = 103.0
    highs[26] = 102.5
    lows[26] = 100.5
    closes[26] = 102.0
    for i in range(27, 40):
        highs[i] = 103.0
        lows[i] = 101.5
        closes[i] = 102.0
    return _frame(highs, lows, closes)


def _pullback_frame() -> pd.DataFrame:
    n = 40
    highs = [101.0] * n
    lows = [99.0] * n
    closes = [100.0] * n
    lows[10] = 95.0
    for i in range(11, 21):
        close = 100.0 + (i - 10) * 0.6
        closes[i] = close
        highs[i] = close + 0.1
        lows[i] = close - 0.1
    highs[20] = 107.0
    closes[20] = 106.0
    for i in range(30, n):
        closes[i] = 102.5
        highs[i] = 102.7
        lows[i] = 102.3
    return _frame(highs, lows, closes)


def _potential_reversal_frame() -> pd.DataFrame:
    n = 45
    highs = [101.0] * n
    lows = [99.0] * n
    closes = [100.0] * n
    highs[5] = 105.0
    lows[12] = 95.0
    highs[20] = 110.0
    lows[27] = 97.0
    highs[35] = 106.0
    return _frame(highs, lows, closes)


def _used_support_frame() -> pd.DataFrame:
    # Equal lows 95 di bar 5 & 15 -> SUPPORT cluster dibuat di bar 8.
    # Bar 20..23 kembali menyentuh 95 (>=3 touch setelah creation) -> USED.
    df = _flat()
    for idx in (5, 15, 20, 21, 22, 23):
        df.loc[idx, "low"] = 95.0
    return df


def _invalidated_demand_frame() -> pd.DataFrame:
    # Demand frame (lower 99) dengan bar terakhir close 90 -> menembus margin.
    df = _demand_frame()
    df.loc[len(df) - 1, ["open", "high", "low", "close"]] = [90.0, 94.4, 89.6, 90.0]
    return df


_FIXTURES = {
    "equal_highs": _equal_highs_frame,
    "equal_lows": _equal_lows_frame,
    "demand": _demand_frame,
    "supply": _supply_frame,
    "breakout_retest": _breakout_retest_frame,
    "pullback": _pullback_frame,
    "potential_reversal": _potential_reversal_frame,
    "used_support": _used_support_frame,
    "invalidated_demand": _invalidated_demand_frame,
}


def _zones(df: pd.DataFrame, tf: str = "1h") -> AOIReport:
    structure = analyze_structure(df, tf)
    return generate_aois(df, structure)


def _zone_of(report: AOIReport, zone_type: str) -> dict[str, object]:
    matches = [zone for zone in report.zones if zone["type"] == zone_type]
    if len(matches) != 1:
        raise AssertionError(
            f"expected exactly 1 {zone_type} zone, got {len(matches)}: "
            f"{[zone['type'] for zone in report.zones]}"
        )
    return matches[0]


class AOIFixtureValidityTests(unittest.TestCase):
    """Semua fixture sintetis memenuhi envelope OHLCV yang valid."""

    def test_fixtures_have_valid_ohlcv_envelope_and_spacing(self) -> None:
        for name, builder in _FIXTURES.items():
            with self.subTest(fixture=name):
                df = builder()
                self.assertGreater(len(df), 0)
                numeric = df[["open", "high", "low", "close", "volume"]].to_numpy(
                    dtype="float64"
                )
                self.assertTrue(np.isfinite(numeric).all())
                self.assertTrue((df["high"] >= df[["open", "close"]].max(axis=1)).all())
                self.assertTrue((df["low"] <= df[["open", "close"]].min(axis=1)).all())
                self.assertTrue((df["high"] >= df["low"]).all())
                self.assertTrue((df["volume"] >= 0).all())
                stamps = df["timestamp"].to_numpy(dtype="int64")
                self.assertTrue((np.diff(stamps) == TF_MS["1h"]).all())
                self.assertTrue((np.diff(stamps) > 0).all())


class AOIDetectionTests(unittest.TestCase):
    """Area A: AOI detection."""

    def test_all_implemented_zone_types_are_generated(self) -> None:
        cases = [
            ("DEMAND", _demand_frame),
            ("SUPPLY", _supply_frame),
            ("SUPPORT", _equal_lows_frame),
            ("RESISTANCE", _equal_highs_frame),
            ("BREAKOUT_RETEST", _breakout_retest_frame),
            ("LIQUIDITY", _equal_highs_frame),
            ("PULLBACK_CONTINUATION", _pullback_frame),
            ("POTENTIAL_REVERSAL", _potential_reversal_frame),
        ]
        for zone_type, builder in cases:
            with self.subTest(zone_type=zone_type):
                report = _zones(builder())
                zone = _zone_of(report, zone_type)
                self.assertEqual(zone["type"], zone_type)

    def test_detected_types_are_limited_to_implemented_set(self) -> None:
        implemented = {
            "DEMAND",
            "SUPPLY",
            "SUPPORT",
            "RESISTANCE",
            "BREAKOUT_RETEST",
            "LIQUIDITY",
            "PULLBACK_CONTINUATION",
            "POTENTIAL_REVERSAL",
        }
        for name, builder in _FIXTURES.items():
            with self.subTest(fixture=name):
                report = _zones(builder())
                for zone in report.zones:
                    self.assertIn(zone["type"], implemented)

    def test_bias_matches_zone_direction_contract(self) -> None:
        expected = [
            ("DEMAND", _demand_frame, "BULLISH"),
            ("SUPPLY", _supply_frame, "BEARISH"),
            ("SUPPORT", _equal_lows_frame, "BULLISH"),
            ("RESISTANCE", _equal_highs_frame, "BEARISH"),
            ("BREAKOUT_RETEST", _breakout_retest_frame, "BULLISH"),
            ("LIQUIDITY", _equal_highs_frame, "BEARISH"),
            ("LIQUIDITY", _equal_lows_frame, "BULLISH"),
            ("PULLBACK_CONTINUATION", _pullback_frame, "BULLISH"),
            ("POTENTIAL_REVERSAL", _potential_reversal_frame, "BEARISH"),
        ]
        for zone_type, builder, bias in expected:
            with self.subTest(zone_type=zone_type, fixture=builder.__name__):
                report = _zones(builder())
                zone = _zone_of(report, zone_type)
                self.assertEqual(zone["bias"], bias)

    def test_potential_reversal_requires_trend_weakening(self) -> None:
        # Fixture reversal punya pola LH+HL (MIXED) -> weakening True.
        structure = analyze_structure(_potential_reversal_frame(), "1h")
        self.assertTrue(structure.trend["weakening"])
        report = generate_aois(_potential_reversal_frame(), structure)
        self.assertEqual(len([z for z in report.zones if z["type"] == "POTENTIAL_REVERSAL"]), 1)
        # Fixture pullback adalah tren UP murni (HH+HL) -> tidak ada POTENTIAL_REVERSAL.
        clean = _zones(_pullback_frame())
        self.assertEqual(
            [z for z in clean.zones if z["type"] == "POTENTIAL_REVERSAL"], []
        )

    def test_empty_frame_does_not_fabricate_zones(self) -> None:
        empty = _frame([], [], [])
        structure = analyze_structure(empty, "1h")
        report = generate_aois(empty, structure)
        self.assertEqual(structure.atr, 0.0)
        self.assertEqual(report.zones, [])
        self.assertEqual(report.timeframe, "1h")
        self.assertEqual(report.atr, 0.0)

    def test_zero_atr_flat_market_does_not_fabricate_zones(self) -> None:
        df = _frame([100.0] * 40, [100.0] * 40, [100.0] * 40)
        structure = analyze_structure(df, "1h")
        report = generate_aois(df, structure)
        self.assertEqual(structure.atr, 0.0)
        self.assertEqual(report.zones, [])
        self.assertEqual(report.atr, 0.0)

    def test_short_history_below_pivot_window_does_not_fabricate_zones(self) -> None:
        # 1h butuh 2*k+1 = 7 bar untuk satu pivot (k=3) dan 14 bar untuk ATR;
        # dengan 6 bar belum ada swing maupun ATR yang valid.
        df = _frame([102.0] * 6, [98.0] * 6, [100.0] * 6)
        structure = analyze_structure(df, "1h")
        self.assertEqual(structure.atr, 0.0)
        self.assertEqual(structure.swings, [])
        report = generate_aois(df, structure)
        self.assertEqual(report.zones, [])
        self.assertEqual(report.count_before_dedupe, 0)

    def test_single_pivot_does_not_fabricate_cluster_or_leg_zones(self) -> None:
        highs = [100.0] * 20
        lows = [99.0] * 20
        closes = [100.0] * 20
        highs[5] = 105.0
        df = _frame(highs, lows, closes)
        structure = analyze_structure(df, "1h")
        self.assertEqual(len(structure.swings), 1)
        self.assertEqual(generate_aois(df, structure).zones, [])

    def test_flat_market_without_pivots_or_breakouts_has_no_zones(self) -> None:
        df = _flat(n=40)
        structure = analyze_structure(df, "1h")
        self.assertGreater(structure.atr, 0.0)
        self.assertEqual(structure.swings, [])
        self.assertEqual(structure.events_of("BREAKOUT"), [])
        self.assertEqual(generate_aois(df, structure).zones, [])

    def test_liquidity_zones_come_from_equal_ohlcv_levels_only(self) -> None:
        # Level equal highs 105 dibentuk dari dua swing high OHLCV, bukan data order book.
        report = _zones(_equal_highs_frame())
        liquidity = _zone_of(report, "LIQUIDITY")
        self.assertEqual(liquidity["source_event"], "equal:high")
        self.assertEqual(liquidity["equal_kind"], "high")
        self.assertIn("equal high", str(liquidity["reason"]).lower())
        # Tidak ada klaim institusional / order book / footprint pada metadata zona.
        forbidden = ("institution", "order book", "orderbook", "footprint", "smart money")
        for zone in report.zones:
            text = f"{zone['source_event']} {zone['reason']}".lower()
            for word in forbidden:
                self.assertNotIn(word, text)
        # Modul menyatakan batas data OHLCV secara eksplisit.
        doc = (aoi_module.__doc__ or "").lower()
        self.assertIn("institusional", doc)
        self.assertIn("order book", doc)


class AOIGeometryIdentityTests(unittest.TestCase):
    """Area B: AOI geometry and identity."""

    def test_required_fields_present_and_no_unexpected_fields(self) -> None:
        for name, builder in _FIXTURES.items():
            report = _zones(builder())
            self.assertGreater(len(report.zones), 0, msg=name)
            for zone in report.zones:
                with self.subTest(fixture=name, zone=zone.get("id")):
                    keys = set(zone.keys())
                    self.assertTrue(_REQUIRED_FIELDS <= keys, msg=keys)
                    self.assertEqual(keys - _ALLOWED_FIELDS, set())

    def test_geometry_invariants_hold_for_every_zone(self) -> None:
        for name, builder in _FIXTURES.items():
            df = builder()
            structure = analyze_structure(df, "1h")
            report = generate_aois(df, structure)
            bar_stamps = set(int(s) for s in df["timestamp"])
            for zone in report.zones:
                with self.subTest(fixture=name, zone=zone["id"]):
                    lower = float(zone["lower"])
                    upper = float(zone["upper"])
                    mid = float(zone["mid"])
                    width_atr = float(zone["width_atr"])
                    self.assertLessEqual(lower, upper)
                    self.assertAlmostEqual(mid, (lower + upper) / 2.0, places=7)
                    self.assertTrue(
                        all(
                            math.isfinite(float(v))
                            for v in (
                                lower,
                                upper,
                                mid,
                                width_atr,
                                zone["strength_score"],
                                zone["freshness"],
                                zone["touch_count"],
                            )
                        )
                    )
                    self.assertGreaterEqual(width_atr, 0.10 - 1e-9)
                    self.assertLessEqual(width_atr, 2.5 + 1e-9)
                    self.assertAlmostEqual(
                        width_atr, (upper - lower) / report.atr, places=3
                    )
                    self.assertIsInstance(zone["strength_score"], int)
                    self.assertGreaterEqual(zone["strength_score"], 0)
                    self.assertLessEqual(zone["strength_score"], 100)
                    self.assertIsInstance(zone["touch_count"], int)
                    self.assertGreaterEqual(zone["touch_count"], 0)
                    self.assertIsInstance(zone["freshness"], int)
                    self.assertGreaterEqual(zone["freshness"], 0)
                    self.assertIn(int(zone["created_at"]), bar_stamps)
                    self.assertEqual(zone["created_at_utc"], iso_utc(int(zone["created_at"])))
                    self.assertEqual(zone["timeframe"], "1h")
                    self.assertEqual(zone["display_timeframe"], DISPLAY["1h"])
                    self.assertEqual(zone["display_timeframe"], "H1")
                    self.assertTrue(str(zone["source_event"]))
                    self.assertTrue(str(zone["reason"]))
                    self.assertIn(zone["status"], {"FRESH", "TESTED", "USED", "INVALIDATED"})

    def test_liquidity_zone_geometry_matches_equal_level_rule(self) -> None:
        report = _zones(_equal_highs_frame())
        zone = _zone_of(report, "LIQUIDITY")
        atr = report.atr
        # Level equal highs = 105.0; band likuiditas = +/-0.10 x ATR.
        self.assertAlmostEqual(float(zone["upper"]), 105.0 + 0.10 * atr, places=7)
        self.assertAlmostEqual(float(zone["lower"]), 105.0 - 0.10 * atr, places=7)
        self.assertAlmostEqual(float(zone["mid"]), 105.0, places=7)
        self.assertEqual(zone["width_atr"], 0.2)
        self.assertEqual(zone["created_at"], _ts(18))
        self.assertEqual(zone["source_event"], "equal:high")
        self.assertEqual(zone["strength_score"], 45 + 2 * 6 + 20)
        self.assertEqual(zone["touch_count"], 0)
        self.assertEqual(zone["status"], "FRESH")
        self.assertEqual(zone["freshness"], 39 - 18)
        invalidation = zone["invalidation"]
        self.assertEqual(invalidation["type"], "close_above")
        self.assertAlmostEqual(
            float(invalidation["price"]),
            float(zone["upper"]) + 0.20 * atr,
            places=7,
        )

    def test_support_resistance_geometry_matches_pivot_cluster_rule(self) -> None:
        report = _zones(_equal_highs_frame())
        zone = _zone_of(report, "RESISTANCE")
        atr = report.atr
        self.assertAlmostEqual(float(zone["upper"]), 105.0 + 0.10 * atr, places=7)
        self.assertAlmostEqual(float(zone["lower"]), 105.0 - 0.10 * atr, places=7)
        self.assertAlmostEqual(float(zone["mid"]), 105.0, places=7)
        self.assertEqual(zone["width_atr"], 0.2)
        self.assertEqual(zone["created_at"], _ts(8))
        self.assertEqual(zone["source_event"], "pivot_cluster")
        self.assertEqual(zone["pivots"], 2)
        self.assertEqual(zone["strength_score"], 40 + 2 * 8 + 20)
        self.assertEqual(zone["touch_count"], 1)
        self.assertEqual(zone["status"], "TESTED")
        self.assertEqual(zone["freshness"], 39 - 8)
        invalidation = zone["invalidation"]
        self.assertEqual(invalidation["type"], "close_above")
        self.assertAlmostEqual(
            float(invalidation["price"]),
            float(zone["upper"]) + 0.20 * atr,
            places=7,
        )

    def test_leg_zones_geometry_matches_base_and_invalidation_rule(self) -> None:
        for builder, zone_type, expected_bias, expected_upper, expected_lower in (
            (_demand_frame, "DEMAND", "BULLISH", 100.4, 99.0),
            (_supply_frame, "SUPPLY", "BEARISH", 101.0, 99.6),
        ):
            with self.subTest(zone_type=zone_type):
                report = _zones(builder())
                zone = _zone_of(report, zone_type)
                atr = report.atr
                self.assertEqual(zone["bias"], expected_bias)
                self.assertAlmostEqual(float(zone["upper"]), expected_upper, places=7)
                self.assertAlmostEqual(float(zone["lower"]), expected_lower, places=7)
                self.assertAlmostEqual(
                    float(zone["mid"]), (expected_upper + expected_lower) / 2.0, places=7
                )
                self.assertEqual(zone["created_at"], _ts(10))
                self.assertEqual(zone["source_event"], "leg:10-20")
                self.assertEqual(zone["leg_atr"], round((107.0 - 99.0) / atr, 4))
                self.assertEqual(zone["leg_atr"], round((101.0 - 93.0) / atr, 4))
                self.assertEqual(zone["status"], "TESTED")
                self.assertEqual(zone["touch_count"], 2)
                self.assertEqual(zone["freshness"], 43 - 10)
                invalidation = zone["invalidation"]
                if expected_bias == "BULLISH":
                    self.assertEqual(invalidation["type"], "close_below")
                    expected_price = float(zone["lower"]) - 0.20 * atr
                else:
                    self.assertEqual(invalidation["type"], "close_above")
                    expected_price = float(zone["upper"]) + 0.20 * atr
                self.assertAlmostEqual(float(invalidation["price"]), expected_price, places=7)

    def test_breakout_retest_geometry_and_metadata(self) -> None:
        report = _zones(_breakout_retest_frame())
        zone = _zone_of(report, "BREAKOUT_RETEST")
        atr = report.atr
        # Level channel 20-bar sebelum breakout = 101.0; band retest +/-0.15 x ATR.
        self.assertAlmostEqual(float(zone["upper"]), 101.0 + 0.15 * atr, places=7)
        self.assertAlmostEqual(float(zone["lower"]), 101.0 - 0.15 * atr, places=7)
        self.assertEqual(zone["width_atr"], 0.3)
        self.assertEqual(zone["created_at"], _ts(25))
        self.assertEqual(zone["source_event"], "1h:BREAKOUT:1704157200000:0")
        self.assertEqual(zone["strength_score"], 50 + 20 + 10)
        self.assertEqual(zone["status"], "TESTED")
        self.assertEqual(zone["touch_count"], 2)
        self.assertEqual(zone["freshness"], 39 - 25)

    def test_pullback_continuation_geometry_matches_fibonacci_rule(self) -> None:
        report = _zones(_pullback_frame())
        zone = _zone_of(report, "PULLBACK_CONTINUATION")
        leg_high, leg_low = 107.0, 95.0
        leg = leg_high - leg_low
        # Retracement 50-61.8% dari leg 95 -> 107.
        self.assertAlmostEqual(float(zone["upper"]), leg_high - 0.50 * leg, places=7)
        self.assertAlmostEqual(float(zone["lower"]), leg_high - 0.618 * leg, places=7)
        self.assertEqual(zone["created_at"], _ts(39))
        self.assertEqual(zone["source_event"], "pullback")
        self.assertEqual(zone["strength_score"], 55 + 20)
        self.assertEqual(zone["status"], "FRESH")
        self.assertEqual(zone["touch_count"], 0)
        self.assertEqual(zone["freshness"], 0)

    def test_potential_reversal_geometry_uses_last_extreme_and_atr_margin(self) -> None:
        report = _zones(_potential_reversal_frame())
        zone = _zone_of(report, "POTENTIAL_REVERSAL")
        atr = report.atr
        # Swing ekstrem terakhir = HIGH index 35 harga 106; confirmed k=3 -> bar 38.
        self.assertAlmostEqual(float(zone["mid"]), 106.0, places=7)
        self.assertAlmostEqual(float(zone["upper"]), 106.0 + 0.15 * atr, places=7)
        self.assertAlmostEqual(float(zone["lower"]), 106.0 - 0.15 * atr, places=7)
        self.assertEqual(zone["width_atr"], 0.3)
        self.assertEqual(zone["created_at"], _ts(38))
        self.assertEqual(zone["source_event"], "trend_weakening")
        self.assertEqual(zone["strength_score"], 40 + 20)
        self.assertEqual(zone["status"], "FRESH")
        self.assertEqual(zone["touch_count"], 0)
        self.assertEqual(zone["freshness"], 44 - 38)

    def test_ids_are_unique_formatted_and_consistent_with_fields(self) -> None:
        for name, builder in _FIXTURES.items():
            report = _zones(builder())
            ids = [zone["id"] for zone in report.zones]
            self.assertEqual(len(ids), len(set(ids)), msg=name)
            for idx, zone in enumerate(report.zones):
                with self.subTest(fixture=name, zone=zone["id"]):
                    parts = str(zone["id"]).split("-")
                    self.assertEqual(len(parts), 4)
                    tf, zone_type, created_at, order = parts
                    self.assertEqual(tf, "1h")
                    self.assertEqual(zone_type, zone["type"])
                    self.assertEqual(int(created_at), int(zone["created_at"]))
                    self.assertEqual(int(order), idx)

    def test_zones_sorted_by_strength_then_recency(self) -> None:
        for name, builder in _FIXTURES.items():
            report = _zones(builder())
            keys = [
                (int(zone["strength_score"]), int(zone["created_at"]))
                for zone in report.zones
            ]
            expected = sorted(keys, key=lambda item: (-item[0], -item[1]))
            self.assertEqual(keys, expected, msg=name)

    def test_generation_is_deterministic_on_identical_input(self) -> None:
        for name, builder in _FIXTURES.items():
            with self.subTest(fixture=name):
                first = _zones(builder())
                second = _zones(builder())
                self.assertEqual(
                    json.dumps(first.zones, sort_keys=True, default=str),
                    json.dumps(second.zones, sort_keys=True, default=str),
                )
                self.assertEqual(first.atr, second.atr)
                self.assertEqual(first.count_before_dedupe, second.count_before_dedupe)

    def test_summary_reflects_zone_contract(self) -> None:
        report = _zones(_equal_highs_frame())
        summary = report.summary()
        self.assertEqual(summary["timeframe"], "1h")
        self.assertEqual(summary["display_timeframe"], "H1")
        self.assertEqual(summary["atr"], round(report.atr, 8))
        self.assertEqual(summary["zones"], len(report.zones))
        self.assertEqual(summary["active"], len(report.active()))
        self.assertEqual(summary["counts"], {"LIQUIDITY": 1, "RESISTANCE": 1})


class AOILifecycleTests(unittest.TestCase):
    """Area C: AOI lifecycle — touch, freshness, status, invalidation."""

    def test_touches_counted_only_from_created_at(self) -> None:
        # Equal highs 105 di bar 5 & 15 menyentuh band likuiditas, tetapi
        # zona dibuat di bar 18 (confirmed swing kedua) -> touch_count 0.
        report = _zones(_equal_highs_frame())
        liquidity = _zone_of(report, "LIQUIDITY")
        self.assertEqual(liquidity["created_at"], _ts(18))
        self.assertEqual(liquidity["touch_count"], 0)
        self.assertEqual(liquidity["status"], "FRESH")

    def test_freshness_equals_bars_since_creation(self) -> None:
        cases = [
            (_equal_highs_frame, "LIQUIDITY", 18, 40 - 1 - 18),
            (_demand_frame, "DEMAND", 10, 44 - 1 - 10),
            (_pullback_frame, "PULLBACK_CONTINUATION", 39, 0),
            (_breakout_retest_frame, "BREAKOUT_RETEST", 25, 40 - 1 - 25),
        ]
        for builder, zone_type, created_idx, expected_freshness in cases:
            with self.subTest(zone_type=zone_type):
                report = _zones(builder())
                zone = _zone_of(report, zone_type)
                self.assertEqual(zone["created_at"], _ts(created_idx))
                self.assertEqual(zone["freshness"], expected_freshness)
                self.assertEqual(zone["freshness"], len(builder()) - 1 - created_idx)

    def test_status_fresh_when_zero_touches(self) -> None:
        report = _zones(_pullback_frame())
        zone = _zone_of(report, "PULLBACK_CONTINUATION")
        self.assertEqual(zone["touch_count"], 0)
        self.assertEqual(zone["status"], "FRESH")

    def test_status_tested_when_one_or_two_touches(self) -> None:
        resistance = _zone_of(_zones(_equal_highs_frame()), "RESISTANCE")
        self.assertEqual(resistance["touch_count"], 1)
        self.assertEqual(resistance["status"], "TESTED")
        demand = _zone_of(_zones(_demand_frame()), "DEMAND")
        self.assertEqual(demand["touch_count"], 2)
        self.assertEqual(demand["status"], "TESTED")

    def test_status_used_when_more_than_two_touches(self) -> None:
        report = _zones(_used_support_frame())
        support = _zone_of(report, "SUPPORT")
        # Touch setelah creation (bar 8): bar 15, 20, 21, 22, 23 -> 5.
        self.assertEqual(support["touch_count"], 5)
        self.assertEqual(support["status"], "USED")

    def test_invalidated_zone_when_final_close_beyond_margin(self) -> None:
        report = _zones(_invalidated_demand_frame())
        demand = _zone_of(report, "DEMAND")
        margin = 0.20 * report.atr
        self.assertLess(90.0, float(demand["lower"]) - margin)
        self.assertEqual(demand["status"], "INVALIDATED")
        self.assertNotIn(demand["id"], [z["id"] for z in report.active()])
        self.assertIn(demand["id"], [z["id"] for z in report.by_bias("BULLISH")])
        self.assertEqual(report.summary()["active"], len(report.zones) - 1)

    def test_invalidation_boundary_is_strict(self) -> None:
        atr = 3.0
        margin = 0.20 * atr
        times = np.array([_ts(0), _ts(1)], dtype="int64")

        def finalized(bias: str, close: float) -> dict[str, object]:
            df = pd.DataFrame(
                {
                    "timestamp": times,
                    "open": [100.0, close],
                    "high": [101.0, close + 1.0],
                    "low": [99.0, close - 1.0],
                    "close": [100.0, close],
                }
            )
            zone = {
                "bias": bias,
                "lower": 100.0,
                "upper": 110.0,
                "created_at": int(times[0]),
                "strength_score": 50,
                "status": "FRESH",
            }
            aoi_module._finalize(df, [zone], None, atr)
            return zone

        # BULLISH: invalid hanya jika close < lower - margin (strict).
        self.assertEqual(finalized("BULLISH", 100.0 - margin)["status"], "TESTED")
        self.assertEqual(
            finalized("BULLISH", 100.0 - margin - 0.01)["status"], "INVALIDATED"
        )
        # BEARISH: invalid hanya jika close > upper + margin (strict).
        self.assertEqual(finalized("BEARISH", 110.0 + margin)["status"], "TESTED")
        self.assertEqual(
            finalized("BEARISH", 110.0 + margin + 0.01)["status"], "INVALIDATED"
        )

    def test_status_is_evaluated_on_final_close_not_historical_path(self) -> None:
        # Close sempat jatuh di bawah margin lalu pulih; _finalize menilai
        # kondisi pada close terakhir saja (tidak ada log transisi historis).
        df = _demand_frame()
        df.loc[30, ["open", "high", "low", "close"]] = [90.0, 94.4, 89.6, 90.0]
        report = _zones(df)
        demand = _zone_of(report, "DEMAND")
        self.assertGreater(float(df["close"].iloc[-1]), float(demand["lower"]))
        self.assertNotEqual(demand["status"], "INVALIDATED")

    def test_invalidation_price_matches_bias_margin(self) -> None:
        for name, builder in _FIXTURES.items():
            report = _zones(builder())
            for zone in report.zones:
                with self.subTest(fixture=name, zone=zone["id"]):
                    margin = 0.20 * report.atr
                    invalidation = zone["invalidation"]
                    if zone["bias"] == "BULLISH":
                        self.assertEqual(invalidation["type"], "close_below")
                        expected = float(zone["lower"]) - margin
                    else:
                        self.assertEqual(invalidation["type"], "close_above")
                        expected = float(zone["upper"]) + margin
                    self.assertAlmostEqual(
                        float(invalidation["price"]), expected, places=6
                    )

    def test_only_implemented_lifecycle_statuses_are_emitted(self) -> None:
        emitted = set()
        for builder in _FIXTURES.values():
            for zone in _zones(builder()).zones:
                emitted.add(str(zone["status"]))
        self.assertLessEqual(emitted, {"FRESH", "TESTED", "USED", "INVALIDATED"})
        # Status yang tidak diimplementasikan tidak boleh muncul.
        for unsupported in ("REJECTED", "MITIGATED", "EXPIRED"):
            self.assertNotIn(unsupported, emitted)
        # Fixture mencakup seluruh status terimplementasi.
        self.assertEqual(emitted, {"FRESH", "TESTED", "USED", "INVALIDATED"})


def _nearest_report(
    zones: list[dict[str, object]], atr: float = 10.0
) -> AOIReport:
    return AOIReport(timeframe="1h", atr=atr, zones=zones)


def _nearest_zone(
    zone_id: str,
    bias: str,
    lower: float,
    upper: float,
    status: str = "FRESH",
) -> dict[str, object]:
    return {
        "id": zone_id,
        "bias": bias,
        "lower": lower,
        "upper": upper,
        "status": status,
    }


class AOINearestContractTests(unittest.TestCase):
    """Area D: kontrak nearest() yang disetujui (bukan containment/trigger)."""

    def test_bullish_requires_lower_le_price(self) -> None:
        zone = _nearest_zone("bull", "BULLISH", 100.0, 110.0)
        report = _nearest_report([zone])
        self.assertIsNone(report.nearest(99.99, "BULLISH"))
        self.assertIs(report.nearest(100.0, "BULLISH"), zone)
        self.assertIs(report.nearest(105.0, "BULLISH"), zone)
        self.assertIs(report.nearest(110.0, "BULLISH"), zone)
        # Harga di atas zona tetap eligible (predicate bukan containment).
        self.assertIs(report.nearest(115.0, "BULLISH"), zone)

    def test_bearish_requires_upper_ge_price(self) -> None:
        zone = _nearest_zone("bear", "BEARISH", 100.0, 110.0)
        report = _nearest_report([zone])
        self.assertIsNone(report.nearest(110.01, "BEARISH"))
        self.assertIs(report.nearest(110.0, "BEARISH"), zone)
        self.assertIs(report.nearest(105.0, "BEARISH"), zone)
        self.assertIs(report.nearest(100.0, "BEARISH"), zone)
        # Harga di bawah zona tetap eligible (predicate bukan containment).
        self.assertIs(report.nearest(95.0, "BEARISH"), zone)

    def test_invalidated_zone_is_excluded(self) -> None:
        zone = _nearest_zone("dead", "BULLISH", 100.0, 110.0, status="INVALIDATED")
        report = _nearest_report([zone])
        self.assertEqual(report.active(), [])
        self.assertIsNone(report.nearest(105.0, "BULLISH"))

    def test_direction_mismatch_and_unknown_direction_return_none(self) -> None:
        zone = _nearest_zone("bull", "BULLISH", 100.0, 110.0)
        report = _nearest_report([zone])
        self.assertIsNone(report.nearest(105.0, "BEARISH"))
        self.assertIsNone(report.nearest(105.0, "NEUTRAL"))

    def test_empty_report_returns_none(self) -> None:
        report = _nearest_report([])
        self.assertIsNone(report.nearest(105.0, "BULLISH"))
        self.assertIsNone(report.nearest(105.0, "BEARISH"))

    def test_selects_minimum_distance_candidate(self) -> None:
        far = _nearest_zone("far", "BULLISH", 100.0, 105.0)
        near = _nearest_zone("near", "BULLISH", 100.0, 115.0)
        report = _nearest_report([far, near])
        self.assertIs(report.nearest(120.0, "BULLISH"), near)

    def test_overlapping_zones_tie_breaks_to_first_active_order(self) -> None:
        first = _nearest_zone("first", "BULLISH", 100.0, 110.0)
        second = _nearest_zone("second", "BULLISH", 104.0, 108.0)
        report = _nearest_report([first, second])
        # Keduanya berisi harga -> distance 0.0 -> pemenang urutan pertama.
        self.assertIs(report.nearest(106.0, "BULLISH"), first)

    def test_equal_distance_tie_breaks_to_first_active_order(self) -> None:
        first = _nearest_zone("first", "BULLISH", 100.0, 105.0)
        second = _nearest_zone("second", "BULLISH", 100.0, 105.0)
        report = _nearest_report([first, second])
        self.assertIs(report.nearest(110.0, "BULLISH"), first)

    def test_max_distance_atr_filter_includes_exact_limit_boundary(self) -> None:
        zone = _nearest_zone("zone", "BULLISH", 100.0, 105.0)
        # Harga 115 -> distance 10.
        report = _nearest_report([zone], atr=10.0)
        self.assertIs(report.nearest(115.0, "BULLISH", max_distance_atr=1.0), zone)
        self.assertIsNone(report.nearest(115.0, "BULLISH", max_distance_atr=0.99))

    def test_max_distance_filter_is_skipped_when_atr_is_zero(self) -> None:
        zone = _nearest_zone("zone", "BULLISH", 100.0, 105.0)
        report = _nearest_report([zone], atr=0.0)
        self.assertIs(
            report.nearest(500.0, "BULLISH", max_distance_atr=0.0), zone
        )

    def test_distance_helper_contract(self) -> None:
        zone = _nearest_zone("zone", "BULLISH", 100.0, 110.0)
        self.assertEqual(aoi_module._distance_to(105.0, zone), 0.0)
        self.assertEqual(aoi_module._distance_to(100.0, zone), 0.0)
        self.assertEqual(aoi_module._distance_to(110.0, zone), 0.0)
        self.assertEqual(aoi_module._distance_to(115.0, zone), 5.0)
        self.assertEqual(aoi_module._distance_to(95.0, zone), 5.0)

    def test_nearest_on_generated_reports(self) -> None:
        demand_report = _zones(_demand_frame())
        demand = _zone_of(demand_report, "DEMAND")
        # BULLISH: harga di bawah lower tidak eligible.
        bullish_below = [
            z
            for z in demand_report.active()
            if z["bias"] == "BULLISH" and float(z["lower"]) <= 98.5
        ]
        if not bullish_below:
            self.assertIsNone(demand_report.nearest(98.5, "BULLISH"))
        found_bullish = demand_report.nearest(106.0, "BULLISH")
        self.assertIsNotNone(found_bullish)
        self.assertEqual(found_bullish["bias"], "BULLISH")
        self.assertTrue(any(z["id"] == demand["id"] for z in demand_report.active()))

        equal_report = _zones(_equal_highs_frame())
        bearish = [
            z for z in equal_report.active() if z["bias"] == "BEARISH"
        ]
        self.assertGreater(len(bearish), 0)
        found = equal_report.nearest(104.5, "BEARISH")
        self.assertIsNotNone(found)
        self.assertEqual(found["bias"], "BEARISH")
        # Harga di atas seluruh upper tidak memenuhi predicate BEARISH.
        self.assertIsNone(equal_report.nearest(200.0, "BEARISH"))

    def test_nearest_eligibility_is_not_trigger_confirmation(self) -> None:
        # eligible hanya berarti lower <= price (BULLISH); zone TESTED/USED
        # maupun harga di atas zona tetap eligible tanpa klaim entry trigger.
        zone = _nearest_zone("used", "BULLISH", 100.0, 110.0, status="USED")
        report = _nearest_report([zone])
        self.assertIs(report.nearest(150.0, "BULLISH"), zone)


_COMPACT_ZONE_KEYS = {
    "timeframe",
    "id",
    "type",
    "bias",
    "lower",
    "upper",
    "mid",
    "strength_score",
    "status",
    "touch_count",
}
_PIPELINE_ZONE_COUNTS = {"1h": 23, "15m": 14, "5m": 15, "1m": 8}
_PIPELINE_ACTIVE_TOTALS = {"1h": 16, "15m": 12, "5m": 11, "1m": 6}
_PIPELINE_SNAPSHOT_COUNTS = {"1h": 10, "15m": 10, "5m": 10, "1m": 6}
_PIPELINE_ACTIVE_COUNTS = {
    "1h": {
        "BREAKOUT_RETEST": 4,
        "LIQUIDITY": 2,
        "POTENTIAL_REVERSAL": 1,
        "RESISTANCE": 8,
        "SUPPORT": 1,
    },
    "15m": {
        "BREAKOUT_RETEST": 3,
        "LIQUIDITY": 2,
        "PULLBACK_CONTINUATION": 1,
        "RESISTANCE": 3,
        "SUPPORT": 3,
    },
    "5m": {
        "BREAKOUT_RETEST": 2,
        "PULLBACK_CONTINUATION": 1,
        "RESISTANCE": 3,
        "SUPPORT": 5,
    },
    "1m": {"BREAKOUT_RETEST": 5, "RESISTANCE": 1},
}
_SHIFT_MS = 3 * 86_400_000


def _rescaled(df: pd.DataFrame, tf: str) -> pd.DataFrame:
    out = df.copy()
    out["timestamp"] = START_MS + np.arange(len(out), dtype="int64") * TF_MS[tf]
    return out


def _zones_json(report: AOIReport) -> str:
    return json.dumps(report.zones, sort_keys=True, default=str)


def _compact_zone_projection(zone: dict[str, object]) -> dict[str, object]:
    return {key: zone[key] for key in sorted(_COMPACT_ZONE_KEYS)}


def _write_mtf_forward(data_dir: Path, bars: int = 300) -> None:
    for idx, tf in enumerate(MTF_TIMEFRAMES):
        df = make_ohlcv(n=bars, seed=7 + idx)
        df["timestamp"] = START_MS + np.arange(bars, dtype="int64") * TF_MS[tf]
        save_ohlcv(df, partition_path(data_dir, "BTC/USDT", tf, START_MS))


def _prefix_violations(df: pd.DataFrame) -> list[str]:
    stamps = df["timestamp"].to_numpy(dtype="int64")
    lows = df["low"].to_numpy(dtype="float64")
    highs = df["high"].to_numpy(dtype="float64")
    closes = df["close"].to_numpy(dtype="float64")
    problems: list[str] = []
    previous: dict[tuple[object, ...], dict[str, object]] = {}
    for length in range(1, len(df) + 1):
        report = _zones(df.iloc[:length])
        current: dict[tuple[object, ...], dict[str, object]] = {}
        last = length - 1
        for zone in report.zones:
            key = (zone["type"], zone["bias"], int(zone["created_at"]))
            current[key] = zone
            created_at = int(zone["created_at"])
            if created_at > int(stamps[last]):
                problems.append(f"L={length} future created_at {key}")
                continue
            created_index = int(
                np.searchsorted(stamps[:length], created_at, side="left")
            )
            if int(zone["freshness"]) != last - created_index:
                problems.append(f"L={length} freshness {key}")
            invalidation_price = float(zone["invalidation"]["price"])
            if zone["bias"] == "BULLISH":
                invalid = closes[last] < invalidation_price
            else:
                invalid = closes[last] > invalidation_price
            touched = (
                last >= created_index
                and lows[last] <= float(zone["upper"])
                and highs[last] >= float(zone["lower"])
            )
            touch = int(zone["touch_count"])
            expected_status = (
                "INVALIDATED"
                if invalid
                else ("FRESH" if touch == 0 else ("TESTED" if touch <= 2 else "USED"))
            )
            if zone["status"] != expected_status:
                problems.append(
                    f"L={length} status {key} {zone['status']} != {expected_status}"
                )
            prev = previous.get(key)
            if prev is not None:
                if int(zone["freshness"]) != int(prev["freshness"]) + 1:
                    problems.append(f"L={length} freshness step {key}")
                expected_touch = int(prev["touch_count"]) + (1 if touched else 0)
                if touch != expected_touch:
                    problems.append(f"L={length} touch step {key} {touch} != {expected_touch}")
        previous = current
    return problems


def _assert_shift_invariant(
    case: unittest.TestCase,
    original: list[dict[str, object]],
    moved: list[dict[str, object]],
    shift: int,
) -> None:
    case.assertEqual(len(original), len(moved))
    skip = {"id", "created_at", "created_at_utc", "source_event"}
    for before, after in zip(original, moved):
        created_before = int(before["created_at"])
        created_after = int(after["created_at"])
        case.assertEqual(created_after - created_before, shift)
        case.assertEqual(after["created_at_utc"], iso_utc(created_after))
        case.assertEqual(
            after["id"], before["id"].replace(str(created_before), str(created_after))
        )
        case.assertEqual(
            after["source_event"],
            before["source_event"].replace(str(created_before), str(created_after)),
        )
        case.assertEqual(
            {key: value for key, value in after.items() if key not in skip},
            {key: value for key, value in before.items() if key not in skip},
        )


class AOIMultiTimeframeMappingTests(unittest.TestCase):
    """Area E: OHLCV yang sama dipetakan independen ke tiap timeframe."""

    def test_same_ohlcv_maps_to_each_timeframe_with_tf_scoped_identity(self) -> None:
        expected_strength = {"1h": 85, "15m": 80, "5m": 75, "1m": 70}
        expected_display = {"1h": "H1", "15m": "M15", "5m": "M5", "1m": "M1"}
        projections = {}
        for tf in MTF_TIMEFRAMES:
            with self.subTest(timeframe=tf):
                df = _rescaled(_demand_frame(), tf)
                report = _zones(df, tf)
                self.assertEqual(report.timeframe, tf)
                self.assertEqual(len(report.zones), 1)
                zone = report.zones[0]
                self.assertEqual(zone["type"], "DEMAND")
                self.assertEqual(zone["bias"], "BULLISH")
                self.assertEqual(zone["timeframe"], tf)
                self.assertEqual(zone["display_timeframe"], DISPLAY[tf])
                self.assertEqual(zone["display_timeframe"], expected_display[tf])
                self.assertEqual(zone["id"], f"{tf}-DEMAND-{_ts(10, tf)}-0")
                self.assertEqual(int(zone["created_at"]), _ts(10, tf))
                self.assertEqual(zone["created_at_utc"], iso_utc(_ts(10, tf)))
                self.assertAlmostEqual(float(zone["lower"]), 99.0, places=7)
                self.assertAlmostEqual(float(zone["upper"]), 100.4, places=7)
                self.assertEqual(zone["status"], "TESTED")
                self.assertEqual(zone["touch_count"], 2)
                self.assertEqual(zone["freshness"], 33)
                self.assertEqual(zone["strength_score"], expected_strength[tf])
                summary = report.summary()
                self.assertEqual(
                    summary,
                    {
                        "timeframe": tf,
                        "display_timeframe": DISPLAY[tf],
                        "atr": 0.83054681,
                        "zones": 1,
                        "active": 1,
                        "counts": {"DEMAND": 1},
                    },
                )
                strip = {
                    "timeframe",
                    "display_timeframe",
                    "id",
                    "created_at",
                    "created_at_utc",
                    "strength_score",
                }
                projections[tf] = {
                    key: value for key, value in zone.items() if key not in strip
                }
        # Selain identitas & bobot TF, geometri/lifecycle identik lintas TF.
        self.assertEqual(len({_zones_json_from_zone(v) for v in projections.values()}), 1)

    def test_strength_weight_decreases_for_lower_timeframes(self) -> None:
        strengths = {}
        for tf in MTF_TIMEFRAMES:
            report = _zones(_rescaled(_demand_frame(), tf), tf)
            strengths[tf] = int(report.zones[0]["strength_score"])
        self.assertEqual(strengths, {"1h": 85, "15m": 80, "5m": 75, "1m": 70})
        ordered = [strengths[tf] for tf in MTF_TIMEFRAMES]
        self.assertTrue(all(a > b for a, b in zip(ordered, ordered[1:])))


def _zones_json_from_zone(zone: dict[str, object]) -> str:
    return json.dumps(zone, sort_keys=True, default=str)


class AOIMultiTimeframePipelineTests(unittest.TestCase):
    """Area E: agregasi peta AOI per timeframe pada pipeline MTF penuh."""

    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = TemporaryDirectory()
        cls.data_dir = Path(cls._tmp.name)
        _write_mtf_forward(cls.data_dir)
        cls.result = run_analysis(
            cls.data_dir,
            "BTC/USDT",
            generated_at="2026-12-18T00:00:00+00:00",
        )

    @classmethod
    def tearDownClass(cls) -> None:
        cls._tmp.cleanup()

    def test_pipeline_builds_independent_report_per_timeframe(self) -> None:
        self.assertEqual(set(self.result.aois), set(MTF_TIMEFRAMES))
        for tf in MTF_TIMEFRAMES:
            with self.subTest(timeframe=tf):
                report = self.result.aois[tf]
                self.assertEqual(report.timeframe, tf)
                self.assertEqual(len(report.zones), _PIPELINE_ZONE_COUNTS[tf])
                self.assertEqual(len(report.active()), _PIPELINE_ACTIVE_TOTALS[tf])
                summary = report.summary()
                self.assertEqual(summary["timeframe"], tf)
                self.assertEqual(summary["display_timeframe"], DISPLAY[tf])
                self.assertEqual(summary["zones"], _PIPELINE_ZONE_COUNTS[tf])
                self.assertEqual(summary["active"], _PIPELINE_ACTIVE_TOTALS[tf])

    def test_zone_ids_are_unique_and_timeframe_scoped(self) -> None:
        seen: set[str] = set()
        for tf in MTF_TIMEFRAMES:
            report = self.result.aois[tf]
            for index, zone in enumerate(report.zones):
                with self.subTest(zone=zone["id"]):
                    self.assertEqual(zone["timeframe"], tf)
                    self.assertEqual(zone["display_timeframe"], DISPLAY[tf])
                    parts = str(zone["id"]).split("-")
                    self.assertEqual(len(parts), 4)
                    self.assertEqual(parts[0], tf)
                    self.assertEqual(parts[1], zone["type"])
                    self.assertEqual(int(parts[2]), int(zone["created_at"]))
                    self.assertEqual(parts[3], str(index))
                    self.assertNotIn(zone["id"], seen)
                    seen.add(zone["id"])

    def test_snapshot_caps_aois_per_timeframe_and_preserves_active_order(self) -> None:
        zones = self.result.snapshot["aois"]
        self.assertEqual(MAX_AOIS_PER_TF, 10)
        expected_layout = [
            tf for tf in MTF_TIMEFRAMES for _ in range(_PIPELINE_SNAPSHOT_COUNTS[tf])
        ]
        self.assertEqual([zone["timeframe"] for zone in zones], expected_layout)
        active_ids = {
            tf: {zone["id"] for zone in self.result.aois[tf].active()}
            for tf in MTF_TIMEFRAMES
        }
        for tf in MTF_TIMEFRAMES:
            with self.subTest(timeframe=tf):
                active = self.result.aois[tf].active()
                cap = min(len(active), MAX_AOIS_PER_TF)
                projected = [_compact_zone_projection(z) for z in active[:cap]]
                actual = [zone for zone in zones if zone["timeframe"] == tf]
                self.assertEqual(actual, projected)
                for zone in actual:
                    self.assertEqual(set(zone.keys()), _COMPACT_ZONE_KEYS)
                    self.assertIn(zone["id"], active_ids[tf])
                    self.assertNotEqual(zone["status"], "INVALIDATED")
        self.assertEqual(len({zone["id"] for zone in zones}), len(zones))

    def test_diagnostic_and_snapshot_counts_match_active_zones(self) -> None:
        diagnostic = build_diagnostic(self.result)
        self.assertEqual(set(diagnostic["aoi_counts"]), set(MTF_TIMEFRAMES))
        self.assertEqual(
            set(self.result.snapshot["timeframes"]), set(MTF_TIMEFRAMES)
        )
        for tf in MTF_TIMEFRAMES:
            with self.subTest(timeframe=tf):
                computed: dict[str, int] = {}
                for zone in self.result.aois[tf].active():
                    name = str(zone["type"])
                    computed[name] = computed.get(name, 0) + 1
                self.assertEqual(diagnostic["aoi_counts"][tf], computed)
                self.assertEqual(computed, _PIPELINE_ACTIVE_COUNTS[tf])
                snapshot_tf = [
                    zone
                    for zone in self.result.snapshot["aois"]
                    if zone["timeframe"] == tf
                ]
                self.assertEqual(
                    len(snapshot_tf),
                    min(len(self.result.aois[tf].active()), MAX_AOIS_PER_TF),
                )


class AOIConfluenceCapabilityTests(unittest.TestCase):
    """Area F: inspeksi kapabilitas 'confluence' yang benar-benar ada."""

    def test_cross_timeframe_intersections_classify_active_zones(self) -> None:
        from analysis.confluence import compare_zones

        def zone(zone_id, lower, upper, bias="BULLISH", status="FRESH"):
            return dict(id=zone_id, lower=lower, upper=upper, bias=bias, status=status)

        h1 = aoi_module.AOIReport("1h", 1.0, [zone("base", 1, 4)])
        m5 = aoi_module.AOIReport("5m", 1.0, [
            zone("aligned", 2, 5),
            zone("conflict", 3, 6, "BEARISH"),
            zone("touch", 4, 5),
            zone("inactive", 2, 3, status="INVALIDATED"),
            zone("neutral", 2, 3, "NEUTRAL"),
        ])
        pairs = compare_zones({"5m": m5, "1h": h1})
        self.assertEqual([row["relationship"] for row in pairs],
                         ["ALIGNED", "CONFLICT", "NEUTRAL"])
        self.assertEqual((pairs[0]["lower"], pairs[0]["upper"]), (2, 4))
        self.assertEqual(pairs, compare_zones({"1h": h1, "5m": m5}))
        self.assertEqual(compare_zones({"1h": h1}), [])

    def test_existing_capability_is_per_timeframe_nearest_scans(self) -> None:
        opportunity_source = Path(opportunity_module.__file__).read_text(
            encoding="utf-8"
        )
        warnings_source = Path(warnings_module.__file__).read_text(encoding="utf-8")
        self.assertIn(".nearest(", opportunity_source)
        self.assertIn(".nearest(", warnings_source)
        self.assertEqual(opportunity_module.MAX_AOI_DISTANCE_ATR, 2.5)
        self.assertEqual(warnings_module.MAX_AOI_DISTANCE_ATR, 2.5)

    def test_select_zone_scans_each_timeframe_and_picks_smallest_distance(self) -> None:
        far_fifteen = dict(_nearest_zone("far-15m", "BULLISH", 90.0, 95.0), strength_score=100)
        near_five = dict(_nearest_zone("near-5m", "BULLISH", 100.0, 102.0), strength_score=10)
        aois = {
            "15m": _nearest_report([far_fifteen]),
            "5m": _nearest_report([near_five]),
        }
        selected = opportunity_module._select_zone(aois, 103.0, "UP")
        self.assertIs(selected, near_five)
        self.assertEqual(opportunity_module._distance(101.0, near_five), 0.0)
        self.assertEqual(opportunity_module._distance(105.0, near_five), 3.0)
        self.assertEqual(opportunity_module._distance(95.0, near_five), 5.0)

    def test_select_zone_tie_prefers_first_scanned_timeframe(self) -> None:
        first = _nearest_zone("first-15m", "BULLISH", 100.0, 102.0)
        second = _nearest_zone("second-5m", "BULLISH", 100.0, 102.0)
        aois = {
            "15m": _nearest_report([first]),
            "5m": _nearest_report([second]),
        }
        self.assertIs(opportunity_module._select_zone(aois, 105.0, "UP"), first)

    def test_select_zone_returns_none_for_invalid_or_distant_candidates(self) -> None:
        zone = _nearest_zone("zone", "BULLISH", 100.0, 102.0)
        aois = {"15m": _nearest_report([zone])}
        self.assertIsNone(opportunity_module._select_zone(aois, 103.0, None))
        self.assertIsNone(opportunity_module._select_zone(aois, 0.0, "UP"))
        # Jarak 97 > 2.5 x ATR (ATR=10) -> di luar batas nearest().
        self.assertIsNone(opportunity_module._select_zone(aois, 200.0, "UP"))
        self.assertIsNone(opportunity_module._select_zone({}, 103.0, "UP"))

    def test_target_zones_uses_opposite_bias_edges_deduped_and_capped(self) -> None:
        up_15 = _nearest_zone("up-15", "BEARISH", 110.0, 112.0)
        up_5 = _nearest_zone("up-5", "BEARISH", 110.0, 112.0)
        up_1h = _nearest_zone("up-1h", "BEARISH", 120.0, 125.0)
        up_aois = {
            "15m": _nearest_report([up_15]),
            "5m": _nearest_report([up_5]),
            "1h": _nearest_report([up_1h]),
        }
        self.assertEqual(
            opportunity_module._target_zones(up_aois, 100.0, "UP"), [110.0, 120.0]
        )
        down_15 = _nearest_zone("down-15", "BULLISH", 90.0, 92.0)
        down_5 = _nearest_zone("down-5", "BULLISH", 90.0, 92.0)
        down_1h = _nearest_zone("down-1h", "BULLISH", 80.0, 85.0)
        down_aois = {
            "15m": _nearest_report([down_15]),
            "5m": _nearest_report([down_5]),
            "1h": _nearest_report([down_1h]),
        }
        self.assertEqual(
            opportunity_module._target_zones(down_aois, 100.0, "DOWN"), [92.0, 85.0]
        )
        self.assertEqual(opportunity_module._target_zones({}, 100.0, "UP"), [])


class AOITemporalCorrectnessTests(unittest.TestCase):
    """Area G: tanpa lookahead dan reproduksibel secara as-of (prefix)."""

    def test_first_visible_prefix_matches_documented_latency(self) -> None:
        expected = {
            "equal_highs": 19,
            "equal_lows": 19,
            "demand": 24,
            "supply": 24,
            "breakout_retest": 26,
            "pullback": 21,
            "potential_reversal": 16,
            "used_support": 19,
            "invalidated_demand": 24,
        }
        for name, builder in _FIXTURES.items():
            with self.subTest(fixture=name):
                df = builder()
                first = None
                for length in range(1, len(df) + 1):
                    if _zones(df.iloc[:length]).zones:
                        first = length
                        break
                self.assertEqual(first, expected[name])
                self.assertEqual(_zones(df.iloc[: first - 1]).zones, [])

    def test_pullback_continuation_appears_after_transient_zone(self) -> None:
        df = _pullback_frame()
        self.assertEqual(
            [zone["type"] for zone in _zones(df.iloc[:21]).zones],
            ["BREAKOUT_RETEST"],
        )
        for length in (22, 23):
            self.assertEqual(_zones(df.iloc[:length]).zones, [])
        for length in range(24, len(df) + 1):
            with self.subTest(length=length):
                zones = _zones(df.iloc[:length]).zones
                pullbacks = [
                    zone
                    for zone in zones
                    if zone["type"] == "PULLBACK_CONTINUATION"
                ]
                self.assertEqual(len(pullbacks), 1)
                zone = pullbacks[0]
                self.assertEqual(int(zone["created_at"]), _ts(length - 1))
                self.assertEqual(zone["freshness"], 0)
                self.assertAlmostEqual(float(zone["lower"]), 99.584, places=6)
                self.assertAlmostEqual(float(zone["upper"]), 101.0, places=6)
                if length <= 30:
                    self.assertEqual(zone["touch_count"], 1)
                    self.assertEqual(zone["status"], "TESTED")
                else:
                    self.assertEqual(zone["touch_count"], 0)
                    self.assertEqual(zone["status"], "FRESH")

    def test_potential_reversal_prefix_evolution_is_causal(self) -> None:
        df = _potential_reversal_frame()
        self.assertEqual(
            [
                zone
                for zone in _zones(df.iloc[:38]).zones
                if zone["type"] == "POTENTIAL_REVERSAL"
            ],
            [],
        )
        lowers: list[float] = []
        uppers: list[float] = []
        for length in range(39, len(df) + 1):
            with self.subTest(length=length):
                report = _zones(df.iloc[:length])
                matches = [
                    zone
                    for zone in report.zones
                    if zone["type"] == "POTENTIAL_REVERSAL"
                ]
                self.assertEqual(len(matches), 1)
                zone = matches[0]
                self.assertEqual(int(zone["created_at"]), _ts(38))
                self.assertEqual(zone["freshness"], length - 1 - 38)
                self.assertEqual(zone["touch_count"], 0)
                self.assertEqual(zone["status"], "FRESH")
                self.assertAlmostEqual(float(zone["width_atr"]), 0.30, places=6)
                lower = float(zone["lower"])
                upper = float(zone["upper"])
                self.assertAlmostEqual((upper - lower) / report.atr, 0.30, places=6)
                lowers.append(lower)
                uppers.append(upper)
        self.assertAlmostEqual(lowers[0], 105.6122663, places=6)
        self.assertAlmostEqual(uppers[0], 106.3877337, places=6)
        self.assertAlmostEqual(lowers[-1], 105.64375832, places=6)
        self.assertAlmostEqual(uppers[-1], 106.35624168, places=6)
        # Batas bergeser mengikuti ATR prefix (bukan lookahead): lower naik, upper turun.
        self.assertTrue(all(b >= a for a, b in zip(lowers, lowers[1:])))
        self.assertTrue(all(b <= a for a, b in zip(uppers, uppers[1:])))
        self.assertGreater(lowers[-1], lowers[0])

    def test_every_prefix_zone_is_causal_and_incremental(self) -> None:
        for name, builder in _FIXTURES.items():
            with self.subTest(fixture=name):
                self.assertEqual(_prefix_violations(builder()), [])

    def test_time_shift_invariance_for_all_fixtures(self) -> None:
        for name, builder in _FIXTURES.items():
            with self.subTest(fixture=name):
                df = builder()
                moved = df.copy()
                moved["timestamp"] = moved["timestamp"] + _SHIFT_MS
                before = _zones(df)
                after = _zones(moved)
                self.assertAlmostEqual(before.atr, after.atr, places=10)
                _assert_shift_invariant(self, before.zones, after.zones, _SHIFT_MS)

    def test_time_shift_invariance_per_timeframe(self) -> None:
        for tf in MTF_TIMEFRAMES:
            with self.subTest(timeframe=tf):
                df = _rescaled(_demand_frame(), tf)
                moved = df.copy()
                moved["timestamp"] = moved["timestamp"] + _SHIFT_MS
                before = _zones(df, tf)
                after = _zones(moved, tf)
                self.assertEqual(after.timeframe, before.timeframe)
                self.assertAlmostEqual(before.atr, after.atr, places=10)
                _assert_shift_invariant(self, before.zones, after.zones, _SHIFT_MS)


class AOIDeterminismEdgeCaseTests(unittest.TestCase):
    """Area H: determinisme dan kasus batas."""

    def test_volume_changes_do_not_affect_zones(self) -> None:
        for name, builder in _FIXTURES.items():
            with self.subTest(fixture=name):
                original = builder()
                mutated = original.copy()
                mutated["volume"] = np.where(
                    np.arange(len(mutated)) % 2 == 0, np.nan, 9999.0
                )
                self.assertEqual(
                    _zones_json(_zones(original)), _zones_json(_zones(mutated))
                )

    def test_open_column_can_affect_leg_zones(self) -> None:
        # Catatan teramati: volume tidak memengaruhi zona, tetapi kolom `open`
        # ikut dibaca saat mengukur impuls leg (_leg_zones), sehingga bukan
        # jaminan independensi seperti volume.
        original = _potential_reversal_frame()
        mutated = original.copy()
        mutated["open"] = 12345.678
        self.assertNotEqual(
            _zones_json(_zones(original)), _zones_json(_zones(mutated))
        )

    def test_empty_frame_per_timeframe_yields_empty_report(self) -> None:
        for tf in MTF_TIMEFRAMES:
            with self.subTest(timeframe=tf):
                df = _frame([], [], [], tf=tf)
                structure = analyze_structure(df, tf)
                self.assertEqual(structure.atr, 0.0)
                report = generate_aois(df, structure)
                self.assertEqual(report.timeframe, tf)
                self.assertEqual(report.atr, 0.0)
                self.assertEqual(report.zones, [])
                self.assertEqual(report.active(), [])
                self.assertIsNone(report.nearest(100.0, "BULLISH"))
                self.assertEqual(
                    report.summary(),
                    {
                        "timeframe": tf,
                        "display_timeframe": DISPLAY[tf],
                        "atr": 0.0,
                        "zones": 0,
                        "active": 0,
                        "counts": {},
                    },
                )

    def test_short_history_per_timeframe_does_not_fabricate_zones(self) -> None:
        for tf in MTF_TIMEFRAMES:
            with self.subTest(timeframe=tf):
                df = _frame([102.0] * 6, [98.0] * 6, [100.0] * 6, tf=tf)
                structure = analyze_structure(df, tf)
                self.assertEqual(structure.atr, 0.0)
                self.assertEqual(structure.swings, [])
                report = generate_aois(df, structure)
                self.assertEqual(report.zones, [])

    def test_interleaved_timeframe_calls_are_deterministic(self) -> None:
        first = {
            tf: _zones_json(_zones(_rescaled(_demand_frame(), tf), tf))
            for tf in MTF_TIMEFRAMES
        }
        for tf in reversed(MTF_TIMEFRAMES):
            again = _zones_json(_zones(_rescaled(_demand_frame(), tf), tf))
            self.assertEqual(again, first[tf])

    def test_zone_ids_follow_timeframe_type_created_order_format(self) -> None:
        for fixture in (_equal_highs_frame, _equal_lows_frame, _potential_reversal_frame):
            for tf in MTF_TIMEFRAMES:
                with self.subTest(fixture=fixture.__name__, timeframe=tf):
                    report = _zones(_rescaled(fixture(), tf), tf)
                    # Equal highs/lows butuh >=2 swing; PIVOT_K["1m"] == 6 sehingga
                    # pivot bar 5 (hanya 5 bar sebelum) tidak terkonfirmasi.
                    if fixture is not _potential_reversal_frame and tf == "1m":
                        self.assertEqual(report.zones, [])
                        continue
                    self.assertGreater(len(report.zones), 0)
                    ids = [zone["id"] for zone in report.zones]
                    self.assertEqual(len(ids), len(set(ids)))
                    for index, zone in enumerate(report.zones):
                        parts = str(zone["id"]).split("-")
                        self.assertEqual(len(parts), 4)
                        self.assertEqual(parts[0], tf)
                        self.assertEqual(parts[1], zone["type"])
                        self.assertEqual(int(parts[2]), int(zone["created_at"]))
                        self.assertEqual(parts[3], str(index))


if __name__ == "__main__":
    unittest.main()
