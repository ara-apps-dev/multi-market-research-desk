"""Phase C.3.1 — Market State Engine contract tests (tests/test_stage8_state.py).

Isolated classification contracts against analysis/state.py (read-only).
"""

from __future__ import annotations

import json
import math
import unittest
from datetime import datetime, timezone

import pandas as pd

from analysis.mtf import timeframe_ms
from analysis.state import (
    ALL_STATES,
    BREAKOUT,
    BREAKOUT_FAILURE,
    CONFIRM_BARS,
    COOLDOWN_BARS_H1,
    PULLBACK,
    POTENTIAL_REVERSAL,
    RANGE,
    RECENT_BARS,
    STRUCTURAL_REVERSAL,
    StateReport,
    TRANSITION,
    TREND_DOWN,
    TREND_UP,
    UNCERTAIN,
    WEAKENING,
    _prev_candidate,
    candidate_state,
    evaluate_state,
)
from analysis.structure import StructureReport, analyze_structure
from tests.helpers import START_MS, make_ohlcv

TF = "1h"
LAST_TS = START_MS + 50 * 3_600_000
EVENT_TS = LAST_TS - 3_600_000


def _report(
    trend: dict[str, object],
    *,
    timeframe: str = TF,
    bars: int = 60,
    last_ts: int | None = LAST_TS,
    events: list[dict[str, object]] | None = None,
    pullback: dict[str, object] | None = None,
    range_: dict[str, object] | None = None,
) -> StructureReport:
    return StructureReport(
        timeframe=timeframe,
        bars=bars,
        atr=10.0,
        swings=[],
        labels=[],
        events=list(events or []),
        trend=trend,
        pullback=pullback,
        range=range_,
        last_ts=last_ts,
    )


def _event(
    kind: str,
    direction: str,
    ts: int,
    *,
    event_id: str,
    **extra: object,
) -> dict[str, object]:
    event: dict[str, object] = {
        "event": kind,
        "direction": direction,
        "ts": ts,
        "event_id": event_id,
        "display_timeframe": "H1",
    }
    event.update(extra)
    return event


UP_TREND = {"trend": "UP", "weakening": False, "last_high": "HH", "last_low": "HL"}
DOWN_TREND = {"trend": "DOWN", "weakening": False, "last_high": "LH", "last_low": "LL"}


class Stage8StateClassificationTests(unittest.TestCase):
    def test_bullish_trend_classification(self):
        structure = _report(
            {
                "trend": "UP",
                "weakening": False,
                "last_high": "HH",
                "last_low": "HL",
            }
        )
        result = candidate_state(structure, TF)
        self.assertEqual(result["state"], TREND_UP)
        self.assertEqual(result["direction"], "UP")
        self.assertEqual(result["since_ts"], LAST_TS)
        self.assertEqual(result["reason"], ["struktur HH + HL"])

    def test_bearish_trend_classification(self):
        structure = _report(
            {
                "trend": "DOWN",
                "weakening": False,
                "last_high": "LH",
                "last_low": "LL",
            }
        )
        result = candidate_state(structure, TF)
        self.assertEqual(result["state"], TREND_DOWN)
        self.assertEqual(result["direction"], "DOWN")
        self.assertEqual(result["since_ts"], LAST_TS)
        self.assertEqual(result["reason"], ["struktur LH + LL"])

    def test_insufficient_evidence(self):
        empty = StructureReport(
            timeframe=TF,
            bars=0,
            atr=0.0,
            swings=[],
            labels=[],
            last_ts=None,
        )
        result = candidate_state(empty, TF)
        self.assertEqual(result["state"], UNCERTAIN)
        self.assertEqual(result["direction"], "NEUTRAL")
        self.assertEqual(result["reason"], ["data tidak cukup"])
        self.assertEqual(result["event_ids"], [])
        self.assertIsNone(result["since_ts"])

        mixed = _report({"trend": "MIXED", "weakening": False})
        result = candidate_state(mixed, TF)
        self.assertEqual(result["state"], UNCERTAIN)
        self.assertEqual(result["direction"], "NEUTRAL")

    def test_empty_input(self):
        report = evaluate_state(None, {}, {})
        self.assertEqual(report.timeframe, TF)
        self.assertEqual(report.state, UNCERTAIN)
        self.assertEqual(report.prev_state, UNCERTAIN)
        self.assertEqual(report.direction, "NEUTRAL")
        self.assertEqual(report.reason, ["data utama tidak tersedia"])
        self.assertIn(report.state, ALL_STATES)

    def test_deterministic_classification(self):
        structure = _report(
            {
                "trend": "UP",
                "weakening": False,
                "last_high": "HH",
                "last_low": "HL",
            }
        )
        first = candidate_state(structure, TF)
        second = candidate_state(structure, TF)
        self.assertEqual(first, second)
        self.assertIn(first["state"], ALL_STATES)

        df = make_ohlcv(n=120, seed=7)
        a = candidate_state(analyze_structure(df, TF), TF)
        b = candidate_state(analyze_structure(df, TF), TF)
        self.assertEqual(a, b)
        self.assertIn(a["state"], ALL_STATES)
        self.assertIn(a["direction"], ("UP", "DOWN", "NEUTRAL"))


