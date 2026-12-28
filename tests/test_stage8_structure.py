"""Phase C.1 — Market Structure Validation (Stage 8).

Cakupan terotorisasi: seluruh 15 area validasi struktur pasar:
1. Swing high/low detection
2. HH/HL/LH/LL classification
3. Bullish/bearish structure
4. BOS dan CHoCH
5. Equal highs/lows
6. Liquidity sweeps
7. Breakout confirmation and failure
8. Breakout retests
9. Pullback detection
10. Range detection
11. Structural invalidation
12. Temporal correctness (occurrence vs confirmation, close availability)
13. Determinism
14. Historical as-of reproducibility
15. Insufficient-data and noisy-market behavior

Semua fixture sintetis dan deterministik; tanpa jaringan. Hanya riset/analisis:
tidak ada order, eksekusi, live/paper trading, atau ML.
"""

from __future__ import annotations

import json
import unittest
from collections import Counter

import numpy as np
import pandas as pd

from analysis.mtf import TF_MS, closed_frame, timeframe_ms
from analysis.structure import (
    BREAKOUT_CONFIRM_N,
    BREAKOUT_MIN_ATR,
    RANGE_MAX_WIDTH_ATR,
    RANGE_SWINGS,
    analyze_structure,
    atr_series,
    equal_level_events,
)
from analysis.swings import (
    PIVOT_K,
    Swing,
    detect_swings,
    equal_levels,
    structural_trend,
    swing_labels,
)
from tests.helpers import START_MS, make_ohlcv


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


def _flat(
    n: int = 40,
    price: float = 100.0,
    spread: float = 1.0,
    tf: str = "1h",
) -> pd.DataFrame:
    return _frame(
        [price + spread] * n,
        [price - spread] * n,
        [price] * n,
        tf=tf,
    )


def _swing(kind: str, index: int, price: float, tf: str = "1h") -> Swing:
    ts = START_MS + index * TF_MS[tf]
    k = PIVOT_K[tf]
    return Swing(kind, index, ts, price, index + k, ts + k * TF_MS[tf])


def _ts(index: int, tf: str = "1h") -> int:
    return START_MS + index * TF_MS[tf]


def _wave_frame(n: int = 80, amplitude: float = 0.5) -> pd.DataFrame:
    idx = np.arange(n)
    close = 101.0 + amplitude * np.sin(2.0 * np.pi * idx / 8.0)
    return _frame(close + 1.0, close - 1.0, close)


class SwingDetectionTests(unittest.TestCase):
    """Area 1: Swing high/low detection."""

    def test_pivot_high_and_low_detected_with_confirmation_lag(self) -> None:
        highs = [100.0] * 20
        lows = [95.0] * 20
        closes = [98.0] * 20
        highs[5] = 105.0
        lows[10] = 80.0
        df = _frame(highs, lows, closes)

        swings = detect_swings(df, PIVOT_K["1h"])

        self.assertEqual(len(swings), 2)
        high, low = swings
        self.assertEqual((high.kind, high.index, high.price), ("HIGH", 5, 105.0))
        self.assertEqual(high.ts, _ts(5))
        self.assertEqual(high.confirmed_index, 8)
        self.assertEqual(high.confirmed_ts, _ts(8))
        self.assertEqual((low.kind, low.index, low.price), ("LOW", 10, 80.0))
        self.assertEqual(low.ts, _ts(10))
        self.assertEqual(low.confirmed_index, 13)
        self.assertEqual(low.confirmed_ts, _ts(13))

    def test_tied_pivots_are_rejected(self) -> None:
        highs = [100.0] * 20
        lows = [95.0] * 20
        closes = [98.0] * 20
        highs[5] = highs[6] = 105.0
        lows[10] = lows[11] = 80.0
        df = _frame(highs, lows, closes)

        self.assertEqual(detect_swings(df, PIVOT_K["1h"]), [])

    def test_minimum_window_length_required(self) -> None:
        k = PIVOT_K["1h"]
        minimum = 2 * k + 1
        highs = [100.0] * minimum
        lows = [90.0] * minimum
        highs[k] = 110.0
        df = _frame(highs, lows, [95.0] * minimum)

        swings = detect_swings(df, k)
        self.assertEqual(len(swings), 1)
        self.assertEqual(swings[0].index, k)
        self.assertEqual(swings[0].confirmed_index, minimum - 1)

        self.assertEqual(detect_swings(df.iloc[: minimum - 1], k), [])


class SwingLabelTests(unittest.TestCase):
    """Area 2: HH/HL/LH/LL classification."""

    def test_sequence_classified_as_hh_hl_lh_ll(self) -> None:
        swings = [
            _swing("HIGH", 5, 105.0),
            _swing("LOW", 10, 95.0),
            _swing("HIGH", 15, 110.0),
            _swing("LOW", 20, 100.0),
            _swing("HIGH", 25, 105.0),
            _swing("LOW", 30, 90.0),
            _swing("HIGH", 35, 100.0),
            _swing("LOW", 40, 80.0),
        ]

        labels = swing_labels(swings, "1h")

        self.assertEqual(
            [e["event"] for e in labels],
            ["HH", "HL", "HH", "HL", "LH", "LL", "LH", "LL"],
        )

    def test_equal_prices_classified_as_lh_and_ll(self) -> None:
        swings = [
            _swing("HIGH", 5, 105.0),
            _swing("LOW", 10, 95.0),
            _swing("HIGH", 15, 105.0),
            _swing("LOW", 20, 95.0),
        ]

        labels = swing_labels(swings, "1h")

        self.assertEqual([e["event"] for e in labels], ["HH", "HL", "LH", "LL"])

    def test_label_payload_carries_confirmation_and_invalidation(self) -> None:
        swings = [
            _swing("HIGH", 5, 105.0),
            _swing("LOW", 10, 95.0),
            _swing("HIGH", 15, 110.0),
            _swing("LOW", 20, 90.0),
        ]

        labels = swing_labels(swings, "1h")

        first_high, first_low, second_high, second_low = labels
        self.assertEqual(first_high["event"], "HH")
        self.assertEqual(first_high["ts"], _ts(8))
        self.assertEqual(first_high["bar_index"], 8)
        self.assertEqual(first_high["pivot_ts"], _ts(5))
        self.assertEqual(first_high["price"], 105.0)
        self.assertEqual(first_high["timeframe"], "1h")
        self.assertEqual(first_high["display_timeframe"], "H1")
        self.assertEqual(first_high["confirmation_state"], "CONFIRMED")
        self.assertEqual(first_high["confirmation_ts"], _ts(8) + timeframe_ms("1h"))
        self.assertEqual(first_high["source"], "swing_high")
        self.assertEqual(
            first_high["invalidation"],
            {"type": "structure_break", "price": 105.0},
        )

        self.assertEqual(first_low["event"], "HL")
        self.assertEqual(first_low["source"], "swing_low")
        self.assertEqual(
            first_low["invalidation"],
            {"type": "close_above", "price": 105.0},
        )
        self.assertEqual(
            second_high["invalidation"],
            {"type": "close_below", "price": 95.0},
        )
        self.assertEqual(
            second_low["invalidation"],
            {"type": "close_above", "price": 110.0},
        )


class StructureDirectionTests(unittest.TestCase):
    """Area 3: Bullish/bearish structure."""

    def test_structural_trend_classification(self) -> None:
        up = structural_trend([{"event": "HH"}, {"event": "HL"}])
        down = structural_trend([{"event": "LH"}, {"event": "LL"}])
        mixed_a = structural_trend([{"event": "HH"}, {"event": "LL"}])
        mixed_b = structural_trend([{"event": "LH"}, {"event": "HL"}])
        incomplete = structural_trend([{"event": "HH"}])
        empty = structural_trend([])

        self.assertEqual(
            up,
            {"trend": "UP", "last_high": "HH", "last_low": "HL", "weakening": False},
        )
        self.assertEqual(
            down,
            {"trend": "DOWN", "last_high": "LH", "last_low": "LL", "weakening": False},
        )
        self.assertEqual(mixed_a["trend"], "MIXED")
        self.assertTrue(mixed_a["weakening"])
        self.assertEqual(mixed_b["trend"], "MIXED")
        self.assertTrue(mixed_b["weakening"])
        self.assertEqual(
            incomplete,
            {
                "trend": "UNDEFINED",
                "last_high": "HH",
                "last_low": None,
                "weakening": False,
            },
        )
        self.assertEqual(
            empty,
            {
                "trend": "UNDEFINED",
                "last_high": None,
                "last_low": None,
                "weakening": False,
            },
        )

    def test_bearish_structure_reports_down_dominant_and_bearish_bias(self) -> None:
        n = 45
        highs = [100.0] * n
        lows = [95.0] * n
        closes = [97.0] * n
        highs[10] = 110.0
        lows[20] = 90.0
        highs[30] = 105.0
        lows[40] = 80.0

        report = analyze_structure(_frame(highs, lows, closes), "1h")

        self.assertEqual(
            [(s.kind, s.index, s.price) for s in report.swings],
            [("HIGH", 10, 110.0), ("LOW", 20, 90.0), ("HIGH", 30, 105.0), ("LOW", 40, 80.0)],
        )
        self.assertEqual(
            [e["event"] for e in report.labels],
            ["HH", "HL", "LH", "LL"],
        )
        self.assertEqual(report.trend["trend"], "DOWN")
        self.assertEqual(report.events_of("BOS", "CHoCH"), [])
        self.assertEqual(report.dominant, "DOWN")
        self.assertEqual(report.bias, "BEARISH")

    def test_bullish_structure_reports_up_dominant_and_bullish_bias(self) -> None:
        n = 45
        highs = [100.0] * n
        lows = [95.0] * n
        closes = [97.0] * n
        lows[10] = 90.0
        highs[20] = 110.0
        lows[30] = 92.0
        highs[40] = 120.0

        report = analyze_structure(_frame(highs, lows, closes), "1h")

        self.assertEqual(
            [(s.kind, s.index, s.price) for s in report.swings],
            [("LOW", 10, 90.0), ("HIGH", 20, 110.0), ("LOW", 30, 92.0), ("HIGH", 40, 120.0)],
        )
        self.assertEqual(
            [e["event"] for e in report.labels],
            ["HL", "HH", "HL", "HH"],
        )
        self.assertEqual(report.trend["trend"], "UP")
        self.assertEqual(report.events_of("BOS", "CHoCH"), [])
        self.assertEqual(report.dominant, "UP")
        self.assertEqual(report.bias, "BULLISH")