class Stage8StatePrecedenceTests(unittest.TestCase):
    def test_choch_and_liquidity_sweep_structural_reversal(self):
        choch = _event("CHoCH", "BULLISH", EVENT_TS, event_id="1h:CHoCH:1")
        sweep = _event("LIQUIDITY_SWEEP", "BULLISH", EVENT_TS, event_id="1h:SWEEP:2")
        with self.subTest("CHoCH plus matching sweep"):
            result = candidate_state(
                _report(UP_TREND, events=[choch, sweep]), TF
            )
            self.assertEqual(result["state"], STRUCTURAL_REVERSAL)
            self.assertEqual(result["direction"], "UP")
            self.assertEqual(result["since_ts"], EVENT_TS)
            self.assertEqual(
                result["reason"],
                ["CHoCH BULLISH + liquidity sweep pada H1"],
            )
            self.assertEqual(
                result["event_ids"], ["1h:CHoCH:1", "1h:SWEEP:2"]
            )
        with self.subTest("CHoCH without sweep"):
            result = candidate_state(_report(UP_TREND, events=[choch]), TF)
            self.assertEqual(result["state"], TREND_UP)
        with self.subTest("CHoCH with opposite sweep"):
            opposite = _event(
                "LIQUIDITY_SWEEP", "BEARISH", EVENT_TS, event_id="1h:SWEEP:3"
            )
            result = candidate_state(
                _report(UP_TREND, events=[choch, opposite]), TF
            )
            self.assertEqual(result["state"], TREND_UP)
            self.assertEqual(result["direction"], "UP")

    def test_failed_breakout_precedes_breakout(self):
        failed = _event(
            "FAILED_BREAKOUT", "BEARISH", EVENT_TS, event_id="1h:FAILED:1"
        )
        breakout = _event(
            "BREAKOUT",
            "BULLISH",
            EVENT_TS,
            event_id="1h:BREAKOUT:2",
            confirmation_state="CONFIRMED",
        )
        with self.subTest("failed breakout outranks breakout"):
            result = candidate_state(
                _report(UP_TREND, events=[breakout, failed]), TF
            )
            self.assertEqual(result["state"], BREAKOUT_FAILURE)
            self.assertEqual(result["direction"], "DOWN")
            self.assertEqual(result["since_ts"], EVENT_TS)
            self.assertEqual(result["event_ids"], ["1h:FAILED:1"])
            self.assertEqual(result["reason"], ["failed breakout terkonfirmasi"])
        with self.subTest("invalidated breakout is not a breakout"):
            invalidated = _event(
                "BREAKOUT",
                "BULLISH",
                EVENT_TS,
                event_id="1h:BREAKOUT:3",
                confirmation_state="INVALIDATED",
            )
            result = candidate_state(_report(UP_TREND, events=[invalidated]), TF)
            self.assertEqual(result["state"], TREND_UP)

    def test_potential_reversal_precedes_weakening(self):
        weakening_trend = {
            "trend": "MIXED",
            "weakening": True,
            "last_high": "LH",
            "last_low": "HL",
        }
        sweep = _event(
            "LIQUIDITY_SWEEP", "BEARISH", EVENT_TS, event_id="1h:SWEEP:4"
        )
        with self.subTest("weakening plus opposite sweep"):
            result = candidate_state(
                _report(weakening_trend, events=[sweep]), TF
            )
            self.assertEqual(result["state"], POTENTIAL_REVERSAL)
            self.assertEqual(result["direction"], "DOWN")
            self.assertEqual(result["since_ts"], EVENT_TS)
            self.assertEqual(result["event_ids"], ["1h:SWEEP:4"])
            self.assertEqual(
                result["reason"],
                ["tren melemah", "liquidity sweep BEARISH melawan tren"],
            )
        with self.subTest("mixed weakening without sweep"):
            result = candidate_state(_report(weakening_trend), TF)
            self.assertEqual(result["state"], WEAKENING)
            self.assertEqual(result["direction"], "UP")
            self.assertEqual(result["since_ts"], LAST_TS)
            self.assertEqual(
                result["reason"],
                ["struktur campuran (LH/HL): tren melemah"],
            )
            self.assertEqual(result["event_ids"], [])

    def test_pullback_and_range_classification(self):
        pb_ts = LAST_TS - 1_800_000
        with self.subTest("pullback in uptrend"):
            result = candidate_state(
                _report(
                    UP_TREND,
                    pullback={"retracement_pct": 38.5, "ts": pb_ts},
                ),
                TF,
            )
            self.assertEqual(result["state"], PULLBACK)
            self.assertEqual(result["direction"], "UP")
            self.assertEqual(result["since_ts"], pb_ts)
            self.assertEqual(
                result["reason"], ["pullback 38.5% dalam tren naik"]
            )
            self.assertEqual(result["event_ids"], [])
        with self.subTest("pullback in downtrend"):
            result = candidate_state(
                _report(
                    DOWN_TREND,
                    pullback={"retracement_pct": 61.0, "ts": pb_ts},
                ),
                TF,
            )
            self.assertEqual(result["state"], PULLBACK)
            self.assertEqual(result["direction"], "DOWN")
            self.assertEqual(result["since_ts"], pb_ts)
            self.assertEqual(
                result["reason"], ["pullback 61.0% dalam tren turun"]
            )
        with self.subTest("range without trend"):
            result = candidate_state(
                _report({}, range_={"width_atr": 2.5, "ts": pb_ts}), TF
            )
            self.assertEqual(result["state"], RANGE)
            self.assertEqual(result["direction"], "NEUTRAL")
            self.assertEqual(result["since_ts"], pb_ts)
            self.assertEqual(
                result["reason"], ["range 2.5x ATR tanpa tren jelas"]
            )
            self.assertEqual(result["event_ids"], [])

    def test_trend_result_links_structural_evidence(self):
        ts1 = LAST_TS - 7_200_000
        ts2 = LAST_TS - 3_600_000
        bos = _event("BOS", "BULLISH", ts1, event_id="1h:BOS:1")
        choch = _event("CHoCH", "BULLISH", ts2, event_id="1h:CHoCH:2")
        with self.subTest("latest BOS/CHoCH provides event id and since_ts"):
            result = candidate_state(
                _report(UP_TREND, events=[bos, choch]), TF
            )
            self.assertEqual(result["state"], TREND_UP)
            self.assertEqual(result["direction"], "UP")
            self.assertEqual(result["event_ids"], ["1h:CHoCH:2"])
            self.assertEqual(result["since_ts"], ts2)
        with self.subTest("BOS-only evidence in downtrend"):
            result = candidate_state(_report(DOWN_TREND, events=[bos]), TF)
            self.assertEqual(result["state"], TREND_DOWN)
            self.assertEqual(result["event_ids"], ["1h:BOS:1"])
            self.assertEqual(result["since_ts"], ts1)
        with self.subTest("no structural events falls back to last_ts"):
            result = candidate_state(_report(DOWN_TREND), TF)
            self.assertEqual(result["state"], TREND_DOWN)
            self.assertEqual(result["event_ids"], [])
            self.assertEqual(result["since_ts"], LAST_TS)


class _Context:
    def __init__(self, frames: dict[str, pd.DataFrame]) -> None:
        self.frames = frames


def _ramp(tf: str, n: int = 50) -> pd.DataFrame:
    """Synthetic upward-trending OHLCV for timeframe tf ending at LAST_TS."""
    step = timeframe_ms(tf)
    rows = []
    for i in range(n):
        close = 100.0 + 0.6 * i + 1.5 * math.sin(2.0 * math.pi * i / 6.0)
        rows.append(
            {
                "timestamp": LAST_TS - (n - 1 - i) * step,
                "open": close,
                "high": close + 0.5,
                "low": close - 0.5,
                "close": close,
                "volume": 1.0,
            }
        )
    return pd.DataFrame(rows)


def _ramp_frame(n: int = 50) -> pd.DataFrame:
    """Synthetic upward-trending OHLCV ending at LAST_TS (1h).

    Deterministic fixture; analyze_structure on df.iloc[:-2] yields TREND_UP.
    """
    return _ramp(TF, n)


_COOLDOWN_MSG = (
    f"perubahan belum terkonfirmasi {CONFIRM_BARS[TF]} candle → tahan state sebelumnya"
)