class BosChochTests(unittest.TestCase):
    """Area 4: BOS and CHoCH."""

    def test_bullish_bos_then_bearish_choch(self) -> None:
        n = 60
        highs = [100.0] * n
        lows = [90.0] * n
        closes = [95.0] * n
        highs[15] = 105.0
        lows[25] = 80.0
        closes[19] = 106.0
        closes[20] = 106.5
        closes[29] = 79.0
        highs[19] = highs[20] = 106.5
        lows[29] = lows[30] = 79.0
        df = _frame(highs, lows, closes)
        atr = atr_series(df)

        report = analyze_structure(df, "1h")

        structural = report.events_of("BOS", "CHoCH")
        self.assertEqual([e["event"] for e in structural], ["BOS", "CHoCH"])

        bos, choch = structural
        self.assertEqual(bos["direction"], "BULLISH")
        self.assertEqual(bos["ts"], _ts(19))
        self.assertEqual(bos["price"], 106.0)
        self.assertEqual(bos["level"], 105.0)
        self.assertEqual(bos["confirmation_state"], "CONFIRMED")
        self.assertEqual(bos["confirmed_at_ts"], _ts(20))
        self.assertEqual(bos["invalidation_price"], 105.0)
        self.assertEqual(
            bos["invalidation"],
            {
                "type": "close_below",
                "price": 105.0,
                "note": "breakout struktural gagal bila close kembali di bawah swing",
            },
        )
        self.assertEqual(bos["broken_swing_ts"], _ts(18))
        self.assertAlmostEqual(
            float(bos["magnitude_atr"]),
            round((106.0 - 105.0) / float(atr.iloc[19]), 4),
            places=8,
        )

        self.assertEqual(choch["direction"], "BEARISH")
        self.assertEqual(choch["ts"], _ts(29))
        self.assertEqual(choch["price"], 79.0)
        self.assertEqual(choch["level"], 80.0)
        self.assertEqual(choch["confirmation_state"], "CONFIRMED")
        self.assertEqual(choch["confirmed_at_ts"], _ts(30))
        self.assertEqual(choch["invalidation_price"], 105.0)
        self.assertEqual(
            choch["invalidation"],
            {
                "type": "close_above",
                "price": 105.0,
                "note": "breakout struktural gagal bila close kembali di atas swing",
            },
        )
        self.assertEqual(choch["broken_swing_ts"], _ts(28))
        self.assertAlmostEqual(
            float(choch["magnitude_atr"]),
            round((80.0 - 79.0) / float(atr.iloc[29]), 4),
            places=8,
        )

        # Label masih UP, tetapi event struktural terakhir (bearish) menang.
        self.assertEqual(report.trend["trend"], "UP")
        self.assertEqual(report.dominant, "DOWN")
        self.assertEqual(report.bias, "BEARISH")

    def test_bearish_bos_then_bullish_choch(self) -> None:
        n = 60
        highs = [100.0] * n
        lows = [90.0] * n
        closes = [95.0] * n
        lows[10] = 80.0
        highs[15] = 105.0
        closes[19] = 79.0
        closes[29] = 106.0
        lows[19] = lows[20] = 79.0
        highs[29] = highs[30] = 106.0
        df = _frame(highs, lows, closes)
        atr = atr_series(df)

        report = analyze_structure(df, "1h")

        bos, choch = report.events_of("BOS", "CHoCH")
        self.assertEqual((bos["event"], bos["direction"]), ("BOS", "BEARISH"))
        self.assertEqual(bos["ts"], _ts(19))
        self.assertEqual(bos["price"], 79.0)
        self.assertEqual(bos["level"], 80.0)
        self.assertEqual(bos["confirmed_at_ts"], _ts(20))
        self.assertEqual(bos["invalidation_price"], 105.0)
        self.assertEqual(bos["invalidation"]["type"], "close_above")
        self.assertEqual(bos["broken_swing_ts"], _ts(13))
        self.assertAlmostEqual(
            float(bos["magnitude_atr"]),
            round((80.0 - 79.0) / float(atr.iloc[19]), 4),
            places=8,
        )

        self.assertEqual((choch["event"], choch["direction"]), ("CHoCH", "BULLISH"))
        self.assertEqual(choch["ts"], _ts(29))
        self.assertEqual(choch["price"], 106.0)
        self.assertEqual(choch["level"], 105.0)
        self.assertEqual(choch["confirmed_at_ts"], _ts(30))
        self.assertEqual(choch["invalidation_price"], 80.0)
        self.assertEqual(choch["invalidation"]["type"], "close_below")
        self.assertEqual(choch["broken_swing_ts"], _ts(18))
        self.assertAlmostEqual(
            float(choch["magnitude_atr"]),
            round((106.0 - 105.0) / float(atr.iloc[29]), 4),
            places=8,
        )

        self.assertEqual(report.trend["trend"], "UP")
        self.assertEqual(report.dominant, "UP")
        self.assertEqual(report.bias, "BULLISH")

    def test_bos_without_opposite_swing_uses_own_swing_for_invalidation(self) -> None:
        n = 40
        highs = [100.0] * n
        lows = [95.0] * n
        closes = [97.0] * n
        highs[10] = 105.0
        closes[20] = 110.0
        highs[20] = 110.0
        df = _frame(highs, lows, closes)

        report = analyze_structure(df, "1h")

        bos = report.events_of("BOS")[0]
        self.assertEqual(bos["direction"], "BULLISH")
        self.assertEqual(bos["level"], 105.0)
        self.assertEqual(bos["ts"], _ts(20))
        self.assertEqual(bos["invalidation_price"], 105.0)
        self.assertEqual(bos["invalidation"]["price"], 105.0)
        self.assertEqual(bos["invalidation"]["type"], "close_below")


class EqualLevelTests(unittest.TestCase):
    """Area 5: Equal highs/lows."""

    def test_equal_highs_grouped_within_atr_tolerance(self) -> None:
        swings = [
            _swing("HIGH", 5, 105.0),
            _swing("HIGH", 10, 105.5),
            _swing("HIGH", 15, 106.0),
        ]

        events = equal_levels(swings, 10.0, "1h")

        self.assertEqual(len(events), 1)
        event = events[0]
        self.assertEqual(event["event"], "EQUAL_HIGHS")
        self.assertEqual(event["timeframe"], "1h")
        self.assertEqual(event["display_timeframe"], "H1")
        self.assertEqual(event["ts"], _ts(18))
        self.assertEqual(event["price"], 105.5)
        self.assertEqual(event["tolerance"], 1.0)
        self.assertEqual(event["members"], [105.0, 105.5, 106.0])
        self.assertEqual(event["member_ts"], [_ts(5), _ts(10), _ts(15)])
        self.assertEqual(event["confirmation_state"], "CONFIRMED")
        self.assertEqual(
            event["invalidation"],
            {
                "type": "close_beyond",
                "price": 106.5,
                "note": "level equal dianggap gagal bila close melewati batas 1.00",
            },
        )
        self.assertEqual(event["kind"], "high")
        self.assertEqual(event["atr"], 10.0)

    def test_equal_lows_and_highs_sorted_by_timestamp(self) -> None:
        swings = [
            _swing("LOW", 5, 95.0),
            _swing("LOW", 8, 94.5),
            _swing("LOW", 12, 94.0),
            _swing("HIGH", 20, 110.0),
            _swing("HIGH", 24, 110.2),
        ]

        events = equal_levels(swings, 10.0, "1h")

        self.assertEqual([e["event"] for e in events], ["EQUAL_LOWS", "EQUAL_HIGHS"])
        low, high = events
        self.assertEqual(low["ts"], _ts(15))
        self.assertEqual(low["price"], 94.5)
        self.assertEqual(low["members"], [95.0, 94.5, 94.0])
        self.assertEqual(low["member_ts"], [_ts(5), _ts(8), _ts(12)])
        self.assertEqual(low["kind"], "low")
        self.assertEqual(
            low["invalidation"],
            {
                "type": "close_beyond",
                "price": 93.5,
                "note": "level equal dianggap gagal bila close melewati batas 1.00",
            },
        )
        self.assertEqual(high["ts"], _ts(27))
        self.assertEqual(high["price"], 110.1)
        self.assertEqual(high["members"], [110.0, 110.2])
        self.assertEqual(high["kind"], "high")
        self.assertEqual(high["invalidation"]["price"], 111.1)

    def test_gap_and_tolerance_boundaries(self) -> None:
        # Gap minimal 2 bar dan maksimal 80 bar.
        too_small = equal_levels(
            [_swing("HIGH", 5, 105.0), _swing("HIGH", 6, 105.2)], 10.0, "1h"
        )
        min_gap = equal_levels(
            [_swing("HIGH", 5, 105.0), _swing("HIGH", 7, 105.2)], 10.0, "1h"
        )
        max_gap = equal_levels(
            [_swing("HIGH", 5, 105.0), _swing("HIGH", 85, 105.2)], 10.0, "1h"
        )
        too_wide = equal_levels(
            [_swing("HIGH", 5, 105.0), _swing("HIGH", 86, 105.2)], 10.0, "1h"
        )
        self.assertEqual(len(too_small), 0)
        self.assertEqual(len(min_gap), 1)
        self.assertEqual(len(max_gap), 1)
        self.assertEqual(len(too_wide), 0)

        # Toleransi 0.10 x ATR = 1.0; diff tepat di batas diterima.
        at_boundary = equal_levels(
            [_swing("HIGH", 5, 100.0), _swing("HIGH", 10, 101.0)], 10.0, "1h"
        )
        beyond = equal_levels(
            [_swing("HIGH", 5, 100.0), _swing("HIGH", 10, 101.0001)], 10.0, "1h"
        )
        self.assertEqual(len(at_boundary), 1)
        self.assertEqual(len(beyond), 0)

        for atr in (0.0, -1.0):
            self.assertEqual(
                equal_levels(
                    [_swing("HIGH", 5, 100.0), _swing("HIGH", 10, 100.0)],
                    atr,
                    "1h",
                ),
                [],
            )

    def test_equal_level_events_wrapper_derives_atr_and_swings(self) -> None:
        n = 30
        highs = [100.0] * n
        lows = [95.0] * n
        closes = [97.0] * n
        highs[5] = 105.0
        highs[15] = 105.0
        df = _frame(highs, lows, closes)
        expected_atr = round(float(atr_series(df).iloc[-1]), 8)
        expected_tol = round(0.10 * expected_atr, 8)

        events = equal_level_events(df, "1h")

        self.assertEqual(len(events), 1)
        event = events[0]
        self.assertEqual(event["event"], "EQUAL_HIGHS")
        self.assertEqual(event["members"], [105.0, 105.0])
        self.assertEqual(event["member_ts"], [_ts(5), _ts(15)])
        self.assertEqual(event["ts"], _ts(18))
        self.assertEqual(event["price"], 105.0)
        self.assertEqual(event["atr"], expected_atr)
        self.assertEqual(event["tolerance"], expected_tol)
        self.assertEqual(event["invalidation"]["type"], "close_beyond")
        self.assertEqual(
            event["invalidation"]["price"],
            round(105.0 + expected_tol, 8),
        )
        self.assertEqual(event["invalidation"]["note"].rsplit(" ", 1)[-1], "0.52")
        self.assertEqual(event["kind"], "high")


class LiquiditySweepTests(unittest.TestCase):
    """Area 6: Liquidity sweeps."""

    @staticmethod
    def _high_sweep_frame() -> pd.DataFrame:
        n = 40
        highs = [100.0] * n
        lows = [90.0] * n
        closes = [95.0] * n
        highs[16] = 105.0
        highs[20] = 106.0
        highs[21] = 106.0
        closes[20] = 104.0
        return _frame(highs, lows, closes)

    def test_high_sweep_is_bearish_and_confirmed_next_bar(self) -> None:
        df = self._high_sweep_frame()
        atr = atr_series(df)

        report = analyze_structure(df, "1h")

        sweeps = report.events_of("LIQUIDITY_SWEEP")
        self.assertEqual(len(sweeps), 1)
        sweep = sweeps[0]
        self.assertEqual(sweep["ts"], _ts(20))
        self.assertEqual(sweep["price"], 106.0)
        self.assertEqual(sweep["level"], 105.0)
        self.assertEqual(sweep["direction"], "BEARISH")
        self.assertEqual(sweep["confirmation_state"], "CONFIRMED")
        self.assertEqual(sweep["confirmed_at_ts"], _ts(21))
        self.assertEqual(sweep["timeframe"], "1h")
        self.assertEqual(sweep["display_timeframe"], "H1")
        self.assertEqual(sweep["invalidation_price"], 106.0)
        self.assertEqual(
            sweep["invalidation"],
            {
                "type": "close_above",
                "price": 106.0,
                "note": "sweep gugur bila close melewati wick tertinggi",
            },
        )
        self.assertAlmostEqual(
            float(sweep["depth_atr"]),
            round((106.0 - 105.0) / float(atr.iloc[20]), 4),
            places=8,
        )

    def test_low_sweep_is_bullish_and_confirmed_next_bar(self) -> None:
        n = 40
        highs = [100.0] * n
        lows = [95.0] * n
        closes = [98.0] * n
        lows[16] = 85.0
        lows[20] = 84.0
        lows[21] = 84.0
        closes[20] = 86.0
        df = _frame(highs, lows, closes)
        atr = atr_series(df)

        report = analyze_structure(df, "1h")

        sweeps = report.events_of("LIQUIDITY_SWEEP")
        self.assertEqual(len(sweeps), 1)
        sweep = sweeps[0]
        self.assertEqual(sweep["ts"], _ts(20))
        self.assertEqual(sweep["price"], 84.0)
        self.assertEqual(sweep["level"], 85.0)
        self.assertEqual(sweep["direction"], "BULLISH")
        self.assertEqual(sweep["confirmed_at_ts"], _ts(21))
        self.assertEqual(sweep["invalidation_price"], 84.0)
        self.assertEqual(
            sweep["invalidation"],
            {
                "type": "close_below",
                "price": 84.0,
                "note": "sweep gugur bila close melewati wick terendah",
            },
        )
        self.assertAlmostEqual(
            float(sweep["depth_atr"]),
            round((85.0 - 84.0) / float(atr.iloc[20]), 4),
            places=8,
        )

    def test_sweep_horizon_is_two_bars_after_confirmation(self) -> None:
        n = 40
        highs = [100.0] * n
        lows = [90.0] * n
        closes = [95.0] * n
        highs[16] = 105.0
        highs[21] = 106.0
        highs[22] = 106.0
        closes[21] = 104.0
        df = _frame(highs, lows, closes)

        report = analyze_structure(df, "1h")

        sweeps = report.events_of("LIQUIDITY_SWEEP")
        self.assertEqual(len(sweeps), 1)
        self.assertEqual(sweeps[0]["ts"], _ts(21))

        # Bar ke-3 setelah konfirmasi (index 22) berada di luar horizon.
        highs_late = list(highs)
        highs_late[21] = 100.0
        highs_late[22] = 106.0
        closes_late = list(closes)
        closes_late[21] = 95.0
        df_late = _frame(highs_late, lows, closes_late)
        self.assertEqual(
            analyze_structure(df_late, "1h").events_of("LIQUIDITY_SWEEP"), []
        )

    def test_close_beyond_level_blocks_following_sweep(self) -> None:
        n = 40
        highs = [100.0] * n
        lows = [90.0] * n
        closes = [95.0] * n
        highs[16] = 105.0
        highs[20] = 107.0
        closes[20] = 106.0
        highs[21] = 106.0
        closes[21] = 104.0
        df = _frame(highs, lows, closes)

        report = analyze_structure(df, "1h")

        self.assertEqual(report.events_of("LIQUIDITY_SWEEP"), [])