class Stage8StateHysteresisTests(unittest.TestCase):
    def test_hysteresis_reconstructs_prev_from_history(self):
        with self.subTest("history frame reconstructs prev TREND_UP"):
            result = evaluate_state(
                _Context({TF: _ramp_frame()}), {TF: _report(UP_TREND)}, {}
            )
            self.assertEqual(result.prev_state, TREND_UP)
            self.assertEqual(result.state, TREND_UP)
            self.assertEqual(result.direction, "UP")
            self.assertFalse(result.cooldown_applied)
            self.assertIsNone(result.transition)
            self.assertEqual(result.reason, ["struktur HH + HL"])
            self.assertEqual(result.supporting_event_ids, [])
            self.assertEqual(result.since_ts, LAST_TS)
        with self.subTest("missing frames → prev UNCERTAIN, hold cooldown"):
            result = evaluate_state(_Context({}), {TF: _report(UP_TREND)}, {})
            self.assertEqual(result.prev_state, UNCERTAIN)
            self.assertEqual(result.state, UNCERTAIN)
            self.assertEqual(result.direction, "NEUTRAL")
            self.assertTrue(result.cooldown_applied)
            self.assertIsNone(result.transition)
            self.assertEqual(
                result.reason, ["struktur HH + HL", _COOLDOWN_MSG]
            )
        with self.subTest("short frame (<= confirm_bars+1) → prev UNCERTAIN"):
            self.assertLessEqual(3, CONFIRM_BARS[TF] + 1)
            result = evaluate_state(
                _Context({TF: _ramp_frame(3)}), {TF: _report(UP_TREND)}, {}
            )
            self.assertEqual(result.prev_state, UNCERTAIN)
            self.assertEqual(result.state, UNCERTAIN)
            self.assertTrue(result.cooldown_applied)
            self.assertEqual(
                result.reason, ["struktur HH + HL", _COOLDOWN_MSG]
            )
        with self.subTest("non-trend change held at prev trend state"):
            pb_ts = LAST_TS - 1_800_000
            result = evaluate_state(
                _Context({TF: _ramp_frame()}),
                {
                    TF: _report(
                        UP_TREND,
                        pullback={"retracement_pct": 38.5, "ts": pb_ts},
                    )
                },
                {},
            )
            self.assertEqual(result.prev_state, TREND_UP)
            self.assertEqual(result.state, TREND_UP)
            self.assertEqual(result.direction, "UP")
            self.assertTrue(result.cooldown_applied)
            self.assertEqual(result.since_ts, pb_ts)
            self.assertEqual(
                result.reason,
                ["pullback 38.5% dalam tren naik", _COOLDOWN_MSG],
            )

    def test_direct_trend_flip_with_structural_evidence(self):
        ctx = _Context({TF: _ramp_frame()})
        boundary_ts = LAST_TS - COOLDOWN_BARS_H1 * timeframe_ms(TF)
        blocked_note = "flip langsung antar tren diblokir; wajib TRANSITION"
        with self.subTest("recent BOS at exact 5-bar cooldown boundary"):
            bos = _event(
                "BOS", "BEARISH", boundary_ts, event_id="1h:BOS:boundary"
            )
            result = evaluate_state(
                ctx, {TF: _report(DOWN_TREND, events=[bos])}, {}
            )
            self.assertEqual(result.prev_state, TREND_UP)
            self.assertEqual(result.state, TRANSITION)
            self.assertEqual(result.direction, "NEUTRAL")
            self.assertFalse(result.cooldown_applied)
            self.assertEqual(result.supporting_event_ids, ["1h:BOS:boundary"])
            self.assertEqual(result.since_ts, boundary_ts)
            self.assertEqual(
                result.reason,
                [
                    "struktur LH + LL",
                    "flip langsung antar tren diblokir → TRANSITION",
                ],
            )
            self.assertEqual(
                result.transition,
                {
                    "detected": True,
                    "from": TREND_UP,
                    "to": TREND_DOWN,
                    "event": "direct_trend_flip_blocked",
                    "confirmation_level": None,
                    "invalidation": None,
                    "note": blocked_note,
                },
            )
        with self.subTest("recent CHoCH also bypasses cooldown hold"):
            choch = _event(
                "CHoCH", "BEARISH", EVENT_TS, event_id="1h:CHoCH:ev"
            )
            result = evaluate_state(
                ctx, {TF: _report(DOWN_TREND, events=[choch])}, {}
            )
            self.assertEqual(result.state, TRANSITION)
            self.assertFalse(result.cooldown_applied)
            self.assertEqual(result.supporting_event_ids, ["1h:CHoCH:ev"])
            self.assertEqual(result.since_ts, EVENT_TS)
            self.assertEqual(result.transition["event"], "direct_trend_flip_blocked")

    def test_trend_flip_without_sufficient_structural_evidence(self):
        ctx = _Context({TF: _ramp_frame()})
        flip_note = "flip arah tren tanpa event struktural → TRANSITION sementara"
        with self.subTest("no events"):
            result = evaluate_state(ctx, {TF: _report(DOWN_TREND)}, {})
            self.assertEqual(result.prev_state, TREND_UP)
            self.assertEqual(result.state, TRANSITION)
            self.assertEqual(result.direction, "NEUTRAL")
            self.assertFalse(result.cooldown_applied)
            self.assertEqual(result.supporting_event_ids, [])
            self.assertEqual(result.since_ts, LAST_TS)
            self.assertEqual(
                result.reason,
                [
                    "struktur LH + LL",
                    "flip arah tanpa event struktural → TRANSITION",
                ],
            )
            self.assertEqual(
                result.transition,
                {
                    "detected": True,
                    "from": TREND_UP,
                    "to": TREND_DOWN,
                    "event": "trend_flip_without_structural_event",
                    "confirmation_level": None,
                    "invalidation": None,
                    "note": flip_note,
                },
            )
        with self.subTest("BOS 1 ms outside 5-bar cooldown window"):
            stale_ts = (
                LAST_TS - COOLDOWN_BARS_H1 * timeframe_ms(TF) - 1
            )
            stale = _event(
                "BOS", "BEARISH", stale_ts, event_id="1h:BOS:stale"
            )
            result = evaluate_state(
                ctx, {TF: _report(DOWN_TREND, events=[stale])}, {}
            )
            self.assertEqual(result.state, TRANSITION)
            self.assertFalse(result.cooldown_applied)
            self.assertEqual(
                result.transition["event"], "trend_flip_without_structural_event"
            )
            self.assertEqual(
                result.supporting_event_ids, ["1h:BOS:stale"]
            )
            self.assertEqual(result.since_ts, stale_ts)
        with self.subTest("liquidity sweep is not structural flip evidence"):
            sweep = _event(
                "LIQUIDITY_SWEEP", "BEARISH", EVENT_TS, event_id="1h:SWEEP:ev"
            )
            result = evaluate_state(
                ctx, {TF: _report(DOWN_TREND, events=[sweep])}, {}
            )
            self.assertEqual(result.state, TRANSITION)
            self.assertFalse(result.cooldown_applied)
            self.assertEqual(
                result.transition["event"], "trend_flip_without_structural_event"
            )
            self.assertEqual(result.supporting_event_ids, [])
            self.assertEqual(result.since_ts, LAST_TS)

    def test_timeframe_specific_bias(self):
        mixed_weakening = {
            "trend": "MIXED",
            "weakening": True,
            "last_high": "LH",
            "last_low": "HL",
        }
        structures = {
            "1h": _report(UP_TREND),
            "15m": _report(DOWN_TREND, timeframe="15m"),
            "5m": _report({}, timeframe="5m", bars=0, last_ts=None),
            "1m": _report(mixed_weakening, timeframe="1m"),
        }
        expected_bias = {
            "1h": "UP",
            "15m": "DOWN",
            "5m": "NEUTRAL",
            "1m": "UP",
        }
        with self.subTest("primary 1h reports bias for every structure"):
            result = evaluate_state(
                _Context({TF: _ramp_frame()}), structures, {}
            )
            self.assertEqual(result.timeframe, "1h")
            self.assertEqual(result.state, TREND_UP)
            self.assertEqual(result.bias, expected_bias)
        with self.subTest("primary 15m evaluated independently, full bias"):
            result = evaluate_state(
                _Context({}), structures, {}, primary="15m"
            )
            self.assertEqual(result.timeframe, "15m")
            self.assertEqual(result.prev_state, UNCERTAIN)
            self.assertEqual(result.state, UNCERTAIN)
            self.assertTrue(result.cooldown_applied)
            self.assertEqual(result.bias, expected_bias)
        with self.subTest("primary absent from structures"):
            result = evaluate_state(
                _Context({}),
                {"1h": _report(UP_TREND)},
                {},
                primary="5m",
            )
            self.assertEqual(result.timeframe, "5m")
            self.assertEqual(result.state, UNCERTAIN)
            self.assertEqual(result.prev_state, UNCERTAIN)
            self.assertEqual(result.reason, ["data utama tidak tersedia"])
            self.assertFalse(result.cooldown_applied)
            self.assertIsNone(result.transition)
            self.assertEqual(result.bias, {})
        with self.subTest("primary present but bars == 0"):
            result = evaluate_state(
                _Context({}),
                {
                    "5m": _report({}, timeframe="5m", bars=0, last_ts=None),
                    "1h": _report(UP_TREND),
                },
                {},
                primary="5m",
            )
            self.assertEqual(result.timeframe, "5m")
            self.assertEqual(result.state, UNCERTAIN)
            self.assertEqual(result.reason, ["data utama tidak tersedia"])
            self.assertEqual(result.bias, {})

    def test_override_direction_since_ts_and_evidence_consistency(self):
        pb_ts = LAST_TS - 1_800_000
        with self.subTest("held trend override keeps direction, current since_ts"):
            result = evaluate_state(
                _Context({TF: _ramp_frame()}),
                {
                    TF: _report(
                        UP_TREND,
                        pullback={"retracement_pct": 38.5, "ts": pb_ts},
                    )
                },
                {},
            )
            self.assertEqual(result.state, TREND_UP)
            self.assertEqual(result.prev_state, TREND_UP)
            self.assertEqual(result.direction, "UP")
            self.assertTrue(result.cooldown_applied)
            self.assertEqual(result.since_ts, pb_ts)
            self.assertEqual(result.supporting_event_ids, [])
            self.assertIsNone(result.transition)
        with self.subTest("transition override neutral direction with evidence"):
            bos = _event("BOS", "BEARISH", EVENT_TS, event_id="1h:BOS:ev")
            result = evaluate_state(
                _Context({TF: _ramp_frame()}),
                {TF: _report(DOWN_TREND, events=[bos])},
                {},
            )
            self.assertEqual(result.state, TRANSITION)
            self.assertEqual(result.prev_state, TREND_UP)
            self.assertEqual(result.direction, "NEUTRAL")
            self.assertEqual(result.since_ts, EVENT_TS)
            self.assertEqual(result.supporting_event_ids, ["1h:BOS:ev"])
            self.assertFalse(result.cooldown_applied)
            self.assertEqual(
                result.transition,
                {
                    "detected": True,
                    "from": TREND_UP,
                    "to": TREND_DOWN,
                    "event": "direct_trend_flip_blocked",
                    "confirmation_level": None,
                    "invalidation": None,
                    "note": "flip langsung antar tren diblokir; wajib TRANSITION",
                },
            )
        with self.subTest("held UNCERTAIN from missing history"):
            rg_ts = LAST_TS - 2_400_000
            result = evaluate_state(
                _Context({}),
                {TF: _report({}, range_={"width_atr": 2.5, "ts": rg_ts})},
                {},
            )
            self.assertEqual(result.state, UNCERTAIN)
            self.assertEqual(result.prev_state, UNCERTAIN)
            self.assertEqual(result.direction, "NEUTRAL")
            self.assertTrue(result.cooldown_applied)
            self.assertEqual(result.since_ts, rg_ts)
            self.assertEqual(result.supporting_event_ids, [])
            self.assertEqual(
                result.reason,
                ["range 2.5x ATR tanpa tren jelas", _COOLDOWN_MSG],
            )