class BreakoutTests(unittest.TestCase):
    """Area 7: Breakout confirmation and failure."""

    @staticmethod
    def _breakout_frame() -> pd.DataFrame:
        df = _flat(40)
        df.loc[25, ["open", "high", "low", "close"]] = [102.0, 103.0, 100.0, 102.0]
        for i in range(26, 40):
            df.loc[i, ["open", "high", "low", "close"]] = [101.5, 102.0, 101.5, 101.5]
        return df

    def test_breakout_confirmed_by_fallback_after_full_window(self) -> None:
        df = self._breakout_frame()
        atr = atr_series(df)

        report = analyze_structure(df, "1h")

        breakouts = report.events_of("BREAKOUT")
        self.assertEqual(len(breakouts), 1)
        event = breakouts[0]
        self.assertEqual(event["event"], "BREAKOUT")
        self.assertEqual(event["ts"], _ts(25))
        self.assertEqual(event["price"], 102.0)
        self.assertEqual(event["level"], 101.0)
        self.assertEqual(event["direction"], "BULLISH")
        self.assertEqual(event["confirmation_state"], "CONFIRMED")
        self.assertEqual(event["confirmed_at_ts"], _ts(29))
        self.assertEqual(event["invalidation_price"], 101.0)
        self.assertEqual(
            event["invalidation"],
            {
                "type": "close_back_inside",
                "price": 101.0,
                "note": "close kembali ke dalam level membatalkan breakout",
            },
        )
        self.assertAlmostEqual(
            float(event["magnitude_atr"]),
            round((102.0 - 101.0) / float(atr.iloc[25]), 4),
            places=8,
        )

    def test_breakout_stays_pending_when_data_ends_mid_window(self) -> None:
        df = self._breakout_frame().iloc[:27].reset_index(drop=True)

        report = analyze_structure(df, "1h")

        breakouts = report.events_of("BREAKOUT")
        self.assertEqual(len(breakouts), 1)
        event = breakouts[0]
        self.assertEqual(event["confirmation_state"], "PENDING")
        self.assertIsNone(event["confirmed_at_ts"])
        self.assertIsNone(event["confirmed_at_utc"])

    def test_failed_breakout_emits_invalidated_and_failed_events(self) -> None:
        df = self._breakout_frame()
        df.loc[26, ["open", "high", "low", "close"]] = [100.5, 102.0, 100.0, 100.5]

        report = analyze_structure(df, "1h")

        breakout = report.events_of("BREAKOUT")[0]
        self.assertEqual(breakout["confirmation_state"], "INVALIDATED")
        self.assertIsNone(breakout["confirmed_at_ts"])

        failed = report.events_of("FAILED_BREAKOUT")
        self.assertEqual(len(failed), 1)
        failed_event = failed[0]
        self.assertEqual(failed_event["ts"], _ts(26))
        self.assertEqual(failed_event["price"], 102.0)
        self.assertEqual(failed_event["level"], 101.0)
        self.assertEqual(failed_event["direction"], "BULLISH")
        self.assertEqual(failed_event["confirmation_state"], "INVALIDATED")
        self.assertEqual(failed_event["confirmed_at_ts"], _ts(27))
        self.assertEqual(failed_event["invalidation_price"], 101.0)
        self.assertEqual(
            failed_event["invalidation"],
            {"type": "failed", "price": 101.0},
        )

    def test_minor_fluctuation_below_minimum_atr_is_not_breakout(self) -> None:
        df = _flat(40)
        for i in range(25, 40):
            df.loc[i, ["open", "high", "low", "close"]] = [101.1, 101.5, 100.9, 101.1]
        atr = atr_series(df)
        expected_magnitude = (101.1 - 101.0) / float(atr.iloc[25])
        self.assertLess(expected_magnitude, BREAKOUT_MIN_ATR)

        report = analyze_structure(df, "1h")

        self.assertEqual(report.events_of("BREAKOUT", "FAILED_BREAKOUT", "RETEST"), [])
        minor = report.events_of("MINOR_FLUCTUATION")
        self.assertEqual(len(minor), 1)
        event = minor[0]
        self.assertEqual(event["direction"], "BULLISH")
        self.assertEqual(event["level"], 101.0)
        self.assertEqual(event["price"], 101.1)
        self.assertEqual(event["confirmation_state"], "CONFIRMED")
        self.assertIsNone(event["confirmed_at_ts"])
        self.assertIsNone(event["invalidation_price"])
        self.assertEqual(event["invalidation"], {})
        self.assertEqual(
            event["reason"],
            "close di atas channel hanya 0.05x ATR (< 0.25x) — bukan breakout",
        )

    def test_bearish_breakout_failed_and_invalidated(self) -> None:
        df = _flat(40)
        df.loc[25, ["open", "high", "low", "close"]] = [98.0, 99.0, 97.0, 98.0]
        df.loc[26, ["open", "high", "low", "close"]] = [99.5, 100.0, 98.5, 99.5]
        for i in range(27, 40):
            df.loc[i, ["open", "high", "low", "close"]] = [98.5, 98.6, 97.5, 98.5]

        report = analyze_structure(df, "1h")

        breakout = report.events_of("BREAKOUT")[0]
        self.assertEqual(breakout["direction"], "BEARISH")
        self.assertEqual(breakout["confirmation_state"], "INVALIDATED")
        failed = report.events_of("FAILED_BREAKOUT")[0]
        self.assertEqual(failed["ts"], _ts(26))
        self.assertEqual(failed["price"], 98.0)
        self.assertEqual(failed["level"], 99.0)
        self.assertEqual(failed["direction"], "BEARISH")
        self.assertEqual(failed["confirmed_at_ts"], _ts(27))
        self.assertEqual(
            failed["invalidation"],
            {"type": "failed", "price": 99.0},
        )


class BreakoutRetestTests(unittest.TestCase):
    """Area 8: Breakout retests."""

    def test_bullish_retest_confirms_breakout(self) -> None:
        df = _flat(40)
        df.loc[25, ["open", "high", "low", "close"]] = [102.0, 103.0, 100.0, 102.0]
        df.loc[26, ["open", "high", "low", "close"]] = [101.5, 102.0, 100.5, 101.5]
        for i in range(27, 40):
            df.loc[i, ["open", "high", "low", "close"]] = [101.5, 102.0, 101.5, 101.5]

        report = analyze_structure(df, "1h")

        breakout = report.events_of("BREAKOUT")[0]
        self.assertEqual(breakout["confirmation_state"], "CONFIRMED")
        self.assertEqual(breakout["confirmed_at_ts"], _ts(27))

        retests = report.events_of("RETEST")
        self.assertEqual(len(retests), 1)
        retest = retests[0]
        self.assertEqual(retest["event"], "RETEST")
        self.assertEqual(retest["ts"], _ts(26))
        self.assertEqual(retest["price"], 101.0)
        self.assertEqual(retest["level"], 101.0)
        self.assertEqual(retest["direction"], "BULLISH")
        self.assertEqual(retest["confirmation_state"], "CONFIRMED")
        self.assertEqual(retest["confirmed_at_ts"], _ts(27))
        self.assertEqual(retest["invalidation_price"], 101.0)
        self.assertEqual(
            retest["invalidation"],
            {"type": "close_back_inside", "price": 101.0},
        )

    def test_bearish_retest_confirms_breakout(self) -> None:
        df = _flat(40)
        df.loc[25, ["open", "high", "low", "close"]] = [98.0, 99.0, 97.0, 98.0]
        df.loc[26, ["open", "high", "low", "close"]] = [98.5, 99.5, 97.5, 98.5]
        for i in range(27, 40):
            df.loc[i, ["open", "high", "low", "close"]] = [98.5, 98.6, 97.5, 98.5]

        report = analyze_structure(df, "1h")

        breakout = report.events_of("BREAKOUT")[0]
        self.assertEqual(breakout["direction"], "BEARISH")
        self.assertEqual(breakout["confirmation_state"], "CONFIRMED")
        self.assertEqual(breakout["confirmed_at_ts"], _ts(27))

        retests = report.events_of("RETEST")
        self.assertEqual(len(retests), 1)
        retest = retests[0]
        self.assertEqual(retest["ts"], _ts(26))
        self.assertEqual(retest["price"], 99.0)
        self.assertEqual(retest["direction"], "BEARISH")
        self.assertEqual(retest["confirmed_at_ts"], _ts(27))
        self.assertEqual(
            retest["invalidation"],
            {"type": "close_back_inside", "price": 99.0},
        )


class PullbackTests(unittest.TestCase):
    """Area 9: Pullback detection."""

    def test_bullish_pullback_reports_retracement_and_leg_context(self) -> None:
        n = 40
        highs = [100.0] * n
        lows = [95.0] * n
        closes = [97.0] * n
        lows[10] = 90.0
        highs[20] = 110.0
        closes[39] = 100.0
        df = _frame(highs, lows, closes)
        atr_last = float(atr_series(df).iloc[-1])
        expected_leg_atr = round((110.0 - 90.0) / atr_last, 4)

        report = analyze_structure(df, "1h")

        pullback = report.pullback
        self.assertIsNotNone(pullback)
        assert pullback is not None
        self.assertEqual(pullback["event"], "PULLBACK")
        self.assertEqual(pullback["direction"], "BULLISH")
        self.assertEqual(pullback["ts"], _ts(39))
        self.assertEqual(pullback["price"], 100.0)
        self.assertEqual(pullback["level"], 90.0)
        self.assertEqual(pullback["confirmation_state"], "CONFIRMED")
        self.assertEqual(pullback["confirmed_at_ts"], _ts(40))
        self.assertEqual(pullback["invalidation_price"], 90.0)
        self.assertEqual(
            pullback["invalidation"],
            {
                "type": "close_below_leg",
                "price": 90.0,
                "note": "pullback berubah menjadi reversal bila leg dilanggar",
            },
        )
        self.assertEqual(pullback["retracement_pct"], 50.0)
        self.assertEqual(pullback["leg_atr"], expected_leg_atr)
        self.assertEqual(pullback["leg_high"], 110.0)
        self.assertEqual(pullback["leg_low"], 90.0)
        self.assertEqual(
            pullback["reason"],
            f"retracement 50.0% dari leg {expected_leg_atr:.2f}x ATR",
        )

    def test_bearish_pullback_reports_retracement_and_leg_context(self) -> None:
        n = 40
        highs = [100.0] * n
        lows = [95.0] * n
        closes = [97.0] * n
        highs[10] = 110.0
        lows[20] = 90.0
        closes[39] = 100.0
        df = _frame(highs, lows, closes)
        atr_last = float(atr_series(df).iloc[-1])
        expected_leg_atr = round((110.0 - 90.0) / atr_last, 4)

        report = analyze_structure(df, "1h")

        pullback = report.pullback
        self.assertIsNotNone(pullback)
        assert pullback is not None
        self.assertEqual(pullback["direction"], "BEARISH")
        self.assertEqual(pullback["level"], 110.0)
        self.assertEqual(pullback["invalidation_price"], 110.0)
        self.assertEqual(
            pullback["invalidation"],
            {
                "type": "close_above_leg",
                "price": 110.0,
                "note": "pullback berubah menjadi reversal bila leg dilanggar",
            },
        )
        self.assertEqual(pullback["retracement_pct"], 50.0)
        self.assertEqual(pullback["leg_atr"], expected_leg_atr)
        self.assertEqual(
            pullback["reason"],
            f"retracement 50.0% dari leg {expected_leg_atr:.2f}x ATR",
        )

    def test_pullback_rejects_shallow_deep_and_small_legs(self) -> None:
        n = 40
        for close in (109.5, 88.0):
            highs = [100.0] * n
            lows = [95.0] * n
            closes = [97.0] * n
            lows[10] = 90.0
            highs[20] = 110.0
            closes[39] = close
            highs[39] = max(highs[39], close)
            lows[39] = min(lows[39], close)
            report = analyze_structure(_frame(highs, lows, closes), "1h")
            self.assertIsNone(report.pullback)

        highs = [100.0] * n
        lows = [95.0] * n
        closes = [97.0] * n
        lows[10] = 94.9
        highs[20] = 100.1
        closes[39] = 97.0
        df = _frame(highs, lows, closes)
        report = analyze_structure(df, "1h")
        leg = 100.1 - 94.9
        atr_last = float(atr_series(df).iloc[-1])
        retrace = (100.1 - 97.0) / leg
        self.assertTrue(0.236 <= retrace <= 0.786)
        self.assertLess(leg / atr_last, 1.2)
        self.assertIsNone(report.pullback)


class RangeTests(unittest.TestCase):
    """Area 10: Range detection."""

    def test_range_detected_from_last_four_swings(self) -> None:
        df = _wave_frame()

        report = analyze_structure(df, "1h")

        self.assertEqual(report.atr, 2.0)
        self.assertEqual(len(report.swings), 18)
        self.assertEqual(RANGE_SWINGS, 4)
        range_state = report.range
        self.assertIsNotNone(range_state)
        assert range_state is not None
        self.assertEqual(range_state["event"], "RANGE")
        self.assertEqual(range_state["timeframe"], "1h")
        self.assertEqual(range_state["display_timeframe"], "H1")
        self.assertEqual(range_state["ts"], _ts(79))
        self.assertEqual(range_state["price"], 101.0)
        self.assertEqual(range_state["level"], 101.0)
        self.assertEqual(range_state["direction"], "NEUTRAL")
        self.assertEqual(range_state["confirmation_state"], "CONFIRMED")
        self.assertEqual(range_state["confirmed_at_ts"], _ts(80))
        self.assertIsNone(range_state["invalidation_price"])
        self.assertEqual(
            range_state["invalidation"],
            {
                "type": "close_outside_range",
                "price": 102.5,
                "note": "range berakhir bila close keluar dari batas",
            },
        )
        self.assertEqual(
            range_state["reason"],
            "4 swing terakhir dalam lebar 1.50x ATR",
        )
        self.assertEqual(range_state["upper"], 102.5)
        self.assertEqual(range_state["lower"], 99.5)
        self.assertEqual(range_state["width_atr"], 1.5)
        self.assertEqual(range_state["swing_count"], 4)

    def test_range_requires_at_least_four_swings(self) -> None:
        full = _wave_frame()
        cases = ((16, 2, False), (20, 3, False), (24, 4, True), (28, 5, True))
        for cut, expected_swings, has_range in cases:
            with self.subTest(cut=cut):
                df = full.iloc[:cut].reset_index(drop=True)
                report = analyze_structure(df, "1h")
                self.assertEqual(len(report.swings), expected_swings)
                self.assertEqual(report.range is not None, has_range)

    def test_range_rejected_when_width_exceeds_limit(self) -> None:
        wide_wave = _wave_frame(amplitude=2.0)

        report = analyze_structure(wide_wave, "1h")

        self.assertEqual(len(report.swings), 18)
        self.assertIsNone(report.range)
        # Lebar 4.0 > 1.5 x ATR (~2.19).
        self.assertGreater(4.0, 1.5 * report.atr)

    def test_range_uses_recent_swings_despite_early_spike(self) -> None:
        idx = np.arange(80)
        close = 101.0 + 0.5 * np.sin(2.0 * np.pi * idx / 8.0)
        highs = close + 1.0
        highs[5] = 200.0
        df = _frame(highs, close - 1.0, close)

        report = analyze_structure(df, "1h")

        self.assertEqual(len(report.swings), 19)
        self.assertIsNotNone(report.range)
        assert report.range is not None
        self.assertEqual(report.range["upper"], 102.5)
        self.assertEqual(report.range["lower"], 99.5)
        self.assertEqual(report.range["price"], 101.0)

    def test_flat_market_has_no_structure(self) -> None:
        report = analyze_structure(_flat(40), "1h")

        self.assertEqual(report.atr, 2.0)
        self.assertEqual(report.swings, [])
        self.assertEqual(report.labels, [])
        self.assertEqual(
            report.trend,
            {
                "trend": "UNDEFINED",
                "last_high": None,
                "last_low": None,
                "weakening": False,
            },
        )
        self.assertEqual(report.dominant, "UNDEFINED")
        self.assertEqual(report.bias, "NEUTRAL")
        self.assertIsNone(report.pullback)
        self.assertIsNone(report.range)
        self.assertEqual(report.events, [])


class StructuralInvalidationTests(unittest.TestCase):
    """Area 11: Structural invalidation."""

    def test_every_structural_event_carries_typed_invalidation(self) -> None:
        report = analyze_structure(make_ohlcv(n=300, seed=11), "1h")

        counts = Counter(e["event"] for e in report.events)
        self.assertEqual(
            counts,
            Counter(
                {
                    "BREAKOUT": 14,
                    "CHoCH": 13,
                    "MINOR_FLUCTUATION": 12,
                    "BOS": 8,
                    "LIQUIDITY_SWEEP": 8,
                    "FAILED_BREAKOUT": 7,
                    "RETEST": 4,
                }
            ),
        )
        for event in report.events:
            if event["event"] == "MINOR_FLUCTUATION":
                self.assertEqual(event["invalidation"], {})
                self.assertIsNone(event["invalidation_price"])
                continue
            invalidation = event["invalidation"]
            self.assertIsInstance(invalidation, dict)
            self.assertIn("type", invalidation)
            self.assertIn("price", invalidation)
            self.assertEqual(event["invalidation_price"], invalidation["price"])
            if event["event"] in ("BREAKOUT", "RETEST"):
                self.assertEqual(invalidation["type"], "close_back_inside")
                self.assertEqual(invalidation["price"], event["level"])
            elif event["event"] == "FAILED_BREAKOUT":
                self.assertEqual(invalidation["type"], "failed")
                self.assertEqual(invalidation["price"], event["level"])
            elif event["event"] == "LIQUIDITY_SWEEP":
                expected_type = (
                    "close_above" if event["direction"] == "BEARISH" else "close_below"
                )
                self.assertEqual(invalidation["type"], expected_type)
                self.assertEqual(invalidation["price"], event["price"])
            elif event["event"] in ("BOS", "CHoCH"):
                expected_type = (
                    "close_below" if event["direction"] == "BULLISH" else "close_above"
                )
                self.assertEqual(invalidation["type"], expected_type)

    def test_event_ids_are_unique_and_deterministic(self) -> None:
        report = analyze_structure(make_ohlcv(n=300, seed=11), "1h")

        ids = [e["event_id"] for e in report.events]
        self.assertEqual(len(set(ids)), len(ids))
        for index, event in enumerate(report.events):
            self.assertEqual(
                event["event_id"],
                f"1h:{event['event']}:{event['ts']}:{index}",
            )
            if event["confirmed_at_ts"] is not None:
                self.assertGreaterEqual(
                    int(event["confirmed_at_ts"]), int(event["ts"])
                )


_TFS = ("1h", "15m", "5m", "1m")


def _restamp(df: pd.DataFrame, tf: str) -> pd.DataFrame:
    out = df.copy()
    out["timestamp"] = START_MS + np.arange(len(out), dtype="int64") * TF_MS[tf]
    return out


def _bos_frame() -> pd.DataFrame:
    highs = [98.0] * 30
    lows = [95.0] * 30
    closes = [96.0] * 30
    highs[10] = 105.0
    highs[20] = 110.0
    closes[20] = 110.0
    return _frame(highs, lows, closes, "1h")


def _pivot_frame() -> pd.DataFrame:
    highs = [100.0] * 20
    lows = [99.0] * 20
    closes = [100.0] * 20
    highs[5] = 105.0
    return _frame(highs, lows, closes, "1h")


def _hold_frame(tf: str) -> pd.DataFrame:
    highs = [101.0] * 40
    lows = [99.0] * 40
    closes = [100.0] * 40
    highs[25] = 103.0
    lows[25] = 101.5
    closes[25] = 103.0
    for i in range(26, 40):
        highs[i] = 104.0
        lows[i] = 102.0
        closes[i] = 103.0
    return _frame(highs, lows, closes, tf)


def _retest_frame(tf: str) -> pd.DataFrame:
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
    return _frame(highs, lows, closes, tf)


def _fail_frame(tf: str) -> pd.DataFrame:
    highs = [101.0] * 40
    lows = [99.0] * 40
    closes = [100.0] * 40
    highs[25] = 103.0
    closes[25] = 103.0
    highs[26] = 101.0
    lows[26] = 99.5
    closes[26] = 100.5
    return _frame(highs, lows, closes, tf)


def _sweep_frame() -> pd.DataFrame:
    highs = [101.0] * 30
    lows = [99.0] * 30
    closes = [100.0] * 30
    highs[10] = 105.0
    lows[10] = 96.0
    highs[14] = 106.0
    closes[14] = 104.0
    return _frame(highs, lows, closes, "1h")