class Stage8StateContractTests(unittest.TestCase):
    def test_prev_candidate_truncation_and_minimum_history(self):
        for tf in ("1h", "15m", "5m", "1m"):
            bars = CONFIRM_BARS[tf]
            step = timeframe_ms(tf)
            with self.subTest("exact iloc[:-bars] truncation", tf=tf):
                df = _ramp(tf, 50)
                expected = candidate_state(
                    analyze_structure(
                        df.iloc[:-bars].reset_index(drop=True), tf
                    ),
                    tf,
                )
                self.assertEqual(_prev_candidate(_Context({tf: df}), tf), expected)
            with self.subTest("trailing bars excluded from history", tf=tf):
                df = _ramp(tf, 50)
                mutated = df.copy()
                mutated.iloc[-bars:, 1:5] = mutated.iloc[-bars:, 1:5] * 5.0
                self.assertEqual(
                    _prev_candidate(_Context({tf: mutated}), tf),
                    _prev_candidate(_Context({tf: df}), tf),
                )
            with self.subTest("bars + 1 rows → fixed 2-key UNCERTAIN", tf=tf):
                df = _ramp(tf, bars + 1)
                self.assertEqual(
                    _prev_candidate(_Context({tf: df}), tf),
                    {"state": UNCERTAIN, "direction": "NEUTRAL"},
                )
            with self.subTest("bars + 2 rows → truncated frame evaluated", tf=tf):
                df = _ramp(tf, bars + 2)
                self.assertEqual(
                    _prev_candidate(_Context({tf: df}), tf),
                    {
                        "state": UNCERTAIN,
                        "direction": "NEUTRAL",
                        "reason": ["struktur tidak menentukan (mixed/undefined)"],
                        "event_ids": [],
                        "since_ts": LAST_TS - bars * step,
                    },
                )

    def test_event_window_boundaries_and_timestamp_semantics(self):
        for tf in ("1h", "15m", "5m", "1m"):
            window = RECENT_BARS[tf]
            step = timeframe_ms(tf)
            boundary = LAST_TS - window * step
            with self.subTest("exact lower bound inclusive", tf=tf):
                choch = _event(
                    "CHoCH", "BULLISH", boundary, event_id=f"{tf}:CHoCH:b"
                )
                sweep = _event(
                    "LIQUIDITY_SWEEP",
                    "BULLISH",
                    boundary,
                    event_id=f"{tf}:SWEEP:b",
                )
                result = candidate_state(
                    _report(UP_TREND, timeframe=tf, events=[choch, sweep]),
                    tf,
                )
                self.assertEqual(result["state"], STRUCTURAL_REVERSAL)
                self.assertEqual(result["direction"], "UP")
                self.assertEqual(result["since_ts"], boundary)
            with self.subTest("1 ms before lower bound excluded", tf=tf):
                outside = boundary - 1
                choch = _event(
                    "CHoCH", "BULLISH", outside, event_id=f"{tf}:CHoCH:o"
                )
                sweep = _event(
                    "LIQUIDITY_SWEEP",
                    "BULLISH",
                    outside,
                    event_id=f"{tf}:SWEEP:o",
                )
                result = candidate_state(
                    _report(UP_TREND, timeframe=tf, events=[choch, sweep]),
                    tf,
                )
                self.assertEqual(result["state"], TREND_UP)
                self.assertEqual(result["direction"], "UP")
                self.assertEqual(result["event_ids"], [f"{tf}:CHoCH:o"])
                self.assertEqual(result["since_ts"], outside)
            with self.subTest("1 ms inside lower bound included", tf=tf):
                inside = boundary + 1
                choch = _event(
                    "CHoCH", "BULLISH", inside, event_id=f"{tf}:CHoCH:i"
                )
                sweep = _event(
                    "LIQUIDITY_SWEEP",
                    "BULLISH",
                    inside,
                    event_id=f"{tf}:SWEEP:i",
                )
                result = candidate_state(
                    _report(UP_TREND, timeframe=tf, events=[choch, sweep]),
                    tf,
                )
                self.assertEqual(result["state"], STRUCTURAL_REVERSAL)
                self.assertEqual(result["direction"], "UP")
                self.assertEqual(result["since_ts"], inside)
            with self.subTest(
                "confirmed after last_ts excluded despite ts in window",
                tf=tf,
            ):
                future_confirm = LAST_TS + window * step
                choch = _event(
                    "CHoCH",
                    "BULLISH",
                    boundary,
                    event_id=f"{tf}:CHoCH:fc",
                    confirmed_at_ts=future_confirm,
                )
                sweep = _event(
                    "LIQUIDITY_SWEEP",
                    "BULLISH",
                    boundary,
                    event_id=f"{tf}:SWEEP:fc",
                    confirmed_at_ts=future_confirm,
                )
                result = candidate_state(
                    _report(UP_TREND, timeframe=tf, events=[choch, sweep]),
                    tf,
                )
                self.assertEqual(result["state"], TREND_UP)
                self.assertEqual(result["direction"], "UP")
                self.assertEqual(result["event_ids"], [])
                outside = boundary - 1
                stale_confirm = LAST_TS - step
                choch_out = _event(
                    "CHoCH",
                    "BULLISH",
                    outside,
                    event_id=f"{tf}:CHoCH:sc",
                    confirmed_at_ts=stale_confirm,
                )
                sweep_out = _event(
                    "LIQUIDITY_SWEEP",
                    "BULLISH",
                    outside,
                    event_id=f"{tf}:SWEEP:sc",
                    confirmed_at_ts=stale_confirm,
                )
                result = candidate_state(
                    _report(
                        UP_TREND, timeframe=tf, events=[choch_out, sweep_out]
                    ),
                    tf,
                )
                self.assertEqual(result["state"], TREND_UP)
                self.assertEqual(result["direction"], "UP")
            with self.subTest("window anchored to structure last_ts", tf=tf):
                choch = _event(
                    "CHoCH", "BULLISH", boundary, event_id=f"{tf}:CHoCH:anc"
                )
                sweep = _event(
                    "LIQUIDITY_SWEEP",
                    "BULLISH",
                    boundary,
                    event_id=f"{tf}:SWEEP:anc",
                )
                original = candidate_state(
                    _report(UP_TREND, timeframe=tf, events=[choch, sweep]),
                    tf,
                )
                self.assertEqual(original["state"], STRUCTURAL_REVERSAL)
                shifted = candidate_state(
                    _report(
                        UP_TREND,
                        timeframe=tf,
                        last_ts=LAST_TS + 1,
                        events=[choch, sweep],
                    ),
                    tf,
                )
                self.assertEqual(shifted["state"], TREND_UP)
                self.assertEqual(shifted["direction"], "UP")
        with self.subTest("non-1h cooldown window boundary (15m)"):
            tf = "15m"
            step = timeframe_ms(tf)
            ctx = _Context({tf: _ramp(tf, 50)})
            boundary = LAST_TS - RECENT_BARS[tf] * step
            with self.subTest("BOS at boundary bypasses hold"):
                bos = _event("BOS", "BEARISH", boundary, event_id="15m:BOS:b")
                result = evaluate_state(
                    ctx,
                    {tf: _report(DOWN_TREND, timeframe=tf, events=[bos])},
                    {},
                    primary=tf,
                )
                self.assertEqual(result.prev_state, BREAKOUT)
                self.assertEqual(result.state, TREND_DOWN)
                self.assertFalse(result.cooldown_applied)
                self.assertIsNone(result.transition)
                self.assertEqual(result.supporting_event_ids, ["15m:BOS:b"])
                self.assertEqual(result.since_ts, boundary)
            with self.subTest("BOS 1 ms before boundary holds prev state"):
                stale = boundary - 1
                bos = _event("BOS", "BEARISH", stale, event_id="15m:BOS:s")
                result = evaluate_state(
                    ctx,
                    {tf: _report(DOWN_TREND, timeframe=tf, events=[bos])},
                    {},
                    primary=tf,
                )
                self.assertEqual(result.prev_state, BREAKOUT)
                self.assertEqual(result.state, BREAKOUT)
                self.assertTrue(result.cooldown_applied)
                self.assertIsNone(result.transition)
                self.assertEqual(
                    result.reason,
                    [
                        "struktur LH + LL",
                        "perubahan belum terkonfirmasi 3 candle → tahan state sebelumnya",
                    ],
                )
        with self.subTest("future-dated CHoCH+sweep excluded from as-of"):
            step = timeframe_ms(TF)
            future = LAST_TS + step
            base = candidate_state(_report(UP_TREND), TF)
            choch = _event(
                "CHoCH", "BULLISH", future, event_id="1h:CHoCH:future"
            )
            sweep = _event(
                "LIQUIDITY_SWEEP", "BULLISH", future, event_id="1h:SWEEP:future"
            )
            result = candidate_state(
                _report(UP_TREND, events=[choch, sweep]), TF
            )
            self.assertEqual(result, base)
        with self.subTest("future-dated BOS excluded from trend evidence"):
            step = timeframe_ms(TF)
            future = LAST_TS + step
            base = candidate_state(_report(DOWN_TREND), TF)
            bos = _event("BOS", "BEARISH", future, event_id="1h:BOS:future")
            result = candidate_state(_report(DOWN_TREND, events=[bos]), TF)
            self.assertEqual(result, base)
        with self.subTest("future-dated BOS not recent structural evidence"):
            step = timeframe_ms(TF)
            future = LAST_TS + step
            bos = _event("BOS", "BEARISH", future, event_id="1h:BOS:future")
            result = evaluate_state(
                _Context({TF: _ramp_frame()}),
                {TF: _report(DOWN_TREND, events=[bos])},
                {},
            )
            self.assertEqual(result.state, TRANSITION)
            self.assertEqual(
                result.transition["event"],
                "trend_flip_without_structural_event",
            )
            self.assertEqual(result.supporting_event_ids, [])
            self.assertEqual(result.since_ts, LAST_TS)

    def test_multi_event_selection_and_ordering(self):
        step = timeframe_ms(TF)
        older = _event(
            "BREAKOUT",
            "BULLISH",
            EVENT_TS - step,
            event_id="1h:BREAKOUT:1",
            confirmation_state="CONFIRMED",
        )
        newer = _event(
            "BREAKOUT",
            "BEARISH",
            EVENT_TS,
            event_id="1h:BREAKOUT:2",
            confirmation_state="PENDING",
        )
        with self.subTest("confirmed BREAKOUT wins over newer PENDING"):
            result = candidate_state(
                _report(UP_TREND, events=[older, newer]), TF
            )
            self.assertEqual(result["state"], BREAKOUT)
            self.assertEqual(result["direction"], "UP")
            self.assertEqual(result["reason"], ["breakout BULLISH (CONFIRMED)"])
            self.assertEqual(result["event_ids"], ["1h:BREAKOUT:1"])
            self.assertEqual(result["since_ts"], EVENT_TS - step)
        with self.subTest("confirmed selection by ts, not list position"):
            result = candidate_state(
                _report(UP_TREND, events=[newer, older]), TF
            )
            self.assertEqual(result["event_ids"], ["1h:BREAKOUT:1"])
            self.assertEqual(result["direction"], "UP")
        with self.subTest("equal ts tie keeps first in event list"):
            tied = _event(
                "BREAKOUT",
                "BULLISH",
                EVENT_TS,
                event_id="1h:BREAKOUT:tie",
                confirmation_state="CONFIRMED",
            )
            result = candidate_state(
                _report(UP_TREND, events=[tied, newer]), TF
            )
            self.assertEqual(result["event_ids"], ["1h:BREAKOUT:tie"])
            self.assertEqual(result["direction"], "UP")
        with self.subTest("INVALIDATED breakout skipped for older eligible"):
            dropped = _event(
                "BREAKOUT",
                "BEARISH",
                EVENT_TS,
                event_id="1h:BREAKOUT:inv",
                confirmation_state="INVALIDATED",
            )
            result = candidate_state(
                _report(UP_TREND, events=[dropped, older]), TF
            )
            self.assertEqual(result["state"], BREAKOUT)
            self.assertEqual(result["direction"], "UP")
            self.assertEqual(result["event_ids"], ["1h:BREAKOUT:1"])
            self.assertEqual(result["since_ts"], EVENT_TS - step)
        with self.subTest("only INVALIDATED breakouts → no BREAKOUT"):
            dropped = _event(
                "BREAKOUT",
                "BEARISH",
                EVENT_TS,
                event_id="1h:BREAKOUT:inv",
                confirmation_state="INVALIDATED",
            )
            result = candidate_state(_report(UP_TREND, events=[dropped]), TF)
            self.assertEqual(result["state"], TREND_UP)
            self.assertEqual(result["event_ids"], [])
        with self.subTest("CHoCH pairing uses latest CHoCH direction"):
            bull = _event(
                "CHoCH", "BULLISH", EVENT_TS - 2 * step, event_id="1h:CHoCH:1"
            )
            bear = _event("CHoCH", "BEARISH", EVENT_TS, event_id="1h:CHoCH:2")
            sweep_bull = _event(
                "LIQUIDITY_SWEEP",
                "BULLISH",
                EVENT_TS - step,
                event_id="1h:SWEEP:1",
            )
            result = candidate_state(
                _report(UP_TREND, events=[bull, bear, sweep_bull]), TF
            )
            self.assertEqual(result["state"], TREND_UP)
            self.assertEqual(result["direction"], "UP")
            self.assertEqual(result["event_ids"], ["1h:CHoCH:2"])
            self.assertEqual(result["since_ts"], EVENT_TS)
            self.assertEqual(result["reason"], ["struktur HH + HL"])
        with self.subTest("CHoCH first then sweeps in input order"):
            bull = _event(
                "CHoCH", "BULLISH", EVENT_TS - 2 * step, event_id="1h:CHoCH:1"
            )
            bear = _event("CHoCH", "BEARISH", EVENT_TS, event_id="1h:CHoCH:2")
            sweep_bull = _event(
                "LIQUIDITY_SWEEP",
                "BULLISH",
                EVENT_TS - step,
                event_id="1h:SWEEP:1",
            )
            sweep_bear = _event(
                "LIQUIDITY_SWEEP",
                "BEARISH",
                EVENT_TS - step // 2,
                event_id="1h:SWEEP:2",
            )
            result = candidate_state(
                _report(
                    UP_TREND, events=[bear, bull, sweep_bull, sweep_bear]
                ),
                TF,
            )
            self.assertEqual(result["state"], STRUCTURAL_REVERSAL)
            self.assertEqual(result["direction"], "DOWN")
            self.assertEqual(result["since_ts"], EVENT_TS)
            self.assertEqual(
                result["event_ids"],
                ["1h:CHoCH:2", "1h:SWEEP:1", "1h:SWEEP:2"],
            )

    def test_state_report_summary_contract(self):
        with self.subTest("evaluate_state summary fields and since_utc"):
            result = evaluate_state(
                _Context({TF: _ramp_frame()}), {TF: _report(UP_TREND)}, {}
            )
            summary = result.summary()
            self.assertEqual(
                list(summary.keys()),
                [
                    "timeframe",
                    "display_timeframe",
                    "state",
                    "prev_state",
                    "direction",
                    "reason",
                    "supporting_event_ids",
                    "since_ts",
                    "since_utc",
                    "cooldown_applied",
                    "transition",
                    "bias",
                ],
            )
            self.assertEqual(summary["timeframe"], "1h")
            self.assertEqual(summary["display_timeframe"], "H1")
            self.assertEqual(summary["state"], TREND_UP)
            self.assertEqual(summary["prev_state"], TREND_UP)
            self.assertEqual(summary["direction"], "UP")
            self.assertEqual(summary["reason"], ["struktur HH + HL"])
            self.assertEqual(summary["supporting_event_ids"], [])
            self.assertEqual(summary["since_ts"], LAST_TS)
            self.assertEqual(
                summary["since_utc"], "2024-01-03T02:00:00+00:00"
            )
            self.assertEqual(
                datetime.fromisoformat(summary["since_utc"]),
                datetime(2024, 1, 3, 2, 0, tzinfo=timezone.utc),
            )
            self.assertFalse(summary["cooldown_applied"])
            self.assertIsNone(summary["transition"])
            self.assertEqual(summary["bias"], {"1h": "UP"})
        with self.subTest("transition, evidence ids and deterministic JSON"):
            bos = _event("BOS", "BEARISH", EVENT_TS, event_id="1h:BOS:ev")
            result = evaluate_state(
                _Context({TF: _ramp_frame()}),
                {TF: _report(DOWN_TREND, events=[bos])},
                {},
            )
            summary = result.summary()
            self.assertEqual(summary["state"], TRANSITION)
            self.assertEqual(summary["supporting_event_ids"], ["1h:BOS:ev"])
            self.assertEqual(summary["since_ts"], EVENT_TS)
            self.assertEqual(
                summary["since_utc"], "2024-01-03T01:00:00+00:00"
            )
            self.assertEqual(
                summary["transition"],
                {
                    "detected": True,
                    "from": TREND_UP,
                    "to": TREND_DOWN,
                    "event": "direct_trend_flip_blocked",
                    "confirmation_level": None,
                    "invalidation": None,
                    "note": "flip langsung antar tren diblokir; wajib TRANSITION",
                },
            )
            self.assertEqual(summary["bias"], {"1h": "DOWN"})
            second = result.summary()
            self.assertEqual(summary, second)
            self.assertEqual(
                json.dumps(summary, sort_keys=True),
                json.dumps(second, sort_keys=True),
            )
            summary["reason"].append("mutated")
            summary["supporting_event_ids"].append("mutated")
            summary["bias"]["1h"] = "MUTATED"
            fresh = result.summary()
            self.assertEqual(fresh["reason"], result.reason)
            self.assertEqual(fresh["supporting_event_ids"], ["1h:BOS:ev"])
            self.assertEqual(fresh["bias"], {"1h": "DOWN"})
        with self.subTest("no primary data → since_utc None"):
            summary = evaluate_state(None, {}, {}).summary()
            self.assertEqual(summary["state"], UNCERTAIN)
            self.assertEqual(summary["direction"], "NEUTRAL")
            self.assertIsNone(summary["since_ts"])
            self.assertIsNone(summary["since_utc"])
            self.assertEqual(summary["bias"], {})
        with self.subTest("display fallback and defaults"):
            report = StateReport(
                timeframe="4h",
                state=UNCERTAIN,
                prev_state=UNCERTAIN,
                direction="NEUTRAL",
            )
            summary = report.summary()
            self.assertEqual(summary["display_timeframe"], "4h")
            self.assertEqual(summary["reason"], [])
            self.assertEqual(summary["supporting_event_ids"], [])
            self.assertIsNone(summary["since_ts"])
            self.assertIsNone(summary["since_utc"])
            self.assertFalse(summary["cooldown_applied"])
            self.assertIsNone(summary["transition"])
            self.assertEqual(summary["bias"], {})
            for timeframe, display in (
                ("1h", "H1"),
                ("15m", "M15"),
                ("5m", "M5"),
                ("1m", "M1"),
            ):
                with self.subTest("display mapping", timeframe=timeframe):
                    report = StateReport(
                        timeframe=timeframe,
                        state=UNCERTAIN,
                        prev_state=UNCERTAIN,
                        direction="NEUTRAL",
                    )
                    self.assertEqual(report.summary()["display_timeframe"], display)

    def test_remaining_candidate_precedence_matrix(self):
        weakening_up = {
            "trend": "MIXED",
            "weakening": True,
            "last_high": "LH",
            "last_low": "HL",
        }
        weakening_down = {
            "trend": "MIXED",
            "weakening": True,
            "last_high": "HH",
            "last_low": "LL",
        }
        weakening_neutral = {
            "trend": "MIXED",
            "weakening": True,
            "last_high": "HH",
        }
        up_weakening = {
            "trend": "UP",
            "weakening": True,
            "last_high": "HH",
            "last_low": "HL",
        }
        pb = {"retracement_pct": 50.0, "ts": LAST_TS - 1_800_000}
        sweep_bull = _event(
            "LIQUIDITY_SWEEP", "BULLISH", EVENT_TS, event_id="1h:SWEEP:bull"
        )
        sweep_bear = _event(
            "LIQUIDITY_SWEEP", "BEARISH", EVENT_TS, event_id="1h:SWEEP:bear"
        )
        breakout = _event(
            "BREAKOUT",
            "BULLISH",
            EVENT_TS,
            event_id="1h:BREAKOUT:ok",
            confirmation_state="CONFIRMED",
        )
        choch_bull = _event(
            "CHoCH", "BULLISH", EVENT_TS, event_id="1h:CHoCH:bull"
        )
        failed = _event(
            "FAILED_BREAKOUT", "BEARISH", EVENT_TS, event_id="1h:FAILED:ok"
        )
        with self.subTest("confirmed breakout alone"):
            result = candidate_state(
                _report(UP_TREND, events=[breakout]), TF
            )
            self.assertEqual(result["state"], BREAKOUT)
            self.assertEqual(result["direction"], "UP")
            self.assertEqual(
                result["reason"], ["breakout BULLISH (CONFIRMED)"]
            )
            self.assertEqual(result["event_ids"], ["1h:BREAKOUT:ok"])
            self.assertEqual(result["since_ts"], EVENT_TS)
        with self.subTest("STRUCTURAL_REVERSAL outranks BREAKOUT and failure"):
            result = candidate_state(
                _report(
                    UP_TREND, events=[choch_bull, sweep_bull, breakout, failed]
                ),
                TF,
            )
            self.assertEqual(result["state"], STRUCTURAL_REVERSAL)
            self.assertEqual(result["direction"], "UP")
            self.assertEqual(
                result["event_ids"], ["1h:CHoCH:bull", "1h:SWEEP:bull"]
            )
            self.assertEqual(result["since_ts"], EVENT_TS)
        with self.subTest("BREAKOUT outranks POTENTIAL_REVERSAL"):
            result = candidate_state(
                _report(weakening_up, events=[sweep_bear, breakout]), TF
            )
            self.assertEqual(result["state"], BREAKOUT)
            self.assertEqual(result["direction"], "UP")
            self.assertEqual(result["event_ids"], ["1h:BREAKOUT:ok"])
        with self.subTest("same-direction sweep is not a reversal"):
            result = candidate_state(
                _report(weakening_up, events=[sweep_bull]), TF
            )
            self.assertEqual(result["state"], WEAKENING)
            self.assertEqual(result["direction"], "UP")
            self.assertEqual(
                result["reason"],
                ["struktur campuran (LH/HL): tren melemah"],
            )
        with self.subTest("weakening direction HH+LL → DOWN"):
            result = candidate_state(_report(weakening_down), TF)
            self.assertEqual(result["state"], WEAKENING)
            self.assertEqual(result["direction"], "DOWN")
            self.assertEqual(
                result["reason"],
                ["struktur campuran (HH/LL): tren melemah"],
            )
            self.assertEqual(result["event_ids"], [])
            self.assertEqual(result["since_ts"], LAST_TS)
        with self.subTest("weakening direction without pair → NEUTRAL"):
            result = candidate_state(_report(weakening_neutral), TF)
            self.assertEqual(result["state"], WEAKENING)
            self.assertEqual(result["direction"], "NEUTRAL")
            self.assertEqual(
                result["reason"],
                ["struktur campuran (HH/None): tren melemah"],
            )
            result = candidate_state(
                _report(weakening_neutral, events=[sweep_bear]), TF
            )
            self.assertEqual(result["state"], WEAKENING)
            self.assertEqual(result["direction"], "NEUTRAL")
        with self.subTest("MIXED weakening outranks pullback"):
            result = candidate_state(
                _report(weakening_up, pullback=pb), TF
            )
            self.assertEqual(result["state"], WEAKENING)
            self.assertEqual(result["direction"], "UP")
            self.assertEqual(result["since_ts"], LAST_TS)
        with self.subTest("UP weakening flag: pullback then trend"):
            result = candidate_state(
                _report(up_weakening, pullback=pb), TF
            )
            self.assertEqual(result["state"], PULLBACK)
            self.assertEqual(result["direction"], "UP")
            self.assertEqual(result["since_ts"], pb["ts"])
            self.assertEqual(
                result["reason"], ["pullback 50.0% dalam tren naik"]
            )
            result = candidate_state(_report(up_weakening), TF)
            self.assertEqual(result["state"], TREND_UP)
            self.assertEqual(result["direction"], "UP")
            self.assertEqual(result["reason"], ["struktur HH + HL"])
            self.assertEqual(result["event_ids"], [])
            self.assertEqual(result["since_ts"], LAST_TS)
        with self.subTest("CHoCH direction overrides trend context"):
            result = candidate_state(
                _report(DOWN_TREND, events=[choch_bull, sweep_bull]), TF
            )
            self.assertEqual(result["state"], STRUCTURAL_REVERSAL)
            self.assertEqual(result["direction"], "UP")
            self.assertEqual(result["since_ts"], EVENT_TS)
            self.assertEqual(
                result["event_ids"], ["1h:CHoCH:bull", "1h:SWEEP:bull"]
            )
        with self.subTest("unpaired CHoCH cited under opposite trend"):
            result = candidate_state(
                _report(DOWN_TREND, events=[choch_bull]), TF
            )
            self.assertEqual(result["state"], TREND_DOWN)
            self.assertEqual(result["direction"], "DOWN")
            self.assertEqual(result["reason"], ["struktur LH + LL"])
            self.assertEqual(result["event_ids"], ["1h:CHoCH:bull"])
            self.assertEqual(result["since_ts"], EVENT_TS)