def _noisy(tf: str, n: int = 160) -> pd.DataFrame:
    k = PIVOT_K[tf]
    period = 4 * (k + 1)
    idx = np.arange(n)
    close = 101.0 + 0.5 * (1 - idx / n) * np.sin(2 * np.pi * idx / period)
    return _frame(close + 1.0, close - 1.0, close, tf)


def _ambiguous(tf: str) -> pd.DataFrame:
    highs = [101.0] * 60
    lows = [99.0] * 60
    closes = [100.0] * 60
    highs[10] = 115.0
    lows[20] = 90.0
    highs[30] = 120.0
    lows[40] = 85.0
    return _frame(highs, lows, closes, tf)


def _minor(tf: str) -> pd.DataFrame:
    highs = [101.0] * 40
    lows = [99.0] * 40
    closes = [100.0] * 40
    highs[25] = 101.1
    lows[25] = 99.5
    closes[25] = 101.05
    return _frame(highs, lows, closes, tf)


def _snapshot(report) -> str:
    payload = {
        "swings": [
            (s.kind, s.index, s.ts, s.price, s.confirmed_index, s.confirmed_ts)
            for s in report.swings
        ],
        "labels": report.labels,
        "events": report.events,
        "pullback": report.pullback,
        "range": report.range,
        "trend": report.trend,
        "dominant": report.dominant,
        "bias": report.bias,
        "atr": report.atr,
        "last_price": report.last_price,
        "last_ts": report.last_ts,
        "summary": report.summary(),
    }
    return json.dumps(payload, sort_keys=True, default=str)


def _shift_normalized(report, delta: int = 0) -> dict:
    return {
        "swings": [
            (s.kind, s.index, s.price, s.confirmed_index) for s in report.swings
        ],
        "labels": [
            (label["event"], label["bar_index"], label["price"])
            for label in report.labels
        ],
        "events": [
            (
                event["event"],
                event["confirmation_state"],
                event.get("direction"),
                event["ts"] - delta,
                (
                    None
                    if event["confirmed_at_ts"] is None
                    else event["confirmed_at_ts"] - delta
                ),
                event.get("level"),
                event.get("price"),
                event.get("invalidation"),
            )
            for event in report.events
        ],
        "summary": {
            key: report.summary()[key]
            for key in ("bars", "atr", "swings", "dominant", "bias", "event_counts")
        },
        "trend": report.trend,
        "pullback_present": report.pullback is not None,
        "range_present": report.range is not None,
    }


def _event_key(event: dict) -> tuple:
    return (event["ts"], event["event"])


class TemporalCorrectnessTests(unittest.TestCase):
    """Area 12: Temporal correctness (occurrence vs confirmation, close availability)."""

    def test_bos_emitted_at_crossing_open_but_confirmed_at_candle_close(self) -> None:
        df = _bos_frame()
        for plen in (19, 20):
            prefix = analyze_structure(df.iloc[:plen].reset_index(drop=True), "1h")
            self.assertEqual(prefix.events_of("BOS", "CHoCH"), [])

        report = analyze_structure(df.iloc[:21].reset_index(drop=True), "1h")
        bos = report.events_of("BOS")
        self.assertEqual(len(bos), 1)
        event = bos[0]
        self.assertEqual(event["direction"], "BULLISH")
        self.assertEqual(event["confirmation_state"], "CONFIRMED")
        self.assertEqual(event["ts"], _ts(20))
        self.assertEqual(event["confirmed_at_ts"], _ts(20) + TF_MS["1h"])
        self.assertEqual(event["broken_swing_ts"], _ts(10) + 3 * TF_MS["1h"])
        self.assertGreater(event["confirmed_at_ts"], event["ts"])

    def test_wick_only_crossing_does_not_emit_bos_or_choch(self) -> None:
        df = _bos_frame()
        df.loc[20, "open"] = 104.0
        df.loc[20, "high"] = 110.0
        df.loc[20, "close"] = 104.0

        report = analyze_structure(df, "1h")

        self.assertEqual(report.events_of("BOS", "CHoCH"), [])

    def test_closed_frame_excludes_candle_until_close_availability(self) -> None:
        df = _bos_frame()
        step = TF_MS["1h"]
        before_close = closed_frame(df, "1h", _ts(20) + step - 1)
        at_close = closed_frame(df, "1h", _ts(20) + step)

        self.assertEqual(len(before_close), 20)
        self.assertEqual(len(at_close), 21)
        self.assertEqual(
            analyze_structure(before_close, "1h").events_of("BOS", "CHoCH"), []
        )
        bos = analyze_structure(at_close, "1h").events_of("BOS")
        self.assertEqual(len(bos), 1)
        self.assertEqual(bos[0]["ts"], _ts(20))

    def test_swing_and_label_available_only_after_confirmation_window(self) -> None:
        df = _pivot_frame()
        early = analyze_structure(df.iloc[:8].reset_index(drop=True), "1h")
        self.assertEqual(early.swings, [])
        self.assertEqual(early.labels, [])

        for plen in (9, 20):
            report = analyze_structure(df.iloc[:plen].reset_index(drop=True), "1h")
            self.assertEqual(
                [(s.kind, s.index, s.confirmed_index) for s in report.swings],
                [("HIGH", 5, 8)],
            )
            self.assertEqual(len(report.labels), 1)
            label = report.labels[0]
            self.assertEqual(label["event"], "HH")
            self.assertEqual(label["ts"], _ts(8))
            self.assertEqual(label["confirmation_ts"], _ts(9))

    def test_breakout_waits_for_confirm_window_per_timeframe(self) -> None:
        for tf in _TFS:
            with self.subTest(tf=tf):
                confirm_n = BREAKOUT_CONFIRM_N[tf]
                df = _hold_frame(tf)

                pending_report = analyze_structure(
                    df.iloc[: 25 + confirm_n].reset_index(drop=True), tf
                )
                pending = pending_report.events_of("BREAKOUT")
                self.assertEqual(len(pending), 1)
                self.assertEqual(pending[0]["confirmation_state"], "PENDING")
                self.assertIsNone(pending[0]["confirmed_at_ts"])
                self.assertEqual(pending[0]["ts"], _ts(25, tf))

                confirmed_report = analyze_structure(
                    df.iloc[: 26 + confirm_n].reset_index(drop=True), tf
                )
                confirmed = confirmed_report.events_of("BREAKOUT")
                self.assertEqual(len(confirmed), 1)
                self.assertEqual(confirmed[0]["confirmation_state"], "CONFIRMED")
                self.assertEqual(
                    confirmed[0]["confirmed_at_ts"], _ts(26 + confirm_n, tf)
                )

    def test_retest_available_only_after_breakout_and_retest_close(self) -> None:
        for tf in _TFS:
            with self.subTest(tf=tf):
                df = _retest_frame(tf)
                self.assertEqual(
                    analyze_structure(
                        df.iloc[:25].reset_index(drop=True), tf
                    ).events,
                    [],
                )
                pending = analyze_structure(
                    df.iloc[:26].reset_index(drop=True), tf
                )
                self.assertEqual(
                    [
                        (e["event"], e["confirmation_state"])
                        for e in pending.events
                    ],
                    [("BREAKOUT", "PENDING")],
                )
                self.assertEqual(pending.events[0]["ts"], _ts(25, tf))

                for plen in (27, 40):
                    report = analyze_structure(
                        df.iloc[:plen].reset_index(drop=True), tf
                    )
                    events = report.events_of("BREAKOUT", "RETEST")
                    self.assertEqual(
                        [
                            (e["event"], e["confirmation_state"])
                            for e in events
                        ],
                        [("BREAKOUT", "CONFIRMED"), ("RETEST", "CONFIRMED")],
                    )
                    self.assertEqual(events[0]["ts"], _ts(25, tf))
                    self.assertEqual(events[1]["ts"], _ts(26, tf))
                    for event in events:
                        self.assertEqual(event["confirmed_at_ts"], _ts(27, tf))

    def test_failed_breakout_available_at_failure_candle_close(self) -> None:
        for tf in _TFS:
            with self.subTest(tf=tf):
                df = _fail_frame(tf)
                pending = analyze_structure(
                    df.iloc[:26].reset_index(drop=True), tf
                )
                self.assertEqual(
                    [
                        (e["event"], e["confirmation_state"])
                        for e in pending.events
                    ],
                    [("BREAKOUT", "PENDING")],
                )

                for plen in (27, 40):
                    report = analyze_structure(
                        df.iloc[:plen].reset_index(drop=True), tf
                    )
                    events = report.events_of("BREAKOUT", "FAILED_BREAKOUT")
                    self.assertEqual(
                        [
                            (e["event"], e["confirmation_state"])
                            for e in events
                        ],
                        [
                            ("BREAKOUT", "INVALIDATED"),
                            ("FAILED_BREAKOUT", "INVALIDATED"),
                        ],
                    )
                    breakout, failed = events
                    self.assertIsNone(breakout["confirmed_at_ts"])
                    self.assertEqual(
                        breakout["invalidation"]["type"], "close_back_inside"
                    )
                    self.assertEqual(breakout["invalidation"]["price"], 101.0)
                    self.assertEqual(failed["ts"], _ts(26, tf))
                    self.assertEqual(failed["confirmed_at_ts"], _ts(27, tf))
                    self.assertEqual(
                        failed["invalidation"], {"type": "failed", "price": 101.0}
                    )

    def test_liquidity_sweep_available_only_after_sweep_candle_close(self) -> None:
        df = _sweep_frame()
        early = analyze_structure(df.iloc[:14].reset_index(drop=True), "1h")
        self.assertEqual(early.events_of("LIQUIDITY_SWEEP"), [])

        report = analyze_structure(df.iloc[:15].reset_index(drop=True), "1h")
        events = report.events_of("LIQUIDITY_SWEEP")
        self.assertEqual(len(events), 1)
        event = events[0]
        self.assertEqual(event["direction"], "BEARISH")
        self.assertEqual(event["confirmation_state"], "CONFIRMED")
        self.assertEqual(event["ts"], _ts(14))
        self.assertEqual(event["confirmed_at_ts"], _ts(15))
        self.assertEqual(event["level"], 105.0)
        self.assertEqual(event["price"], 106.0)
        self.assertEqual(event["invalidation"]["type"], "close_above")
        self.assertEqual(event["invalidation"]["price"], 106.0)

    def test_pullback_and_range_use_last_bar_with_next_bar_availability(self) -> None:
        ambiguous = analyze_structure(_ambiguous("1h"), "1h")
        pullback = ambiguous.pullback
        self.assertEqual(pullback["event"], "PULLBACK")
        self.assertEqual(pullback["direction"], "BEARISH")
        self.assertEqual(pullback["level"], 120.0)
        self.assertEqual(pullback["ts"], _ts(59))
        self.assertEqual(pullback["confirmed_at_ts"], _ts(60))
        self.assertEqual(pullback["confirmation_state"], "CONFIRMED")
        self.assertEqual(pullback["event_id"], "")
        self.assertNotIn(pullback, ambiguous.events)
        self.assertEqual(ambiguous.summary()["event_counts"], {})
        self.assertIsNone(ambiguous.range)

        noisy = analyze_structure(_noisy("1h"), "1h")
        range_event = noisy.range
        self.assertEqual(range_event["event"], "RANGE")
        self.assertEqual(range_event["ts"], _ts(159))
        self.assertEqual(range_event["confirmed_at_ts"], _ts(160))
        self.assertEqual(range_event["confirmation_state"], "CONFIRMED")
        self.assertEqual(range_event["event_id"], "")
        self.assertEqual(range_event["swing_count"], 4)
        self.assertNotIn(range_event, noisy.events)
        self.assertEqual(noisy.summary()["event_counts"], {})


class DeterminismTests(unittest.TestCase):
    """Area 13: Determinism."""

    def test_repeated_analysis_of_identical_inputs_is_identical(self) -> None:
        for tf in _TFS:
            with self.subTest(tf=tf):
                df = _restamp(make_ohlcv(n=200, seed=11), tf)
                first = analyze_structure(df, tf)
                second = analyze_structure(df.copy(), tf)
                third = analyze_structure(
                    _restamp(make_ohlcv(n=200, seed=11), tf), tf
                )

                self.assertEqual(_snapshot(first), _snapshot(second))
                self.assertEqual(_snapshot(first), _snapshot(third))

    def test_event_ordering_ids_and_confirmation_states_are_deterministic(self) -> None:
        for tf in _TFS:
            with self.subTest(tf=tf):
                df = _restamp(make_ohlcv(n=200, seed=11), tf)
                report = analyze_structure(df, tf)
                timestamps = [event["ts"] for event in report.events]
                self.assertEqual(timestamps, sorted(timestamps))

                ids = [event["event_id"] for event in report.events]
                self.assertEqual(len(ids), len(set(ids)))
                for index, event in enumerate(report.events):
                    self.assertEqual(
                        event["event_id"],
                        f"{tf}:{event['event']}:{event['ts']}:{index}",
                    )
                    self.assertIn(
                        event["confirmation_state"],
                        ("PENDING", "CONFIRMED", "INVALIDATED"),
                    )
                    if event["confirmation_state"] == "PENDING":
                        self.assertIsNone(event["confirmed_at_ts"])

                step = TF_MS[tf]
                self.assertTrue(
                    all((e["ts"] - START_MS) % step == 0 for e in report.events)
                )
                self.assertTrue(
                    all(
                        e["confirmed_at_ts"] is None
                        or (e["confirmed_at_ts"] - START_MS) % step == 0
                        for e in report.events
                    )
                )
                self.assertTrue(
                    all(
                        (s.ts - START_MS) % step == 0
                        and (s.confirmed_ts - START_MS) % step == 0
                        for s in report.swings
                    )
                )
                summary = report.summary()
                self.assertEqual(summary["bars"], len(df))
                self.assertEqual(summary["last_ts"], report.last_ts)

    def test_analysis_is_invariant_to_uniform_timestamp_shift(self) -> None:
        for tf in _TFS:
            with self.subTest(tf=tf):
                df = _restamp(make_ohlcv(n=200, seed=11), tf)
                delta = 137 * TF_MS[tf]
                shifted = df.copy()
                shifted["timestamp"] = df["timestamp"] + delta

                base = analyze_structure(df, tf)
                moved = analyze_structure(shifted, tf)

                self.assertEqual(
                    _shift_normalized(base), _shift_normalized(moved, delta)
                )
                self.assertEqual(len(base.events), len(moved.events))
                for original, shifted_event in zip(base.events, moved.events):
                    self.assertEqual(shifted_event["ts"], original["ts"] + delta)
                    if original["confirmed_at_ts"] is None:
                        self.assertIsNone(shifted_event["confirmed_at_ts"])
                    else:
                        self.assertEqual(
                            shifted_event["confirmed_at_ts"],
                            original["confirmed_at_ts"] + delta,
                        )
                self.assertEqual(moved.last_ts, base.last_ts + delta)


class AsOfReproducibilityTests(unittest.TestCase):
    """Area 14: Historical as-of reproducibility."""

    def test_prefix_events_do_not_depend_on_future_candles(self) -> None:
        for tf in _TFS:
            with self.subTest(tf=tf):
                df = _restamp(make_ohlcv(n=200, seed=11), tf)
                full = analyze_structure(df, tf)
                full_by_key = {}
                for event in full.events:
                    full_by_key.setdefault(_event_key(event), []).append(event)

                for cut in (30, 60, 90, 120, 160, 200):
                    prefix = analyze_structure(
                        df.iloc[:cut].reset_index(drop=True), tf
                    )
                    for event in prefix.events:
                        if event["confirmation_state"] == "PENDING":
                            continue
                        candidates = full_by_key.get(_event_key(event), [])
                        self.assertTrue(
                            any(candidate == event for candidate in candidates),
                            msg=f"{tf} cut={cut} event={event['event']} "
                            f"ts={event['ts']}",
                        )

    def test_prefix_swings_and_labels_use_only_confirmed_history(self) -> None:
        for tf in _TFS:
            with self.subTest(tf=tf):
                df = _restamp(make_ohlcv(n=200, seed=11), tf)
                full = analyze_structure(df, tf)
                for cut in (30, 60, 90, 120, 160, 200):
                    prefix_df = df.iloc[:cut].reset_index(drop=True)
                    prefix = analyze_structure(prefix_df, tf)
                    last_ts = int(prefix_df["timestamp"].iloc[-1])

                    expected_swings = [
                        (s.kind, s.index, s.price, s.confirmed_index, s.confirmed_ts)
                        for s in full.swings
                        if s.confirmed_ts <= last_ts
                    ]
                    actual_swings = [
                        (s.kind, s.index, s.price, s.confirmed_index, s.confirmed_ts)
                        for s in prefix.swings
                    ]
                    self.assertEqual(actual_swings, expected_swings)

                    expected_labels = [
                        label for label in full.labels if label["ts"] <= last_ts
                    ]
                    self.assertEqual(prefix.labels, expected_labels)

    def test_historical_events_available_at_confirmation_cutoff(self) -> None:
        for tf in _TFS:
            with self.subTest(tf=tf):
                df = _restamp(make_ohlcv(n=200, seed=11), tf)
                full = analyze_structure(df, tf)
                step = TF_MS[tf]
                for cut in (40, 70, 100, 140, 180, 200):
                    prefix_df = df.iloc[:cut].reset_index(drop=True)
                    prefix = analyze_structure(prefix_df, tf)
                    last_ts = int(prefix_df["timestamp"].iloc[-1])
                    cutoff = last_ts + step
                    prefix_by_key = {
                        _event_key(event): event for event in prefix.events
                    }
                    for event in full.events:
                        if (
                            event["ts"] <= last_ts
                            and event["confirmed_at_ts"] is not None
                            and event["confirmed_at_ts"] <= cutoff
                        ):
                            self.assertIn(_event_key(event), prefix_by_key)
                            self.assertEqual(
                                prefix_by_key[_event_key(event)], event
                            )
                    closed = closed_frame(df, tf, cutoff)
                    self.assertEqual(len(closed), cut)

    def test_pending_breakout_may_confirm_or_invalidate_with_later_candles(self) -> None:
        for tf in _TFS:
            with self.subTest(tf=tf):
                df = _restamp(make_ohlcv(n=220, seed=11), tf)
                full = analyze_structure(df, tf)
                for cut, final_state, expected_level in (
                    (28, "CONFIRMED", 29705.87503734),
                    (29, "INVALIDATED", 29549.63666046),
                ):
                    prefix = analyze_structure(
                        df.iloc[:cut].reset_index(drop=True), tf
                    )
                    pending = [
                        event
                        for event in prefix.events
                        if event["event"] == "BREAKOUT"
                        and event["confirmation_state"] == "PENDING"
                    ]
                    self.assertEqual(len(pending), 1)
                    event = pending[0]
                    self.assertEqual(event["direction"], "BEARISH")
                    self.assertEqual(event["ts"], _ts(cut - 1, tf))
                    self.assertAlmostEqual(event["level"], expected_level, places=6)

                    matches = [
                        candidate
                        for candidate in full.events
                        if candidate["event"] == event["event"]
                        and candidate["ts"] == event["ts"]
                    ]
                    self.assertEqual(len(matches), 1)
                    later = matches[0]
                    self.assertEqual(later["confirmation_state"], final_state)
                    self.assertEqual(later["direction"], "BEARISH")
                    self.assertAlmostEqual(later["level"], event["level"], places=6)
                    if final_state == "CONFIRMED":
                        self.assertEqual(later["confirmed_at_ts"], _ts(29, tf))
                    else:
                        self.assertIsNone(later["confirmed_at_ts"])

    def test_pullback_and_range_are_recomputed_from_prefix_tail(self) -> None:
        ambiguous = _ambiguous("1h")
        full = analyze_structure(ambiguous, "1h")
        prefix = analyze_structure(ambiguous.iloc[:50].reset_index(drop=True), "1h")
        self.assertEqual(full.pullback["ts"], _ts(59))
        self.assertEqual(full.pullback["confirmed_at_ts"], _ts(60))
        self.assertEqual(prefix.pullback["ts"], _ts(49))
        self.assertEqual(prefix.pullback["confirmed_at_ts"], _ts(50))
        self.assertNotEqual(prefix.pullback["ts"], full.pullback["ts"])

        noisy = _noisy("1h")
        full_range = analyze_structure(noisy, "1h").range
        prefix_range = analyze_structure(
            noisy.iloc[:120].reset_index(drop=True), "1h"
        ).range
        self.assertEqual(full_range["ts"], _ts(159))
        self.assertEqual(full_range["confirmed_at_ts"], _ts(160))
        self.assertEqual(prefix_range["ts"], _ts(119))
        self.assertEqual(prefix_range["confirmed_at_ts"], _ts(120))
        self.assertEqual(prefix_range["event_id"], "")
        self.assertNotEqual(prefix_range["ts"], full_range["ts"])