class Stage8StateConfirmationTemporalTests(unittest.TestCase):
    """R1.1 temporal defect reproduction tests (confirmation-time leakage)."""

    def test_pre_cutoff_event_confirmed_after_cutoff_not_confirmed_evidence(self):
        step = timeframe_ms(TF)
        # Production-reachable: last-bar BOS confirmation is ts + step.
        s49 = analyze_structure(_ramp(TF, 49), TF)
        future_bos = [
            e
            for e in s49.events
            if e["event"] == "BOS"
            and int(e["ts"]) == int(s49.last_ts)
            and e.get("confirmation_state") == "CONFIRMED"
            and int(e["confirmed_at_ts"]) == int(s49.last_ts) + step
        ][-1]
        with self.subTest("realized last-bar BOS confirmed after cutoff"):
            base = candidate_state(_report(UP_TREND), TF)
            result = candidate_state(
                _report(UP_TREND, events=[future_bos]), TF
            )
            self.assertEqual(result, base)
        with self.subTest("CHoCH+sweep confirmed after cutoff"):
            base = candidate_state(_report(UP_TREND), TF)
            choch = _event(
                "CHoCH",
                "BULLISH",
                EVENT_TS,
                event_id="1h:CHoCH:fc",
                confirmed_at_ts=LAST_TS + step,
            )
            sweep = _event(
                "LIQUIDITY_SWEEP",
                "BULLISH",
                EVENT_TS,
                event_id="1h:SWEEP:fc",
                confirmed_at_ts=LAST_TS + step,
            )
            result = candidate_state(
                _report(UP_TREND, events=[choch, sweep]), TF
            )
            self.assertEqual(result, base)
        with self.subTest("future-confirmed BOS not recent structural evidence"):
            bos = _event(
                "BOS",
                "BEARISH",
                LAST_TS,
                event_id="1h:BOS:fc",
                confirmed_at_ts=LAST_TS + step,
            )
            result = evaluate_state(
                _Context({TF: _ramp_frame()}),
                {TF: _report(DOWN_TREND, events=[bos])},
                {},
            )
            self.assertEqual(result.state, TRANSITION)
            self.assertEqual(
                result.transition["event"],
                "trend_flip_without_structural_event",
            )
            self.assertEqual(result.supporting_event_ids, [])
            self.assertEqual(result.since_ts, LAST_TS)

    def test_confirmation_at_effective_cutoff_is_eligible(self):
        # Production-reachable: penultimate-bar BOS confirmed exactly at cutoff.
        s50 = analyze_structure(_ramp_frame(), TF)
        exact_bos = [
            e
            for e in s50.events
            if e["event"] == "BOS"
            and e.get("confirmation_state") == "CONFIRMED"
            and int(e["confirmed_at_ts"]) == int(s50.last_ts)
        ][-1]
        with self.subTest("realized BOS confirmed at exact cutoff is cited"):
            result = candidate_state(
                _report(UP_TREND, events=[exact_bos]), TF
            )
            self.assertEqual(result["state"], TREND_UP)
            self.assertEqual(result["event_ids"], [exact_bos["event_id"]])
            self.assertEqual(result["since_ts"], int(exact_bos["ts"]))
        with self.subTest("CHoCH+sweep confirmed at exact cutoff"):
            choch = _event(
                "CHoCH",
                "BULLISH",
                EVENT_TS,
                event_id="1h:CHoCH:eq",
                confirmed_at_ts=LAST_TS,
            )
            sweep = _event(
                "LIQUIDITY_SWEEP",
                "BULLISH",
                EVENT_TS,
                event_id="1h:SWEEP:eq",
                confirmed_at_ts=LAST_TS,
            )
            result = candidate_state(
                _report(UP_TREND, events=[choch, sweep]), TF
            )
            self.assertEqual(result["state"], STRUCTURAL_REVERSAL)
            self.assertEqual(result["since_ts"], EVENT_TS)
        self.assertEqual(int(s50.last_ts), LAST_TS)

    def test_pending_breakout_is_pending_not_confirmed_evidence(self):
        structure = analyze_structure(_ramp_frame(), TF)
        pending = [
            e
            for e in structure.events
            if e["event"] == "BREAKOUT"
            and e.get("confirmation_state") == "PENDING"
            and int(e["ts"]) == int(structure.last_ts)
        ][-1]
        self.assertIsNone(pending.get("confirmed_at_ts"))
        with self.subTest("PENDING may be represented as pending"):
            result = candidate_state(
                _report(UP_TREND, events=[pending]), TF
            )
            if result["state"] == BREAKOUT:
                self.assertIn("PENDING", " ".join(result["reason"]))
        with self.subTest("realized PENDING breakout does not bypass hysteresis"):
            result = evaluate_state(
                _Context({TF: _ramp_frame()}), {TF: structure}, {}
            )
            self.assertNotEqual(
                (result.state, result.cooldown_applied),
                (BREAKOUT, False),
                "PENDING breakout treated as confirmed structural evidence",
            )
        with self.subTest("isolated PENDING breakout does not bypass hysteresis"):
            result = evaluate_state(
                _Context({TF: _ramp_frame()}),
                {TF: _report(UP_TREND, events=[pending])},
                {},
            )
            self.assertNotEqual(
                (result.state, result.cooldown_applied),
                (BREAKOUT, False),
                "PENDING breakout treated as confirmed structural evidence",
            )

    def test_historical_prefix_does_not_gain_future_confirmation(self):
        prefix_df = _ramp(TF, 50).iloc[:-6].reset_index(drop=True)
        prefix = analyze_structure(prefix_df, TF)
        base = candidate_state(prefix, TF)
        self.assertEqual(base["reason"], ["breakout BULLISH (PENDING)"])
        full = analyze_structure(_ramp_frame(), TF)
        resolved_prefix_events = [
            e for e in full.events if int(e["ts"]) <= int(prefix.last_ts)
        ]
        later_resolved = _report(
            prefix.trend,
            events=resolved_prefix_events,
            bars=prefix.bars,
            last_ts=prefix.last_ts,
        )
        result = candidate_state(later_resolved, TF)
        self.assertNotIn(
            "(CONFIRMED)",
            " ".join(result["reason"]),
            "prefix gained confirmation resolved after its cutoff",
        )

    def test_direct_upper_bound_equality_ts_last_ts(self):
        with self.subTest("CHoCH+sweep at ts == last_ts included"):
            choch = _event(
                "CHoCH",
                "BULLISH",
                LAST_TS,
                event_id="1h:CHoCH:eq",
                confirmed_at_ts=LAST_TS,
            )
            sweep = _event(
                "LIQUIDITY_SWEEP",
                "BULLISH",
                LAST_TS,
                event_id="1h:SWEEP:eq",
                confirmed_at_ts=LAST_TS,
            )
            result = candidate_state(
                _report(UP_TREND, events=[choch, sweep]), TF
            )
            self.assertEqual(result["state"], STRUCTURAL_REVERSAL)
            self.assertEqual(result["since_ts"], LAST_TS)
        with self.subTest("BOS at ts == last_ts cited"):
            bos = _event(
                "BOS",
                "BULLISH",
                LAST_TS,
                event_id="1h:BOS:eq",
                confirmed_at_ts=LAST_TS,
            )
            result = candidate_state(
                _report(UP_TREND, events=[bos]), TF
            )
            self.assertEqual(result["event_ids"], ["1h:BOS:eq"])
            self.assertEqual(result["since_ts"], LAST_TS)
        with self.subTest("ts == last_ts + 1 excluded"):
            future_ts = LAST_TS + 1
            choch = _event(
                "CHoCH",
                "BULLISH",
                future_ts,
                event_id="1h:CHoCH:gt",
                confirmed_at_ts=future_ts,
            )
            sweep = _event(
                "LIQUIDITY_SWEEP",
                "BULLISH",
                future_ts,
                event_id="1h:SWEEP:gt",
                confirmed_at_ts=future_ts,
            )
            base = candidate_state(_report(UP_TREND), TF)
            self.assertEqual(
                candidate_state(
                    _report(UP_TREND, events=[choch, sweep]), TF
                ),
                base,
            )
            bos = _event(
                "BOS",
                "BULLISH",
                future_ts,
                event_id="1h:BOS:gt",
                confirmed_at_ts=future_ts,
            )
            self.assertEqual(
                candidate_state(_report(UP_TREND, events=[bos]), TF),
                base,
            )


if __name__ == "__main__":
    unittest.main()