class InsufficientDataAndNoisyMarketTests(unittest.TestCase):
    """Area 15: Insufficient-data and noisy-market behavior."""

    def test_empty_and_none_inputs_produce_undefined_report(self) -> None:
        for tf in _TFS:
            with self.subTest(tf=tf):
                report = analyze_structure(_frame([], [], [], tf), tf)
                self.assertEqual(report.bars, 0)
                self.assertEqual(report.atr, 0.0)
                self.assertEqual(report.swings, [])
                self.assertEqual(report.labels, [])
                self.assertEqual(report.events, [])
                self.assertEqual(
                    report.trend, {"trend": "UNDEFINED", "weakening": False}
                )
                self.assertEqual(report.dominant, "UNDEFINED")
                self.assertEqual(report.bias, "NEUTRAL")
                self.assertIsNone(report.last_price)
                self.assertIsNone(report.last_ts)
                self.assertIsNone(report.pullback)
                self.assertIsNone(report.range)
                summary = report.summary()
                self.assertEqual(summary["bars"], 0)
                self.assertEqual(summary["event_counts"], {})

        none_report = analyze_structure(None, "1h")
        self.assertEqual(none_report.bars, 0)
        self.assertEqual(
            none_report.trend, {"trend": "UNDEFINED", "weakening": False}
        )

    def test_insufficient_confirmation_window_yields_no_swings(self) -> None:
        for tf in _TFS:
            with self.subTest(tf=tf):
                k = PIVOT_K[tf]
                n = 2 * k
                df = _frame([100.0] * n, [99.0] * n, [100.0] * n, tf)
                report = analyze_structure(df, tf)
                self.assertEqual(report.swings, [])
                self.assertEqual(report.labels, [])
                self.assertEqual(report.events, [])
                self.assertEqual(report.atr, 0.0)

    def test_minimum_window_confirms_single_swing_and_label(self) -> None:
        for tf in _TFS:
            with self.subTest(tf=tf):
                k = PIVOT_K[tf]
                n = 2 * k + 1
                highs = [100.0] * n
                highs[k] = 105.0
                df = _frame(highs, [99.0] * n, [100.0] * n, tf)
                report = analyze_structure(df, tf)

                self.assertEqual(len(report.swings), 1)
                swing = report.swings[0]
                self.assertEqual(
                    (swing.kind, swing.index, swing.price, swing.confirmed_index),
                    ("HIGH", k, 105.0, 2 * k),
                )
                self.assertEqual(len(report.labels), 1)
                label = report.labels[0]
                self.assertEqual(label["event"], "HH")
                self.assertEqual(label["ts"], _ts(2 * k, tf))
                self.assertEqual(label["confirmation_ts"], _ts(2 * k + 1, tf))
                self.assertEqual(
                    report.trend,
                    {
                        "trend": "UNDEFINED",
                        "last_high": "HH",
                        "last_low": None,
                        "weakening": False,
                    },
                )
                self.assertEqual(report.events, [])
                self.assertEqual(report.bias, "NEUTRAL")

    def test_flat_market_all_timeframes_has_no_structure(self) -> None:
        for tf in _TFS:
            with self.subTest(tf=tf):
                report = analyze_structure(_flat(40, tf=tf), tf)
                self.assertEqual(report.atr, 2.0)
                self.assertEqual(report.swings, [])
                self.assertEqual(report.events, [])
                self.assertEqual(
                    report.trend,
                    {
                        "trend": "UNDEFINED",
                        "last_high": None,
                        "last_low": None,
                        "weakening": False,
                    },
                )
                self.assertEqual(report.dominant, "UNDEFINED")
                self.assertEqual(report.bias, "NEUTRAL")
                self.assertIsNone(report.pullback)
                self.assertIsNone(report.range)

    def test_noisy_sideways_market_is_mixed_without_actionable_events(self) -> None:
        expected_swings = {"1h": 20, "15m": 16, "5m": 13, "1m": 11}
        for tf in _TFS:
            with self.subTest(tf=tf):
                report = analyze_structure(_noisy(tf), tf)
                self.assertEqual(len(report.swings), expected_swings[tf])
                self.assertEqual(
                    report.trend,
                    {
                        "trend": "MIXED",
                        "last_high": "LH",
                        "last_low": "HL",
                        "weakening": True,
                    },
                )
                self.assertEqual(report.dominant, "UNDEFINED")
                self.assertEqual(report.bias, "NEUTRAL")
                self.assertEqual(report.events, [])
                self.assertEqual(report.summary()["event_counts"], {})
                self.assertIsNone(report.pullback)

                range_event = report.range
                self.assertIsNotNone(range_event)
                self.assertEqual(range_event["event"], "RANGE")
                self.assertEqual(range_event["swing_count"], 4)
                self.assertEqual(range_event["ts"], _ts(159, tf))
                self.assertEqual(range_event["confirmed_at_ts"], _ts(160, tf))
                self.assertEqual(range_event["event_id"], "")
                self.assertLessEqual(
                    range_event["width_atr"], RANGE_MAX_WIDTH_ATR
                )

    def test_ambiguous_structure_is_mixed_without_directional_bias(self) -> None:
        for tf in _TFS:
            with self.subTest(tf=tf):
                report = analyze_structure(_ambiguous(tf), tf)
                self.assertEqual(
                    [(s.kind, s.index, s.price) for s in report.swings],
                    [
                        ("HIGH", 10, 115.0),
                        ("LOW", 20, 90.0),
                        ("HIGH", 30, 120.0),
                        ("LOW", 40, 85.0),
                    ],
                )
                self.assertEqual(
                    [label["event"] for label in report.labels],
                    ["HH", "HL", "HH", "LL"],
                )
                self.assertEqual(
                    report.trend,
                    {
                        "trend": "MIXED",
                        "last_high": "HH",
                        "last_low": "LL",
                        "weakening": True,
                    },
                )
                self.assertEqual(report.dominant, "UNDEFINED")
                self.assertEqual(report.bias, "NEUTRAL")
                self.assertEqual(report.events, [])
                self.assertEqual(report.summary()["event_counts"], {})
                self.assertEqual(report.pullback["direction"], "BEARISH")
                self.assertIsNone(report.range)

    def test_minor_fluctuation_is_confirmed_but_non_actionable(self) -> None:
        for tf in _TFS:
            with self.subTest(tf=tf):
                report = analyze_structure(_minor(tf), tf)
                self.assertEqual(
                    report.summary()["event_counts"], {"MINOR_FLUCTUATION": 1}
                )
                self.assertEqual(
                    [(s.kind, s.index) for s in report.swings], [("HIGH", 25)]
                )
                self.assertEqual(len(report.events), 1)
                event = report.events[0]
                self.assertEqual(event["event"], "MINOR_FLUCTUATION")
                self.assertEqual(event["confirmation_state"], "CONFIRMED")
                self.assertEqual(event["direction"], "BULLISH")
                self.assertEqual(event["ts"], _ts(25, tf))
                self.assertIsNone(event["confirmed_at_ts"])
                self.assertEqual(event["invalidation"], {})
                self.assertIsNone(event["invalidation_price"])
                self.assertIsNone(report.pullback)
                self.assertIsNone(report.range)
                self.assertEqual(report.dominant, "UNDEFINED")
                self.assertEqual(report.bias, "NEUTRAL")


if __name__ == "__main__":
    unittest.main()
