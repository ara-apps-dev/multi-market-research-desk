"""Phase C.3.2 Batch 1–5 — Continuation Engine contract tests.

Isolated contracts against analysis/continuation.py (production read-only).

Batch 1 (`Stage8ContinuationContractTests`) verifies the core scoring and
plan contracts. Batch 2 (`Stage8ContinuationTemporalTests`) covers temporal
evidence eligibility (ts upper bound, confirmation-time cutoff, PENDING /
INVALIDATED / FAILED_BREAKOUT eligibility) and emitted-state alignment.
Temporal methods encode the as-of contract established for the state engine
in C.3.1-R1.2 (`confirmed_at_ts <= cutoff`, `PENDING` not confirmed).
Batch 3 (`Stage8ContinuationPullbackAOITests`) covers pullback quality
(direction match, 15m/5m contributions, absence/opposition boundaries) and
AOI proximity/eligibility (inside/near/far, directional side constraint,
timeframe priority, ATR edge behavior).
Batch 4 (`Stage8ContinuationThresholdRRTests`) covers remaining score
threshold boundaries (60/80), R:R geometry (entry zone, m15 swing fallback,
fixed 2R target fallback, zero-risk invalid), the strict `< 1.5` penalty and
its label/availability flips, weakening via matching M5 FAILED_BREAKOUT, and
reasons/output ordering consistency.
Batch 5 (`Stage8ContinuationNumericalSafetyTests`) covers numerical safety and
remaining fallback contracts: missing last_price/last_ts handling, zero-risk
plans via m15 swing fallback, zero/missing 15m structure ATR on the 5m AOI
fallback path, non-finite numeric inputs accepted by the dataclass contracts
(no explicit finiteness guard in the engine), and missing invalidation when
only wrong-kind m15 swings exist.

Implementation contracts verified here (from analysis/continuation.py):
- Inputs are the emitted ``StateReport`` (``state``/``direction``/``bias``),
  ``StructureReport`` per TF, and ``AOIReport`` per TF. No call to
  ``candidate_state`` is made inside the engine.
- Direction: emitted ``state.direction`` UP/DOWN wins; otherwise fallback to
  ``structures["1h"].bias`` BULLISH/BEARISH; otherwise NO CONTINUATION.
- Component weights sum to 100: htf_alignment 30, pullback_quality 15,
  aoi_reaction 15, momentum 15, structure_confirmation 15, breakout_retest 10.
  Score >= 80 -> POTENTIAL <bias> CONTINUATION, >= 60 -> CONTINUATION WATCH
  (available), else NO CONTINUATION.
- Batch 1 fixtures are CONFIRMED with confirmed_at_ts <= last_ts; Batch 2 and
  R1 add temporal eligibility cases (future, PENDING, unavailable confirmation).
"""

from __future__ import annotations

import math
import unittest

from analysis.aoi import AOIReport
from analysis.continuation import WEIGHTS, analyze_continuation
from analysis.state import (
    PULLBACK,
    StateReport,
    TREND_DOWN,
    TREND_UP,
    UNCERTAIN,
    WEAKENING,
)
from analysis.structure import PULLBACK_HIGH, PULLBACK_LOW, StructureReport
from analysis.swings import Swing
from tests.helpers import START_MS

H1_MS = 3_600_000
M15_MS = 900_000
M5_MS = 300_000
T0 = START_MS + 100 * H1_MS


def _structure(
    timeframe: str,
    *,
    atr: float = 10.0,
    last_price: float = 100.0,
    last_ts: int = T0,
    bias: str = "NEUTRAL",
    events: list[dict[str, object]] | None = None,
    pullback: dict[str, object] | None = None,
    bars: int = 60,
    swings: list[Swing] | None = None,
) -> StructureReport:
    return StructureReport(
        timeframe=timeframe,
        bars=bars,
        atr=atr,
        swings=list(swings or []),
        labels=[],
        events=list(events or []),
        pullback=pullback,
        bias=bias,
        last_price=last_price,
        last_ts=last_ts,
    )


def _m5_event(
    kind: str,
    direction: str,
    ts: int,
    *,
    event_id: str,
    confirmation_state: str = "CONFIRMED",
    confirmed_at_ts: int | None = None,
) -> dict[str, object]:
    confirmed = (
        int(ts) + M5_MS
        if confirmed_at_ts is None and confirmation_state != "PENDING"
        else confirmed_at_ts
    )
    return {
        "event": kind,
        "direction": direction,
        "ts": int(ts),
        "event_id": event_id,
        "confirmation_state": confirmation_state,
        "confirmed_at_ts": confirmed,
    }


def _pullback(direction: str, pct: float = 50.0, display: str = "M15") -> dict[str, object]:
    return {
        "direction": direction,
        "display_timeframe": display,
        "retracement_pct": pct,
    }


def _zone(
    zone_id: str,
    bias: str,
    lower: float,
    upper: float,
    zone_type: str,
    display: str,
    status: str = "FRESH",
) -> dict[str, object]:
    return {
        "id": zone_id,
        "bias": bias,
        "lower": float(lower),
        "upper": float(upper),
        "type": zone_type,
        "display_timeframe": display,
        "status": status,
    }


def _aoi(timeframe: str, zones: list[dict[str, object]], atr: float = 10.0) -> AOIReport:
    return AOIReport(timeframe=timeframe, atr=atr, zones=list(zones))


def _state(
    *,
    state: str = TREND_UP,
    direction: str = "UP",
    bias: dict[str, str] | None = None,
) -> StateReport:
    return StateReport(
        timeframe="1h",
        state=state,
        prev_state=state,
        direction=direction,
        bias=dict(bias or {}),
    )


class Stage8ContinuationContractTests(unittest.TestCase):
    def test_valid_bullish_continuation(self):
        m5 = _structure(
            "5m",
            bias="BULLISH",
            events=[
                _m5_event("BOS", "BULLISH", T0 - 2 * M5_MS, event_id="5m:BOS:1"),
                _m5_event("CHoCH", "BULLISH", T0 - 2 * M5_MS, event_id="5m:CHoCH:2"),
                _m5_event(
                    "BREAKOUT", "BULLISH", T0 - 3 * M5_MS, event_id="5m:BREAKOUT:3"
                ),
            ],
        )
        m15 = _structure(
            "15m", bias="BULLISH", pullback=_pullback("BULLISH", 50.0, "M15")
        )
        h1 = _structure("1h", bias="BULLISH")
        structures = {"1h": h1, "15m": m15, "5m": m5}
        aois = {
            "15m": _aoi(
                "15m",
                [
                    _zone("15m-DEMAND-1", "BULLISH", 99.0, 101.0, "DEMAND", "M15"),
                    _zone("15m-SUPPLY-2", "BEARISH", 103.0, 104.0, "SUPPLY", "M15"),
                ],
            )
        }
        state = _state(state=TREND_UP, direction="UP", bias={"15m": "UP", "5m": "UP"})

        result = analyze_continuation(structures, aois, state)

        # Independent expectation: 30 (H1 state TREND_UP aligned) + 15 (M15
        # pullback searah) + 15 (price inside 15m demand) + 15 (M5 BOS BULLISH)
        # + 15 (M5 CHoCH BULLISH) + 10 (confirmed M5 BREAKOUT BULLISH) = 100.
        self.assertEqual(set(result["components"]), set(WEIGHTS))
        self.assertEqual(
            result["components"],
            {
                "htf_alignment": 30.0,
                "pullback_quality": 15.0,
                "aoi_reaction": 15.0,
                "momentum": 15.0,
                "structure_confirmation": 15.0,
                "breakout_retest": 10.0,
            },
        )
        self.assertEqual(result["score"], 100)
        self.assertEqual(result["label"], "POTENTIAL BULLISH CONTINUATION")
        self.assertTrue(result["available"])
        self.assertEqual(result["direction"], "BULLISH")
        self.assertEqual(
            result["reasons_for"],
            [
                "H1 struktur naik selaras",
                "M15 pullback 50.0% searah",
                "harga berada di dalam AOI DEMAND (M15)",
                "M5 BOS searah (momentum bertahan)",
                "M5 CHoCH searah (konfirmasi struktur lokal)",
                "M5 breakout/retest searah",
                "R:R 3.00",
            ],
        )
        self.assertEqual(result["reasons_against"], [])
        # R:R plan: entry 100, invalidation = demand lower 99, target = supply
        # lower 103 -> risk 1, reward 3, rr 3.0 (>= 1.5, no penalty).
        self.assertEqual(result["entry_area"], 100.0)
        self.assertEqual(result["invalidation_price"], 99.0)
        self.assertEqual(result["targets"], [103.0])
        self.assertEqual(result["rr"]["risk"], 1.0)
        self.assertEqual(result["rr"]["reward"], 3.0)
        self.assertEqual(result["rr"]["rr"], 3.0)
        self.assertTrue(result["rr"]["valid"])
        # Determinism.
        self.assertEqual(result, analyze_continuation(structures, aois, state))

    def test_valid_bearish_continuation(self):
        m5 = _structure(
            "5m",
            bias="BEARISH",
            events=[
                _m5_event("BOS", "BEARISH", T0 - 2 * M5_MS, event_id="5m:BOS:1"),
                _m5_event("CHoCH", "BEARISH", T0 - 2 * M5_MS, event_id="5m:CHoCH:2"),
                _m5_event("RETEST", "BEARISH", T0 - 3 * M5_MS, event_id="5m:RETEST:3"),
            ],
        )
        m15 = _structure(
            "15m", bias="BEARISH", pullback=_pullback("BEARISH", 38.2, "M15")
        )
        h1 = _structure("1h", bias="BEARISH")
        structures = {"1h": h1, "15m": m15, "5m": m5}
        aois = {
            "15m": _aoi(
                "15m",
                [
                    _zone("15m-SUPPLY-1", "BEARISH", 99.0, 101.0, "SUPPLY", "M15"),
                    _zone("15m-DEMAND-2", "BULLISH", 96.0, 97.0, "DEMAND", "M15"),
                ],
            )
        }
        state = _state(
            state=TREND_DOWN, direction="DOWN", bias={"15m": "DOWN", "5m": "DOWN"}
        )

        result = analyze_continuation(structures, aois, state)

        # Mirror of bullish: 30 + 15 + 15 + 15 + 15 + 10 = 100.
        self.assertEqual(
            result["components"],
            {
                "htf_alignment": 30.0,
                "pullback_quality": 15.0,
                "aoi_reaction": 15.0,
                "momentum": 15.0,
                "structure_confirmation": 15.0,
                "breakout_retest": 10.0,
            },
        )
        self.assertEqual(result["score"], 100)
        self.assertEqual(result["label"], "POTENTIAL BEARISH CONTINUATION")
        self.assertTrue(result["available"])
        self.assertEqual(result["direction"], "BEARISH")
        self.assertEqual(
            result["reasons_for"],
            [
                "H1 struktur turun selaras",
                "M15 pullback 38.2% searah",
                "harga berada di dalam AOI SUPPLY (M15)",
                "M5 BOS searah (momentum bertahan)",
                "M5 CHoCH searah (konfirmasi struktur lokal)",
                "M5 breakout/retest searah",
                "R:R 3.00",
            ],
        )
        self.assertEqual(result["reasons_against"], [])
        # R:R plan: entry 100, invalidation = supply upper 101, target = demand
        # upper 97 -> risk 1, reward 3, rr 3.0 (>= 1.5, no penalty).
        self.assertEqual(result["entry_area"], 100.0)
        self.assertEqual(result["invalidation_price"], 101.0)
        self.assertEqual(result["targets"], [97.0])
        self.assertEqual(result["rr"]["risk"], 1.0)
        self.assertEqual(result["rr"]["reward"], 3.0)
        self.assertEqual(result["rr"]["rr"], 3.0)
        self.assertTrue(result["rr"]["valid"])
        self.assertEqual(result, analyze_continuation(structures, aois, state))

    def test_insufficient_continuation_evidence(self):
        with self.subTest("below threshold stays NO CONTINUATION"):
            # Emitted state is UNCERTAIN (direction UP) -> HTF alignment 18
            # ("belum tren penuh"); M5 pullback adds 10; M5 bias without BOS
            # adds 7. No AOI, no CHoCH/BOS confirmation, no breakout -> 35.
            m5 = _structure(
                "5m", bias="BULLISH", pullback=_pullback("BULLISH", 45.0, "M5")
            )
            m15 = _structure("15m", bias="NEUTRAL")
            h1 = _structure("1h", bias="NEUTRAL")
            structures = {"1h": h1, "15m": m15, "5m": m5}
            state = _state(
                state=UNCERTAIN,
                direction="UP",
                bias={"15m": "NEUTRAL", "5m": "UP"},
            )

            result = analyze_continuation(structures, {}, state)

            self.assertEqual(
                result["components"],
                {
                    "htf_alignment": 18.0,
                    "pullback_quality": 10.0,
                    "aoi_reaction": 0.0,
                    "momentum": 7.0,
                    "structure_confirmation": 0.0,
                    "breakout_retest": 0.0,
                },
            )
            self.assertEqual(result["score"], 35)
            self.assertEqual(result["label"], "NO CONTINUATION")
            self.assertFalse(result["available"])
            self.assertEqual(result["direction"], "BULLISH")
            self.assertEqual(
                result["reasons_for"],
                ["H1 bias selaras (belum tren penuh)", "M5 pullback 45.0% searah"],
            )
            self.assertEqual(result["reasons_against"], ["skor di bawah ambang kontinuasi"])
            self.assertIsNone(result["rr"]["rr"])
            self.assertFalse(result["rr"]["valid"])
            self.assertIsNone(result["invalidation_price"])
            self.assertEqual(result["targets"], [])

        with self.subTest("score 60 boundary is CONTINUATION WATCH only"):
            # 30 (H1 aligned TREND_UP) + 15 (M15 pullback) + 8 (M15 ATR=10:
            # price 100 is 7 away from zone 92..93, <= 0.75*10) + 7 (M5 bias
            # without BOS) = 60 -> WATCH, not POTENTIAL.
            m5 = _structure("5m", bias="BULLISH")
            m15 = _structure(
                "15m", bias="BULLISH", pullback=_pullback("BULLISH", 50.0, "M15")
            )
            h1 = _structure("1h", bias="BULLISH")
            structures = {"1h": h1, "15m": m15, "5m": m5}
            aois = {
                "15m": _aoi(
                    "15m",
                    [_zone("15m-DEMAND-1", "BULLISH", 92.0, 93.0, "DEMAND", "M15")],
                )
            }
            state = _state(
                state=TREND_UP, direction="UP", bias={"15m": "UP", "5m": "UP"}
            )

            result = analyze_continuation(structures, aois, state)

            self.assertEqual(
                result["components"],
                {
                    "htf_alignment": 30.0,
                    "pullback_quality": 15.0,
                    "aoi_reaction": 8.0,
                    "momentum": 7.0,
                    "structure_confirmation": 0.0,
                    "breakout_retest": 0.0,
                },
            )
            self.assertEqual(result["score"], 60)
            self.assertEqual(result["label"], "CONTINUATION WATCH")
            self.assertTrue(result["available"])
            self.assertEqual(result["direction"], "BULLISH")
            self.assertEqual(result["reasons_against"], [])
            # R:R: entry zone lower 92, target fallback 100 + 2*8 = 116 -> 2.0.
            self.assertEqual(result["invalidation_price"], 92.0)
            self.assertEqual(result["targets"], [116.0])
            self.assertEqual(result["rr"]["rr"], 2.0)
            self.assertEqual(result, analyze_continuation(structures, aois, state))

    def test_conflicting_or_absent_trend_context(self):
        with self.subTest("absent direction short-circuits without scoring"):
            structures = {"1h": _structure("1h", bias="NEUTRAL")}
            aois = {
                "15m": _aoi(
                    "15m",
                    [_zone("15m-DEMAND-1", "BULLISH", 99.0, 101.0, "DEMAND", "M15")],
                )
            }
            state = _state(state=UNCERTAIN, direction="NEUTRAL")

            result = analyze_continuation(structures, aois, state)

            self.assertEqual(
                result,
                {
                    "available": False,
                    "direction": None,
                    "label": "NO CONTINUATION",
                    "score": 0,
                    "components": {},
                    "reasons_for": [],
                    "reasons_against": ["tidak ada bias HTF yang jelas"],
                    "rr": None,
                    "entry_area": None,
                    "invalidation_price": None,
                    "targets": [],
                },
            )

        with self.subTest("opposite M15 bias and bearish evidence do not support UP"):
            # Emitted TREND_UP/UP gives 30, but emitted bias 15m=DOWN subtracts
            # 15 -> HTF 15. Opposite pullback, mismatched AOI, and bearish M5
            # events add nothing -> 15 -> NO CONTINUATION.
            m5 = _structure(
                "5m",
                bias="BEARISH",
                events=[
                    _m5_event("BOS", "BEARISH", T0 - 2 * M5_MS, event_id="5m:BOS:1"),
                    _m5_event("CHoCH", "BEARISH", T0 - 2 * M5_MS, event_id="5m:CHoCH:2"),
                    _m5_event(
                        "BREAKOUT", "BEARISH", T0 - 3 * M5_MS, event_id="5m:BREAKOUT:3"
                    ),
                ],
            )
            m15 = _structure(
                "15m", bias="BEARISH", pullback=_pullback("BEARISH", 61.8, "M15")
            )
            h1 = _structure("1h", bias="BULLISH")
            structures = {"1h": h1, "15m": m15, "5m": m5}
            aois = {
                "15m": _aoi(
                    "15m",
                    [_zone("15m-SUPPLY-1", "BEARISH", 103.0, 104.0, "SUPPLY", "M15")],
                )
            }
            state = _state(
                state=TREND_UP, direction="UP", bias={"15m": "DOWN", "5m": "DOWN"}
            )

            result = analyze_continuation(structures, aois, state)

            self.assertEqual(
                result["components"],
                {
                    "htf_alignment": 15.0,
                    "pullback_quality": 0.0,
                    "aoi_reaction": 0.0,
                    "momentum": 0.0,
                    "structure_confirmation": 0.0,
                    "breakout_retest": 0.0,
                },
            )
            self.assertEqual(result["score"], 15)
            self.assertEqual(result["label"], "NO CONTINUATION")
            self.assertFalse(result["available"])
            self.assertEqual(result["direction"], "BULLISH")
            self.assertEqual(result["reasons_for"], ["H1 struktur naik selaras"])
            self.assertEqual(
                result["reasons_against"],
                [
                    "M15 berlawanan arah dengan H1",
                    "pullback M15 berlawanan",
                    "skor di bawah ambang kontinuasi",
                ],
            )
            # Opposite-bias supply zone is a target candidate only; no matching
            # BULLISH entry zone and no M15 swings -> invalidation unavailable.
            self.assertIsNone(result["invalidation_price"])
            self.assertEqual(result["targets"], [103.0])
            self.assertIsNone(result["rr"]["rr"])
            self.assertFalse(result["rr"]["valid"])

        with self.subTest("neutral emitted state falls back to H1 structure bias"):
            structures = {"1h": _structure("1h", bias="BULLISH")}
            state = _state(state=UNCERTAIN, direction="NEUTRAL")

            result = analyze_continuation(structures, {}, state)

            self.assertEqual(result["direction"], "BULLISH")
            self.assertEqual(result["score"], 0)
            self.assertEqual(result["label"], "NO CONTINUATION")
            self.assertFalse(result["available"])
            self.assertEqual(
                result["components"],
                {
                    "htf_alignment": 0.0,
                    "pullback_quality": 0.0,
                    "aoi_reaction": 0.0,
                    "momentum": 0.0,
                    "structure_confirmation": 0.0,
                    "breakout_retest": 0.0,
                },
            )
            self.assertEqual(
                result["reasons_against"],
                [
                    "H1 tidak selaras dengan arah kontinuasi",
                    "skor di bawah ambang kontinuasi",
                ],
            )
            self.assertEqual(result["entry_area"], 100.0)
            self.assertIsNone(result["invalidation_price"])
            self.assertIsNone(result["rr"]["rr"])
            self.assertFalse(result["rr"]["valid"])

    def test_empty_or_insufficient_market_data(self):
        with self.subTest("no structure or AOI reports"):
            state = _state(state=TREND_UP, direction="UP")
            result = analyze_continuation({}, {}, state)

            self.assertEqual(result["direction"], "BULLISH")
            self.assertEqual(result["score"], 0)
            self.assertEqual(result["label"], "NO CONTINUATION")
            self.assertFalse(result["available"])
            self.assertEqual(
                result["components"],
                {
                    "htf_alignment": 0.0,
                    "pullback_quality": 0.0,
                    "aoi_reaction": 0.0,
                    "momentum": 0.0,
                    "structure_confirmation": 0.0,
                    "breakout_retest": 0.0,
                },
            )
            self.assertEqual(result["reasons_for"], [])
            self.assertEqual(result["reasons_against"], ["skor di bawah ambang kontinuasi"])
            self.assertEqual(result["entry_area"], 0.0)
            self.assertIsNone(result["invalidation_price"])
            self.assertEqual(result["targets"], [])
            self.assertIsNone(result["rr"]["rr"])
            self.assertFalse(result["rr"]["valid"])

        with self.subTest("zero-bar reports only"):
            empty_m15 = StructureReport(timeframe="15m", bars=0, atr=0.0, swings=[], labels=[])
            structures = {"15m": empty_m15}
            aois = {"15m": AOIReport(timeframe="15m", atr=0.0, zones=[])}
            state = _state(state=TREND_UP, direction="UP")

            result = analyze_continuation(structures, aois, state)

            self.assertEqual(result["direction"], "BULLISH")
            self.assertEqual(result["score"], 0)
            self.assertEqual(result["label"], "NO CONTINUATION")
            self.assertFalse(result["available"])
            self.assertEqual(
                result["components"],
                {
                    "htf_alignment": 0.0,
                    "pullback_quality": 0.0,
                    "aoi_reaction": 0.0,
                    "momentum": 0.0,
                    "structure_confirmation": 0.0,
                    "breakout_retest": 0.0,
                },
            )
            self.assertEqual(result["reasons_for"], [])
            self.assertEqual(result["reasons_against"], ["skor di bawah ambang kontinuasi"])
            self.assertEqual(result["entry_area"], 0.0)
            self.assertIsNone(result["invalidation_price"])
            self.assertEqual(result["targets"], [])
            self.assertIsNone(result["rr"]["rr"])
            self.assertFalse(result["rr"]["valid"])
            self.assertEqual(result, analyze_continuation(structures, aois, state))


class Stage8ContinuationTemporalTests(unittest.TestCase):
    """Batch 2 — temporal evidence eligibility and emitted-state alignment."""

    def test_future_dated_m5_events_do_not_score_continuation(self):
        with self.subTest("events after last_ts are not eligible evidence"):
            h1 = _structure("1h", bias="BULLISH")
            m5 = _structure(
                "5m",
                bias="BULLISH",
                last_ts=T0,
                events=[
                    _m5_event("BOS", "BULLISH", T0 + M5_MS, event_id="5m:BOS:future"),
                    _m5_event(
                        "CHoCH", "BULLISH", T0 + M5_MS, event_id="5m:CHoCH:future"
                    ),
                    _m5_event(
                        "BREAKOUT",
                        "BULLISH",
                        T0 + M5_MS,
                        event_id="5m:BREAKOUT:future",
                    ),
                ],
            )
            state = _state(
                state=TREND_UP, direction="UP", bias={"15m": "UP", "5m": "UP"}
            )

            result = analyze_continuation({"1h": h1, "5m": m5}, {}, state)

            self.assertEqual(
                result["components"],
                {
                    "htf_alignment": 30.0,
                    "pullback_quality": 0.0,
                    "aoi_reaction": 0.0,
                    "momentum": 7.0,
                    "structure_confirmation": 0.0,
                    "breakout_retest": 0.0,
                },
            )
            self.assertEqual(result["score"], 37)
            self.assertEqual(result["label"], "NO CONTINUATION")
            self.assertFalse(result["available"])
            self.assertEqual(result["reasons_for"], ["H1 struktur naik selaras"])
            self.assertEqual(
                result["reasons_against"], ["skor di bawah ambang kontinuasi"]
            )

        with self.subTest("legacy events at exact last_ts remain eligible"):
            h1 = _structure("1h", bias="BULLISH")
            m5 = _structure(
                "5m",
                bias="BULLISH",
                last_ts=T0,
                events=[
                    {
                        "event": "BOS",
                        "direction": "BULLISH",
                        "ts": T0,
                        "event_id": "5m:BOS:edge",
                    },
                    {
                        "event": "CHoCH",
                        "direction": "BULLISH",
                        "ts": T0,
                        "event_id": "5m:CHoCH:edge",
                    },
                    {
                        "event": "BREAKOUT",
                        "direction": "BULLISH",
                        "ts": T0,
                        "event_id": "5m:BREAKOUT:edge",
                    },
                ],
            )
            state = _state(
                state=TREND_UP, direction="UP", bias={"15m": "UP", "5m": "UP"}
            )

            result = analyze_continuation({"1h": h1, "5m": m5}, {}, state)

            self.assertEqual(
                result["components"],
                {
                    "htf_alignment": 30.0,
                    "pullback_quality": 0.0,
                    "aoi_reaction": 0.0,
                    "momentum": 15.0,
                    "structure_confirmation": 15.0,
                    "breakout_retest": 10.0,
                },
            )
            self.assertEqual(result["score"], 70)
            self.assertEqual(result["label"], "CONTINUATION WATCH")
            self.assertTrue(result["available"])
            self.assertEqual(
                result["reasons_for"],
                [
                    "H1 struktur naik selaras",
                    "M5 BOS searah (momentum bertahan)",
                    "M5 CHoCH searah (konfirmasi struktur lokal)",
                    "M5 breakout/retest searah",
                ],
            )
            self.assertEqual(result["reasons_against"], [])

    def test_confirmation_after_cutoff_is_not_continuation_evidence(self):
        with self.subTest("pre-cutoff ts confirmed after last_ts excluded"):
            h1 = _structure("1h", bias="BULLISH")
            m5 = _structure(
                "5m",
                bias="BULLISH",
                last_ts=T0,
                events=[
                    _m5_event(
                        "BOS",
                        "BULLISH",
                        T0 - 2 * M5_MS,
                        event_id="5m:BOS:1",
                        confirmed_at_ts=T0 + M5_MS,
                    ),
                    _m5_event(
                        "CHoCH",
                        "BULLISH",
                        T0 - 2 * M5_MS,
                        event_id="5m:CHoCH:2",
                        confirmed_at_ts=T0 + M5_MS,
                    ),
                    _m5_event(
                        "BREAKOUT",
                        "BULLISH",
                        T0 - 3 * M5_MS,
                        event_id="5m:BREAKOUT:3",
                        confirmed_at_ts=T0 + M5_MS,
                    ),
                ],
            )
            state = _state(
                state=TREND_UP, direction="UP", bias={"15m": "UP", "5m": "UP"}
            )

            result = analyze_continuation({"1h": h1, "5m": m5}, {}, state)

            self.assertEqual(
                result["components"],
                {
                    "htf_alignment": 30.0,
                    "pullback_quality": 0.0,
                    "aoi_reaction": 0.0,
                    "momentum": 7.0,
                    "structure_confirmation": 0.0,
                    "breakout_retest": 0.0,
                },
            )
            self.assertEqual(result["score"], 37)
            self.assertEqual(result["label"], "NO CONTINUATION")
            self.assertFalse(result["available"])
            self.assertEqual(result["reasons_for"], ["H1 struktur naik selaras"])
            self.assertEqual(
                result["reasons_against"], ["skor di bawah ambang kontinuasi"]
            )

        with self.subTest("confirmation at exact cutoff last_ts is eligible"):
            h1 = _structure("1h", bias="BULLISH")
            m5 = _structure(
                "5m",
                bias="BULLISH",
                last_ts=T0,
                events=[
                    _m5_event(
                        "BOS",
                        "BULLISH",
                        T0 - 2 * M5_MS,
                        event_id="5m:BOS:1",
                        confirmed_at_ts=T0,
                    ),
                    _m5_event(
                        "CHoCH",
                        "BULLISH",
                        T0 - 2 * M5_MS,
                        event_id="5m:CHoCH:2",
                        confirmed_at_ts=T0,
                    ),
                    _m5_event(
                        "BREAKOUT",
                        "BULLISH",
                        T0 - 3 * M5_MS,
                        event_id="5m:BREAKOUT:3",
                        confirmed_at_ts=T0,
                    ),
                ],
            )
            state = _state(
                state=TREND_UP, direction="UP", bias={"15m": "UP", "5m": "UP"}
            )

            result = analyze_continuation({"1h": h1, "5m": m5}, {}, state)

            self.assertEqual(
                result["components"],
                {
                    "htf_alignment": 30.0,
                    "pullback_quality": 0.0,
                    "aoi_reaction": 0.0,
                    "momentum": 15.0,
                    "structure_confirmation": 15.0,
                    "breakout_retest": 10.0,
                },
            )
            self.assertEqual(result["score"], 70)
            self.assertEqual(result["label"], "CONTINUATION WATCH")
            self.assertTrue(result["available"])
            self.assertEqual(result["reasons_against"], [])

    def test_pending_breakout_is_not_confirmed_continuation_evidence(self):
        with self.subTest("PENDING BOS/CHoCH/BREAKOUT excluded"):
            h1 = _structure("1h", bias="BULLISH")
            m5 = _structure(
                "5m",
                bias="BULLISH",
                last_ts=T0,
                events=[
                    _m5_event(
                        "BOS",
                        "BULLISH",
                        T0 - 2 * M5_MS,
                        event_id="5m:BOS:1",
                        confirmation_state="PENDING",
                        confirmed_at_ts=None,
                    ),
                    _m5_event(
                        "CHoCH",
                        "BULLISH",
                        T0 - 2 * M5_MS,
                        event_id="5m:CHoCH:2",
                        confirmation_state="PENDING",
                        confirmed_at_ts=None,
                    ),
                    _m5_event(
                        "BREAKOUT",
                        "BULLISH",
                        T0 - 3 * M5_MS,
                        event_id="5m:BREAKOUT:3",
                        confirmation_state="PENDING",
                        confirmed_at_ts=None,
                    ),
                ],
            )
            state = _state(
                state=TREND_UP, direction="UP", bias={"15m": "UP", "5m": "UP"}
            )

            result = analyze_continuation({"1h": h1, "5m": m5}, {}, state)

            self.assertEqual(
                result["components"],
                {
                    "htf_alignment": 30.0,
                    "pullback_quality": 0.0,
                    "aoi_reaction": 0.0,
                    "momentum": 7.0,
                    "structure_confirmation": 0.0,
                    "breakout_retest": 0.0,
                },
            )
            self.assertEqual(result["score"], 37)
            self.assertEqual(result["label"], "NO CONTINUATION")
            self.assertFalse(result["available"])
            self.assertEqual(result["reasons_for"], ["H1 struktur naik selaras"])
            self.assertEqual(
                result["reasons_against"], ["skor di bawah ambang kontinuasi"]
            )

        with self.subTest("INVALIDATED breakout excluded, confirmed breakout counts"):
            h1 = _structure("1h", bias="BULLISH")
            m5 = _structure(
                "5m",
                bias="BULLISH",
                last_ts=T0,
                events=[
                    _m5_event(
                        "BREAKOUT",
                        "BULLISH",
                        T0 - 3 * M5_MS,
                        event_id="5m:BREAKOUT:invalid",
                        confirmation_state="INVALIDATED",
                        confirmed_at_ts=T0 - 2 * M5_MS,
                    ),
                    _m5_event(
                        "BREAKOUT",
                        "BULLISH",
                        T0 - 2 * M5_MS,
                        event_id="5m:BREAKOUT:ok",
                        confirmed_at_ts=T0,
                    ),
                ],
            )
            state = _state(
                state=TREND_UP, direction="UP", bias={"15m": "UP", "5m": "UP"}
            )

            result = analyze_continuation({"1h": h1, "5m": m5}, {}, state)

            self.assertEqual(
                result["components"],
                {
                    "htf_alignment": 30.0,
                    "pullback_quality": 0.0,
                    "aoi_reaction": 0.0,
                    "momentum": 7.0,
                    "structure_confirmation": 0.0,
                    "breakout_retest": 10.0,
                },
            )
            self.assertEqual(result["score"], 47)
            self.assertEqual(result["label"], "NO CONTINUATION")
            self.assertFalse(result["available"])
            self.assertEqual(
                result["reasons_for"],
                ["H1 struktur naik selaras", "M5 breakout/retest searah"],
            )
            self.assertEqual(
                result["reasons_against"], ["skor di bawah ambang kontinuasi"]
            )

    def test_failed_breakout_requires_confirmation_at_cutoff(self):
        with self.subTest("future-confirmed FAILED_BREAKOUT does not cancel breakout"):
            h1 = _structure("1h", bias="BULLISH")
            m5 = _structure(
                "5m",
                bias="BULLISH",
                last_ts=T0,
                events=[
                    _m5_event(
                        "BREAKOUT",
                        "BULLISH",
                        T0 - 3 * M5_MS,
                        event_id="5m:BREAKOUT:1",
                        confirmed_at_ts=T0 - 2 * M5_MS,
                    ),
                    _m5_event(
                        "FAILED_BREAKOUT",
                        "BULLISH",
                        T0 - 2 * M5_MS,
                        event_id="5m:FAILED_BREAKOUT:2",
                        confirmation_state="INVALIDATED",
                        confirmed_at_ts=T0 + M5_MS,
                    ),
                ],
            )
            state = _state(
                state=TREND_UP, direction="UP", bias={"15m": "UP", "5m": "UP"}
            )

            result = analyze_continuation({"1h": h1, "5m": m5}, {}, state)

            self.assertEqual(
                result["components"],
                {
                    "htf_alignment": 30.0,
                    "pullback_quality": 0.0,
                    "aoi_reaction": 0.0,
                    "momentum": 7.0,
                    "structure_confirmation": 0.0,
                    "breakout_retest": 10.0,
                },
            )
            self.assertEqual(result["score"], 47)
            self.assertEqual(result["label"], "NO CONTINUATION")
            self.assertFalse(result["available"])
            self.assertEqual(
                result["reasons_for"],
                ["H1 struktur naik selaras", "M5 breakout/retest searah"],
            )
            self.assertEqual(
                result["reasons_against"], ["skor di bawah ambang kontinuasi"]
            )

        with self.subTest("confirmed FAILED_BREAKOUT at exact cutoff cancels breakout"):
            h1 = _structure("1h", bias="BULLISH")
            m5 = _structure(
                "5m",
                bias="BULLISH",
                last_ts=T0,
                events=[
                    _m5_event(
                        "BREAKOUT",
                        "BULLISH",
                        T0 - 3 * M5_MS,
                        event_id="5m:BREAKOUT:1",
                        confirmed_at_ts=T0 - 2 * M5_MS,
                    ),
                    _m5_event(
                        "FAILED_BREAKOUT",
                        "BULLISH",
                        T0 - 2 * M5_MS,
                        event_id="5m:FAILED_BREAKOUT:2",
                        confirmation_state="INVALIDATED",
                        confirmed_at_ts=T0,
                    ),
                ],
            )
            state = _state(
                state=TREND_UP, direction="UP", bias={"15m": "UP", "5m": "UP"}
            )

            result = analyze_continuation({"1h": h1, "5m": m5}, {}, state)

            self.assertEqual(
                result["components"],
                {
                    "htf_alignment": 30.0,
                    "pullback_quality": 0.0,
                    "aoi_reaction": 0.0,
                    "momentum": 7.0,
                    "structure_confirmation": 0.0,
                    "breakout_retest": 0.0,
                },
            )
            self.assertEqual(result["score"], 37)
            self.assertEqual(result["label"], "NO CONTINUATION")
            self.assertFalse(result["available"])
            self.assertEqual(
                result["reasons_for"],
                ["H1 struktur naik selaras", "M5 breakout/retest searah"],
            )
            self.assertEqual(
                result["reasons_against"],
                ["M5 failed breakout searah", "skor di bawah ambang kontinuasi"],
            )

    def test_retest_temporal_eligibility_boundaries(self):
        with self.subTest("future-confirmed RETEST excluded at cutoff"):
            h1 = _structure("1h", bias="BULLISH")
            m5 = _structure(
                "5m",
                bias="BULLISH",
                last_ts=T0,
                events=[
                    _m5_event(
                        "RETEST",
                        "BULLISH",
                        T0 - 3 * M5_MS,
                        event_id="5m:RETEST:future",
                        confirmed_at_ts=T0 + M5_MS,
                    ),
                ],
            )
            state = _state(
                state=TREND_UP, direction="UP", bias={"15m": "UP", "5m": "UP"}
            )

            result = analyze_continuation({"1h": h1, "5m": m5}, {}, state)

            self.assertEqual(
                result["components"],
                {
                    "htf_alignment": 30.0,
                    "pullback_quality": 0.0,
                    "aoi_reaction": 0.0,
                    "momentum": 7.0,
                    "structure_confirmation": 0.0,
                    "breakout_retest": 0.0,
                },
            )
            self.assertEqual(result["score"], 37)
            self.assertEqual(result["label"], "NO CONTINUATION")
            self.assertFalse(result["available"])
            self.assertEqual(result["reasons_for"], ["H1 struktur naik selaras"])
            self.assertEqual(
                result["reasons_against"], ["skor di bawah ambang kontinuasi"]
            )

        with self.subTest("legacy RETEST at exact last_ts remains eligible"):
            h1 = _structure("1h", bias="BULLISH")
            m5 = _structure(
                "5m",
                bias="BULLISH",
                last_ts=T0,
                events=[
                    {
                        "event": "RETEST",
                        "direction": "BULLISH",
                        "ts": T0,
                        "event_id": "5m:RETEST:edge",
                    },
                ],
            )
            state = _state(
                state=TREND_UP, direction="UP", bias={"15m": "UP", "5m": "UP"}
            )

            result = analyze_continuation({"1h": h1, "5m": m5}, {}, state)

            self.assertEqual(
                result["components"],
                {
                    "htf_alignment": 30.0,
                    "pullback_quality": 0.0,
                    "aoi_reaction": 0.0,
                    "momentum": 7.0,
                    "structure_confirmation": 0.0,
                    "breakout_retest": 10.0,
                },
            )
            self.assertEqual(result["score"], 47)
            self.assertEqual(result["label"], "NO CONTINUATION")
            self.assertFalse(result["available"])
            self.assertEqual(
                result["reasons_for"],
                ["H1 struktur naik selaras", "M5 breakout/retest searah"],
            )
            self.assertEqual(
                result["reasons_against"], ["skor di bawah ambang kontinuasi"]
            )

    def test_emitted_state_alignment_and_bias_scope(self):
        with self.subTest("emitted direction wins over opposite H1 structure bias"):
            h1 = _structure("1h", bias="BEARISH")
            state = _state(
                state=TREND_UP, direction="UP", bias={"15m": "DOWN"}
            )

            result = analyze_continuation({"1h": h1}, {}, state)

            self.assertEqual(result["direction"], "BULLISH")
            self.assertEqual(
                result["components"],
                {
                    "htf_alignment": 30.0,
                    "pullback_quality": 0.0,
                    "aoi_reaction": 0.0,
                    "momentum": 0.0,
                    "structure_confirmation": 0.0,
                    "breakout_retest": 0.0,
                },
            )
            self.assertEqual(result["score"], 30)
            self.assertEqual(result["label"], "NO CONTINUATION")
            self.assertEqual(result["reasons_for"], ["H1 struktur naik selaras"])
            self.assertEqual(
                result["reasons_against"], ["skor di bawah ambang kontinuasi"]
            )

        with self.subTest("PULLBACK emitted state counts as full aligned trend"):
            h1 = _structure("1h", bias="BEARISH")
            state = _state(state=PULLBACK, direction="UP", bias={})

            result = analyze_continuation({"1h": h1}, {}, state)

            self.assertEqual(result["direction"], "BULLISH")
            self.assertEqual(result["components"]["htf_alignment"], 30.0)
            self.assertEqual(result["score"], 30)
            self.assertEqual(result["reasons_for"], ["H1 struktur naik selaras"])

        with self.subTest("non-trend emitted state with matching direction gets 18"):
            h1 = _structure("1h", bias="BEARISH")
            state = _state(state=UNCERTAIN, direction="UP", bias={})

            result = analyze_continuation({"1h": h1}, {}, state)

            self.assertEqual(result["direction"], "BULLISH")
            self.assertEqual(result["components"]["htf_alignment"], 18.0)
            self.assertEqual(result["score"], 18)
            self.assertEqual(
                result["reasons_for"], ["H1 bias selaras (belum tren penuh)"]
            )

        with self.subTest("opposite M15 bias penalty scoped to M15 structure/key"):
            h1 = _structure("1h", bias="BULLISH")
            m15 = _structure("15m", bias="BULLISH")
            structures = {"1h": h1, "15m": m15}

            result = analyze_continuation(
                structures,
                {},
                _state(
                    state=TREND_UP,
                    direction="UP",
                    bias={"15m": "UP", "5m": "DOWN"},
                ),
            )
            self.assertEqual(result["components"]["htf_alignment"], 30.0)
            self.assertEqual(result["score"], 30)
            self.assertEqual(
                result["reasons_against"], ["skor di bawah ambang kontinuasi"]
            )

            result = analyze_continuation(
                structures,
                {},
                _state(state=TREND_UP, direction="UP", bias={"15m": "DOWN"}),
            )
            self.assertEqual(result["components"]["htf_alignment"], 15.0)
            self.assertEqual(result["score"], 15)
            self.assertEqual(
                result["reasons_against"],
                ["M15 berlawanan arah dengan H1", "skor di bawah ambang kontinuasi"],
            )


class Stage8ContinuationPullbackAOITests(unittest.TestCase):
    """Batch 3 — pullback quality and AOI interaction/eligibility.

    Pullback contracts (from analysis/continuation.py): direction match only.
    15m match scores 15 and stops the scan; 5m match scores 10 only when 15m
    has no pullback; opposite-direction pullback adds a reason against and
    continues. ``retracement_pct`` is rendered in the reason only — no depth,
    weak/excessive, or range classification exists in continuation (producer
    ``analysis/structure.py::_detect_pullback`` enforces the range).
    AOI contracts: proximity only via ``AOIReport.nearest`` — inside zone 15,
    within 0.75x 15m structure ATR 8, else 0; INVALIDATED/opposing/wrong-side
    zones excluded; 15m zone blocks 5m fallback; nearest eligible zone wins.
    Proximity is NOT a confirmed price reaction, entry confirmation, or
    confluence; no AOI lifecycle/reaction-bar scoring exists.
    """

    def test_bullish_pullback_quality(self):
        h1 = _structure("1h", bias="BULLISH")
        state = _state(state=TREND_UP, direction="UP")

        with self.subTest("15m bullish pullback scores full 15"):
            m15 = _structure(
                "15m", bias="BULLISH", pullback=_pullback("BULLISH", 50.0, "M15")
            )
            structures = {"1h": h1, "15m": m15}
            result = analyze_continuation(structures, {}, state)

            self.assertEqual(
                result["components"],
                {
                    "htf_alignment": 30.0,
                    "pullback_quality": 15.0,
                    "aoi_reaction": 0.0,
                    "momentum": 0.0,
                    "structure_confirmation": 0.0,
                    "breakout_retest": 0.0,
                },
            )
            self.assertEqual(result["score"], 45)
            self.assertEqual(result["label"], "NO CONTINUATION")
            self.assertFalse(result["available"])
            self.assertEqual(result["direction"], "BULLISH")
            self.assertEqual(
                result["reasons_for"],
                ["H1 struktur naik selaras", "M15 pullback 50.0% searah"],
            )
            self.assertEqual(
                result["reasons_against"], ["skor di bawah ambang kontinuasi"]
            )
            self.assertIsNone(result["rr"]["rr"])
            self.assertFalse(result["rr"]["valid"])
            self.assertEqual(result, analyze_continuation(structures, {}, state))

        with self.subTest("producer retracement boundaries score 15"):
            for pct in (
                round(PULLBACK_LOW * 100, 2),
                round(PULLBACK_HIGH * 100, 2),
            ):
                with self.subTest(pct=pct):
                    m15 = _structure(
                        "15m", bias="BULLISH", pullback=_pullback("BULLISH", pct, "M15")
                    )
                    result = analyze_continuation({"1h": h1, "15m": m15}, {}, state)
                    self.assertEqual(result["components"]["pullback_quality"], 15.0)
                    self.assertEqual(result["score"], 45)
                    self.assertEqual(
                        result["reasons_for"],
                        ["H1 struktur naik selaras", f"M15 pullback {pct}% searah"],
                    )

    def test_aoi_eligibility_and_timeframe_attribution(self):
        h1 = _structure("1h", bias="BULLISH")
        state = _state(state=TREND_UP, direction="UP")
        m15 = _structure("15m", bias="BULLISH", atr=10.0)
        structures = {"1h": h1, "15m": m15}

        with self.subTest("INVALIDATED, opposing, and wrong-side zones are excluded"):
            invalidated = {
                "15m": _aoi(
                    "15m",
                    [
                        _zone(
                            "15m-DEMAND-1",
                            "BULLISH",
                            95.0,
                            105.0,
                            "DEMAND",
                            "M15",
                            status="INVALIDATED",
                        )
                    ],
                )
            }
            result = analyze_continuation(structures, invalidated, state)
            self.assertEqual(result["components"]["aoi_reaction"], 0.0)
            self.assertEqual(result["score"], 30)
            self.assertEqual(result["reasons_for"], ["H1 struktur naik selaras"])
            self.assertIsNone(result["invalidation_price"])
            self.assertEqual(result["targets"], [])
            self.assertIsNone(result["rr"]["rr"])
            self.assertFalse(result["rr"]["valid"])

            opposing = {
                "15m": _aoi(
                    "15m",
                    [_zone("15m-SUPPLY-1", "BEARISH", 95.0, 105.0, "SUPPLY", "M15")],
                )
            }
            result = analyze_continuation(structures, opposing, state)
            self.assertEqual(result["components"]["aoi_reaction"], 0.0)
            self.assertEqual(result["score"], 30)
            self.assertEqual(result["reasons_for"], ["H1 struktur naik selaras"])
            # Opposing zone is target-only for UP; no entry zone -> no R:R plan.
            self.assertIsNone(result["invalidation_price"])
            self.assertEqual(result["targets"], [95.0])
            self.assertIsNone(result["rr"]["rr"])
            self.assertFalse(result["rr"]["valid"])

            wrong_side = {
                "15m": _aoi(
                    "15m",
                    [_zone("15m-DEMAND-1", "BULLISH", 103.0, 106.0, "DEMAND", "M15")],
                )
            }
            result = analyze_continuation(structures, wrong_side, state)
            self.assertEqual(result["components"]["aoi_reaction"], 0.0)
            self.assertEqual(result["score"], 30)
            self.assertEqual(result["reasons_for"], ["H1 struktur naik selaras"])
            self.assertIsNone(result["invalidation_price"])
            self.assertEqual(result["targets"], [])

        with self.subTest("multiple eligible zones choose nearest; ties follow list order"):
            nearest_demand = {
                "15m": _aoi(
                    "15m",
                    [
                        _zone("15m-SUPPORT-1", "BULLISH", 90.0, 92.0, "SUPPORT", "M15"),
                        _zone("15m-DEMAND-2", "BULLISH", 95.0, 97.0, "DEMAND", "M15"),
                    ],
                )
            }
            result = analyze_continuation(structures, nearest_demand, state)
            self.assertEqual(result["components"]["aoi_reaction"], 8.0)
            self.assertEqual(result["score"], 38)
            self.assertEqual(
                result["reasons_for"],
                [
                    "H1 struktur naik selaras",
                    "harga dekat AOI DEMAND (M15)",
                    "R:R 2.00",
                ],
            )
            self.assertEqual(result["invalidation_price"], 95.0)
            self.assertEqual(result["targets"], [110.0])
            self.assertEqual(result["rr"]["rr"], 2.0)

            support_first = {
                "15m": _aoi(
                    "15m",
                    [
                        _zone("15m-SUPPORT-1", "BULLISH", 99.0, 101.0, "SUPPORT", "M15"),
                        _zone("15m-DEMAND-2", "BULLISH", 95.0, 105.0, "DEMAND", "M15"),
                    ],
                )
            }
            result = analyze_continuation(structures, support_first, state)
            self.assertEqual(result["components"]["aoi_reaction"], 15.0)
            self.assertEqual(result["score"], 45)
            self.assertEqual(
                result["reasons_for"],
                [
                    "H1 struktur naik selaras",
                    "harga berada di dalam AOI SUPPORT (M15)",
                    "R:R 2.00",
                ],
            )
            self.assertEqual(result["invalidation_price"], 99.0)
            self.assertEqual(result["targets"], [102.0])
            self.assertEqual(result["rr"]["rr"], 2.0)

            demand_first = {
                "15m": _aoi(
                    "15m",
                    [
                        _zone("15m-DEMAND-2", "BULLISH", 95.0, 105.0, "DEMAND", "M15"),
                        _zone("15m-SUPPORT-1", "BULLISH", 99.0, 101.0, "SUPPORT", "M15"),
                    ],
                )
            }
            result = analyze_continuation(structures, demand_first, state)
            self.assertEqual(result["components"]["aoi_reaction"], 15.0)
            self.assertEqual(
                result["reasons_for"],
                [
                    "H1 struktur naik selaras",
                    "harga berada di dalam AOI DEMAND (M15)",
                    "R:R 2.00",
                ],
            )
            self.assertEqual(result["invalidation_price"], 95.0)
            self.assertEqual(result["targets"], [110.0])

        with self.subTest("15m zone takes priority over 5m zone"):
            aois = {
                "15m": _aoi(
                    "15m",
                    [_zone("15m-DEMAND-1", "BULLISH", 95.0, 97.0, "DEMAND", "M15")],
                ),
                "5m": _aoi(
                    "5m",
                    [_zone("5m-DEMAND-2", "BULLISH", 99.0, 101.0, "DEMAND", "M5")],
                ),
            }
            result = analyze_continuation(structures, aois, state)
            self.assertEqual(result["components"]["aoi_reaction"], 8.0)
            self.assertEqual(result["score"], 38)
            self.assertEqual(
                result["reasons_for"],
                [
                    "H1 struktur naik selaras",
                    "harga dekat AOI DEMAND (M15)",
                    "R:R 2.00",
                ],
            )

        with self.subTest("far 15m zone blocks 5m fallback"):
            aois = {
                "15m": _aoi(
                    "15m",
                    [_zone("15m-DEMAND-1", "BULLISH", 80.0, 82.0, "DEMAND", "M15")],
                ),
                "5m": _aoi(
                    "5m",
                    [_zone("5m-DEMAND-2", "BULLISH", 99.0, 101.0, "DEMAND", "M5")],
                ),
            }
            result = analyze_continuation(structures, aois, state)
            self.assertEqual(result["components"]["aoi_reaction"], 0.0)
            self.assertEqual(result["score"], 30)
            self.assertEqual(
                result["reasons_for"], ["H1 struktur naik selaras", "R:R 2.00"]
            )
            self.assertEqual(result["invalidation_price"], 80.0)
            self.assertEqual(result["targets"], [140.0])
            self.assertEqual(result["rr"]["rr"], 2.0)

        with self.subTest("5m fallback scores but never feeds R:R entry zone"):
            aois = {
                "15m": _aoi(
                    "15m",
                    [_zone("15m-SUPPLY-1", "BEARISH", 95.0, 105.0, "SUPPLY", "M15")],
                ),
                "5m": _aoi(
                    "5m",
                    [_zone("5m-DEMAND-2", "BULLISH", 99.0, 101.0, "DEMAND", "M5")],
                ),
            }
            result = analyze_continuation(structures, aois, state)
            self.assertEqual(result["components"]["aoi_reaction"], 15.0)
            self.assertEqual(result["score"], 45)
            self.assertEqual(
                result["reasons_for"],
                [
                    "H1 struktur naik selaras",
                    "harga berada di dalam AOI DEMAND (M5)",
                ],
            )
            self.assertIsNone(result["invalidation_price"])
            self.assertEqual(result["targets"], [95.0])
            self.assertIsNone(result["rr"]["rr"])
            self.assertFalse(result["rr"]["valid"])

        with self.subTest("5m fallback near threshold uses 15m structure ATR"):
            aois = {
                "15m": _aoi("15m", []),
                "5m": _aoi(
                    "5m",
                    [_zone("5m-DEMAND-2", "BULLISH", 92.5, 94.0, "DEMAND", "M5")],
                ),
            }
            result = analyze_continuation(structures, aois, state)
            self.assertEqual(result["components"]["aoi_reaction"], 8.0)
            self.assertEqual(result["score"], 38)
            self.assertEqual(
                result["reasons_for"],
                ["H1 struktur naik selaras", "harga dekat AOI DEMAND (M5)"],
            )
            self.assertIsNone(result["invalidation_price"])
            self.assertEqual(result["targets"], [])
            self.assertIsNone(result["rr"]["rr"])

        with self.subTest("inside zone still scores with missing or zero structure ATR"):
            for label, structs in (
                ("missing 15m", {"1h": h1}),
                (
                    "zero 15m ATR",
                    {"1h": h1, "15m": _structure("15m", bias="BULLISH", atr=0.0)},
                ),
            ):
                with self.subTest(tf=label):
                    aois = {
                        "15m": _aoi(
                            "15m",
                            [
                                _zone(
                                    "15m-DEMAND-1",
                                    "BULLISH",
                                    99.0,
                                    101.0,
                                    "DEMAND",
                                    "M15",
                                )
                            ],
                        )
                    }
                    result = analyze_continuation(structs, aois, state)
                    self.assertEqual(result["components"]["aoi_reaction"], 15.0)
                    self.assertEqual(result["score"], 45)
                    self.assertEqual(
                        result["reasons_for"],
                        [
                            "H1 struktur naik selaras",
                            "harga berada di dalam AOI DEMAND (M15)",
                            "R:R 2.00",
                        ],
                    )
                    self.assertEqual(result["invalidation_price"], 99.0)
                    self.assertEqual(result["targets"], [102.0])
                    self.assertEqual(result["rr"]["rr"], 2.0)

        with self.subTest("near zone requires positive structure ATR"):
            for label, structs in (
                ("missing 15m", {"1h": h1}),
                (
                    "zero 15m ATR",
                    {"1h": h1, "15m": _structure("15m", bias="BULLISH", atr=0.0)},
                ),
            ):
                with self.subTest(tf=label):
                    aois = {
                        "15m": _aoi(
                            "15m",
                            [_zone("15m-DEMAND-1", "BULLISH", 92.0, 94.0, "DEMAND", "M15")],
                        )
                    }
                    result = analyze_continuation(structs, aois, state)
                    self.assertEqual(result["components"]["aoi_reaction"], 0.0)
                    self.assertEqual(result["score"], 30)
                    self.assertEqual(
                        result["reasons_for"],
                        ["H1 struktur naik selaras", "R:R 2.00"],
                    )
                    self.assertEqual(result["invalidation_price"], 92.0)
                    self.assertEqual(result["targets"], [116.0])
                    self.assertEqual(result["rr"]["rr"], 2.0)

        with self.subTest("zero AOI report ATR skips the 2.5x distance cap"):
            aois = {
                "15m": _aoi(
                    "15m",
                    [_zone("15m-DEMAND-1", "BULLISH", 50.0, 55.0, "DEMAND", "M15")],
                    atr=0.0,
                )
            }
            result = analyze_continuation(structures, aois, state)
            self.assertEqual(result["components"]["aoi_reaction"], 0.0)
            self.assertEqual(result["score"], 30)
            self.assertEqual(
                result["reasons_for"], ["H1 struktur naik selaras", "R:R 2.00"]
            )
            self.assertEqual(result["invalidation_price"], 50.0)
            self.assertEqual(result["targets"], [200.0])
            self.assertEqual(result["rr"]["rr"], 2.0)

        with self.subTest("5m bullish pullback contributes 10 when 15m has none"):
            m15 = _structure("15m", bias="BULLISH")
            m5 = _structure(
                "5m", bias="NEUTRAL", pullback=_pullback("BULLISH", 45.0, "M5")
            )
            structures = {"1h": h1, "15m": m15, "5m": m5}
            result = analyze_continuation(structures, {}, state)

            self.assertEqual(
                result["components"],
                {
                    "htf_alignment": 30.0,
                    "pullback_quality": 10.0,
                    "aoi_reaction": 0.0,
                    "momentum": 0.0,
                    "structure_confirmation": 0.0,
                    "breakout_retest": 0.0,
                },
            )
            self.assertEqual(result["score"], 40)
            self.assertEqual(
                result["reasons_for"],
                ["H1 struktur naik selaras", "M5 pullback 45.0% searah"],
            )
            self.assertEqual(
                result["reasons_against"], ["skor di bawah ambang kontinuasi"]
            )

        with self.subTest("15m match takes precedence over 5m"):
            m15 = _structure(
                "15m", bias="BULLISH", pullback=_pullback("BULLISH", 50.0, "M15")
            )
            m5 = _structure(
                "5m", bias="NEUTRAL", pullback=_pullback("BULLISH", 70.0, "M5")
            )
            structures = {"1h": h1, "15m": m15, "5m": m5}
            result = analyze_continuation(structures, {}, state)

            self.assertEqual(result["components"]["pullback_quality"], 15.0)
            self.assertEqual(result["score"], 45)
            self.assertEqual(
                result["reasons_for"],
                ["H1 struktur naik selaras", "M15 pullback 50.0% searah"],
            )
            self.assertEqual(
                result["reasons_against"], ["skor di bawah ambang kontinuasi"]
            )

    def test_aoi_interaction_and_proximity(self):
        # Price 100.0, 15m structure ATR 10.0 -> near threshold 0.75 * 10 = 7.5.
        # AOIReport ATR 10.0 -> nearest() candidate cap 2.5 * 10 = 25.
        # No opposite-bias zone and no m15 swings, so R:R invalidation comes
        # from the selected entry zone lower/upper and target falls back to 2R.
        h1_bull = _structure("1h", bias="BULLISH")
        state_up = _state(state=TREND_UP, direction="UP")
        m15_bull = _structure("15m", bias="BULLISH", atr=10.0)
        structures_up = {"1h": h1_bull, "15m": m15_bull}

        with self.subTest("bullish price inside demand scores 15"):
            aois = {
                "15m": _aoi(
                    "15m",
                    [_zone("15m-DEMAND-1", "BULLISH", 95.0, 105.0, "DEMAND", "M15")],
                )
            }
            result = analyze_continuation(structures_up, aois, state_up)

            self.assertEqual(
                result["components"],
                {
                    "htf_alignment": 30.0,
                    "pullback_quality": 0.0,
                    "aoi_reaction": 15.0,
                    "momentum": 0.0,
                    "structure_confirmation": 0.0,
                    "breakout_retest": 0.0,
                },
            )
            self.assertEqual(result["score"], 45)
            self.assertEqual(result["label"], "NO CONTINUATION")
            # Proximity alone is not an entry confirmation / available signal.
            self.assertFalse(result["available"])
            self.assertEqual(
                result["reasons_for"],
                [
                    "H1 struktur naik selaras",
                    "harga berada di dalam AOI DEMAND (M15)",
                    "R:R 2.00",
                ],
            )
            self.assertEqual(
                result["reasons_against"], ["skor di bawah ambang kontinuasi"]
            )
            self.assertEqual(result["invalidation_price"], 95.0)
            self.assertEqual(result["targets"], [110.0])
            self.assertEqual(result["rr"]["rr"], 2.0)
            self.assertTrue(result["rr"]["valid"])
            self.assertEqual(
                result, analyze_continuation(structures_up, aois, state_up)
            )

        with self.subTest("bullish near boundary 0.75x ATR is inclusive"):
            # Zone upper 92.5 is 7.5 below price 100 = 0.75 * structure ATR.
            aois = {
                "15m": _aoi(
                    "15m",
                    [_zone("15m-DEMAND-1", "BULLISH", 89.5, 92.5, "DEMAND", "M15")],
                )
            }
            result = analyze_continuation(structures_up, aois, state_up)

            self.assertEqual(result["components"]["aoi_reaction"], 8.0)
            self.assertEqual(result["score"], 38)
            self.assertEqual(result["label"], "NO CONTINUATION")
            self.assertFalse(result["available"])
            self.assertEqual(
                result["reasons_for"],
                [
                    "H1 struktur naik selaras",
                    "harga dekat AOI DEMAND (M15)",
                    "R:R 2.00",
                ],
            )
            self.assertEqual(
                result["reasons_against"], ["skor di bawah ambang kontinuasi"]
            )
            self.assertEqual(result["invalidation_price"], 89.5)
            self.assertEqual(result["targets"], [121.0])
            self.assertEqual(result["rr"]["rr"], 2.0)

        with self.subTest("bullish just beyond 0.75x ATR scores 0"):
            # Zone upper 92.4 is 7.6 below price 100 (> 7.5, <= 25 cap).
            aois = {
                "15m": _aoi(
                    "15m",
                    [_zone("15m-DEMAND-1", "BULLISH", 89.4, 92.4, "DEMAND", "M15")],
                )
            }
            result = analyze_continuation(structures_up, aois, state_up)

            self.assertEqual(result["components"]["aoi_reaction"], 0.0)
            self.assertEqual(result["score"], 30)
            self.assertEqual(
                result["reasons_for"], ["H1 struktur naik selaras", "R:R 2.00"]
            )
            self.assertEqual(
                result["reasons_against"], ["skor di bawah ambang kontinuasi"]
            )
            self.assertEqual(result["invalidation_price"], 89.4)
            self.assertEqual(result["targets"], [121.2])
            self.assertEqual(result["rr"]["rr"], 2.0)

        with self.subTest("bullish zone beyond 2.5x AOI ATR is not eligible"):
            # Distance 45.0 > cap 25.0 -> nearest() returns None.
            aois = {
                "15m": _aoi(
                    "15m",
                    [_zone("15m-DEMAND-1", "BULLISH", 50.0, 55.0, "DEMAND", "M15")],
                )
            }
            result = analyze_continuation(structures_up, aois, state_up)

            self.assertEqual(result["components"]["aoi_reaction"], 0.0)
            self.assertEqual(result["score"], 30)
            self.assertEqual(result["reasons_for"], ["H1 struktur naik selaras"])
            self.assertEqual(
                result["reasons_against"], ["skor di bawah ambang kontinuasi"]
            )
            self.assertIsNone(result["invalidation_price"])
            self.assertEqual(result["targets"], [])
            self.assertIsNone(result["rr"]["rr"])
            self.assertFalse(result["rr"]["valid"])

        with self.subTest("no eligible AOI yields zero AOI score"):
            aois = {"15m": _aoi("15m", [])}
            result = analyze_continuation(structures_up, aois, state_up)

            self.assertEqual(result["components"]["aoi_reaction"], 0.0)
            self.assertEqual(result["score"], 30)
            self.assertEqual(result["reasons_for"], ["H1 struktur naik selaras"])
            self.assertEqual(
                result["reasons_against"], ["skor di bawah ambang kontinuasi"]
            )
            self.assertIsNone(result["rr"]["rr"])
            self.assertFalse(result["rr"]["valid"])

        with self.subTest("near threshold follows 15m structure ATR, not AOI ATR"):
            m15_low_atr = _structure("15m", bias="BULLISH", atr=5.0)
            structures_low = {"1h": h1_bull, "15m": m15_low_atr}
            # Distance from 100 to upper 96.25 is 3.75 = 0.75 * 5.0 (inclusive).
            near_aois = {
                "15m": _aoi(
                    "15m",
                    [_zone("15m-DEMAND-1", "BULLISH", 92.0, 96.25, "DEMAND", "M15")],
                    atr=10.0,
                )
            }
            near = analyze_continuation(structures_low, near_aois, state_up)
            self.assertEqual(near["components"]["aoi_reaction"], 8.0)
            self.assertEqual(near["score"], 38)
            self.assertEqual(
                near["reasons_for"],
                [
                    "H1 struktur naik selaras",
                    "harga dekat AOI DEMAND (M15)",
                    "R:R 2.00",
                ],
            )
            # Distance 3.76 > 0.75 * 5.0 even though it is < 0.75 * AOI ATR 10.
            far_aois = {
                "15m": _aoi(
                    "15m",
                    [_zone("15m-DEMAND-1", "BULLISH", 92.0, 96.24, "DEMAND", "M15")],
                    atr=10.0,
                )
            }
            far = analyze_continuation(structures_low, far_aois, state_up)
            self.assertEqual(far["components"]["aoi_reaction"], 0.0)
            self.assertEqual(far["score"], 30)
            self.assertEqual(
                far["reasons_for"], ["H1 struktur naik selaras", "R:R 2.00"]
            )

        h1_bear = _structure("1h", bias="BEARISH")
        state_down = _state(state=TREND_DOWN, direction="DOWN")
        m15_bear = _structure("15m", bias="BEARISH", atr=10.0)
        structures_down = {"1h": h1_bear, "15m": m15_bear}

        with self.subTest("bearish price inside supply scores 15"):
            aois = {
                "15m": _aoi(
                    "15m",
                    [_zone("15m-SUPPLY-1", "BEARISH", 98.0, 102.0, "SUPPLY", "M15")],
                )
            }
            result = analyze_continuation(structures_down, aois, state_down)

            self.assertEqual(
                result["components"],
                {
                    "htf_alignment": 30.0,
                    "pullback_quality": 0.0,
                    "aoi_reaction": 15.0,
                    "momentum": 0.0,
                    "structure_confirmation": 0.0,
                    "breakout_retest": 0.0,
                },
            )
            self.assertEqual(result["score"], 45)
            self.assertEqual(result["direction"], "BEARISH")
            self.assertEqual(result["label"], "NO CONTINUATION")
            self.assertFalse(result["available"])
            self.assertEqual(
                result["reasons_for"],
                [
                    "H1 struktur turun selaras",
                    "harga berada di dalam AOI SUPPLY (M15)",
                    "R:R 2.00",
                ],
            )
            self.assertEqual(
                result["reasons_against"], ["skor di bawah ambang kontinuasi"]
            )
            self.assertEqual(result["invalidation_price"], 102.0)
            self.assertEqual(result["targets"], [96.0])
            self.assertEqual(result["rr"]["rr"], 2.0)
            self.assertTrue(result["rr"]["valid"])
            self.assertEqual(
                result, analyze_continuation(structures_down, aois, state_down)
            )

        with self.subTest("bearish near boundary 0.75x ATR is inclusive"):
            # Supply lower 107.5 is 7.5 above price 100 = 0.75 * 10.
            aois = {
                "15m": _aoi(
                    "15m",
                    [_zone("15m-SUPPLY-1", "BEARISH", 107.5, 110.0, "SUPPLY", "M15")],
                )
            }
            result = analyze_continuation(structures_down, aois, state_down)

            self.assertEqual(result["components"]["aoi_reaction"], 8.0)
            self.assertEqual(result["score"], 38)
            self.assertEqual(
                result["reasons_for"],
                [
                    "H1 struktur turun selaras",
                    "harga dekat AOI SUPPLY (M15)",
                    "R:R 2.00",
                ],
            )
            self.assertEqual(
                result["reasons_against"], ["skor di bawah ambang kontinuasi"]
            )
            self.assertEqual(result["invalidation_price"], 110.0)
            self.assertEqual(result["targets"], [80.0])
            self.assertEqual(result["rr"]["rr"], 2.0)

        with self.subTest("bearish zone beyond 2.5x AOI ATR is not eligible"):
            # Distance 30.0 > cap 25.0 -> nearest() returns None.
            aois = {
                "15m": _aoi(
                    "15m",
                    [_zone("15m-SUPPLY-1", "BEARISH", 130.0, 135.0, "SUPPLY", "M15")],
                )
            }
            result = analyze_continuation(structures_down, aois, state_down)

            self.assertEqual(result["components"]["aoi_reaction"], 0.0)
            self.assertEqual(result["score"], 30)
            self.assertEqual(result["reasons_for"], ["H1 struktur turun selaras"])
            self.assertEqual(
                result["reasons_against"], ["skor di bawah ambang kontinuasi"]
            )
            self.assertIsNone(result["invalidation_price"])
            self.assertEqual(result["targets"], [])
            self.assertIsNone(result["rr"]["rr"])
            self.assertFalse(result["rr"]["valid"])

    def test_bearish_pullback_quality(self):
        h1 = _structure("1h", bias="BEARISH")
        state = _state(state=TREND_DOWN, direction="DOWN")

        with self.subTest("15m bearish pullback scores full 15"):
            m15 = _structure(
                "15m", bias="BEARISH", pullback=_pullback("BEARISH", 38.2, "M15")
            )
            structures = {"1h": h1, "15m": m15}
            result = analyze_continuation(structures, {}, state)

            self.assertEqual(
                result["components"],
                {
                    "htf_alignment": 30.0,
                    "pullback_quality": 15.0,
                    "aoi_reaction": 0.0,
                    "momentum": 0.0,
                    "structure_confirmation": 0.0,
                    "breakout_retest": 0.0,
                },
            )
            self.assertEqual(result["score"], 45)
            self.assertEqual(result["label"], "NO CONTINUATION")
            self.assertFalse(result["available"])
            self.assertEqual(result["direction"], "BEARISH")
            self.assertEqual(
                result["reasons_for"],
                ["H1 struktur turun selaras", "M15 pullback 38.2% searah"],
            )
            self.assertEqual(
                result["reasons_against"], ["skor di bawah ambang kontinuasi"]
            )
            self.assertIsNone(result["rr"]["rr"])
            self.assertFalse(result["rr"]["valid"])
            self.assertEqual(result, analyze_continuation(structures, {}, state))

        with self.subTest("producer retracement boundaries score 15 for bearish"):
            for pct in (
                round(PULLBACK_LOW * 100, 2),
                round(PULLBACK_HIGH * 100, 2),
            ):
                with self.subTest(pct=pct):
                    m15 = _structure(
                        "15m", bias="BEARISH", pullback=_pullback("BEARISH", pct, "M15")
                    )
                    result = analyze_continuation({"1h": h1, "15m": m15}, {}, state)
                    self.assertEqual(result["components"]["pullback_quality"], 15.0)
                    self.assertEqual(result["score"], 45)
                    self.assertEqual(
                        result["reasons_for"],
                        ["H1 struktur turun selaras", f"M15 pullback {pct}% searah"],
                    )

        with self.subTest("5m bearish pullback contributes 10 when 15m has none"):
            m15 = _structure("15m", bias="BEARISH")
            m5 = _structure(
                "5m", bias="NEUTRAL", pullback=_pullback("BEARISH", 61.8, "M5")
            )
            structures = {"1h": h1, "15m": m15, "5m": m5}
            result = analyze_continuation(structures, {}, state)

            self.assertEqual(
                result["components"],
                {
                    "htf_alignment": 30.0,
                    "pullback_quality": 10.0,
                    "aoi_reaction": 0.0,
                    "momentum": 0.0,
                    "structure_confirmation": 0.0,
                    "breakout_retest": 0.0,
                },
            )
            self.assertEqual(result["score"], 40)
            self.assertEqual(
                result["reasons_for"],
                ["H1 struktur turun selaras", "M5 pullback 61.8% searah"],
            )
            self.assertEqual(
                result["reasons_against"], ["skor di bawah ambang kontinuasi"]
            )

        with self.subTest("15m precedence and directional symmetry with bullish"):
            bull_m15 = _structure(
                "15m", bias="BULLISH", pullback=_pullback("BULLISH", 50.0, "M15")
            )
            bull_m5 = _structure(
                "5m", bias="NEUTRAL", pullback=_pullback("BULLISH", 70.0, "M5")
            )
            bear_m15 = _structure(
                "15m", bias="BEARISH", pullback=_pullback("BEARISH", 50.0, "M15")
            )
            bear_m5 = _structure(
                "5m", bias="NEUTRAL", pullback=_pullback("BEARISH", 70.0, "M5")
            )
            bull = analyze_continuation(
                {
                    "1h": _structure("1h", bias="BULLISH"),
                    "15m": bull_m15,
                    "5m": bull_m5,
                },
                {},
                _state(state=TREND_UP, direction="UP"),
            )
            bear = analyze_continuation(
                {"1h": h1, "15m": bear_m15, "5m": bear_m5}, {}, state
            )

            self.assertEqual(bull["components"], bear["components"])
            self.assertEqual(bull["score"], bear["score"])
            self.assertEqual(bear["components"]["pullback_quality"], 15.0)
            self.assertEqual(
                bull["reasons_for"],
                ["H1 struktur naik selaras", "M15 pullback 50.0% searah"],
            )
            self.assertEqual(
                bear["reasons_for"],
                ["H1 struktur turun selaras", "M15 pullback 50.0% searah"],
            )

    def test_weak_absent_and_conflicting_pullback(self):
        h1 = _structure("1h", bias="BULLISH")
        state = _state(state=TREND_UP, direction="UP")

        with self.subTest("absent pullback contributes 0 with no pullback reason"):
            m15 = _structure("15m", bias="BULLISH")
            result = analyze_continuation({"1h": h1, "15m": m15}, {}, state)

            self.assertEqual(result["components"]["pullback_quality"], 0.0)
            self.assertEqual(result["score"], 30)
            self.assertEqual(result["label"], "NO CONTINUATION")
            self.assertFalse(result["available"])
            self.assertEqual(result["reasons_for"], ["H1 struktur naik selaras"])
            self.assertEqual(
                result["reasons_against"], ["skor di bawah ambang kontinuasi"]
            )

        with self.subTest("opposing 15m pullback scores 0 and adds a reason against"):
            m15 = _structure(
                "15m", bias="BULLISH", pullback=_pullback("BEARISH", 50.0, "M15")
            )
            result = analyze_continuation({"1h": h1, "15m": m15}, {}, state)

            self.assertEqual(result["components"]["pullback_quality"], 0.0)
            self.assertEqual(result["score"], 30)
            self.assertEqual(result["reasons_for"], ["H1 struktur naik selaras"])
            self.assertEqual(
                result["reasons_against"],
                ["pullback M15 berlawanan", "skor di bawah ambang kontinuasi"],
            )

        with self.subTest("opposing 15m with matching 5m scores 10 and keeps both"):
            m15 = _structure(
                "15m", bias="BULLISH", pullback=_pullback("BEARISH", 50.0, "M15")
            )
            m5 = _structure(
                "5m", bias="NEUTRAL", pullback=_pullback("BULLISH", 40.0, "M5")
            )
            result = analyze_continuation({"1h": h1, "15m": m15, "5m": m5}, {}, state)

            self.assertEqual(result["components"]["pullback_quality"], 10.0)
            self.assertEqual(result["score"], 40)
            self.assertEqual(
                result["reasons_for"],
                ["H1 struktur naik selaras", "M5 pullback 40.0% searah"],
            )
            self.assertEqual(
                result["reasons_against"],
                ["pullback M15 berlawanan", "skor di bawah ambang kontinuasi"],
            )

        with self.subTest("bearish opposing pullback mirrors the reason and score"):
            h1_bear = _structure("1h", bias="BEARISH")
            state_bear = _state(state=TREND_DOWN, direction="DOWN")
            m15_bear = _structure(
                "15m", bias="BEARISH", pullback=_pullback("BULLISH", 50.0, "M15")
            )
            result = analyze_continuation(
                {"1h": h1_bear, "15m": m15_bear}, {}, state_bear
            )

            self.assertEqual(result["components"]["pullback_quality"], 0.0)
            self.assertEqual(result["score"], 30)
            self.assertEqual(result["direction"], "BEARISH")
            self.assertEqual(result["reasons_for"], ["H1 struktur turun selaras"])
            self.assertEqual(
                result["reasons_against"],
                ["pullback M15 berlawanan", "skor di bawah ambang kontinuasi"],
            )

        with self.subTest("retracement depth outside producer range is not classified"):
            # analysis/structure.py only emits retracements inside
            # [PULLBACK_LOW, PULLBACK_HIGH]; continuation.py never re-checks the
            # percentage and has no weak/excessive depth classification, so any
            # matching-direction value scores 15 and is rendered verbatim.
            for pct in (5.0, 95.0):
                with self.subTest(pct=pct):
                    m15 = _structure(
                        "15m",
                        bias="BULLISH",
                        pullback=_pullback("BULLISH", pct, "M15"),
                    )
                    result = analyze_continuation({"1h": h1, "15m": m15}, {}, state)
                    self.assertEqual(result["components"]["pullback_quality"], 15.0)
                    self.assertEqual(result["score"], 45)
                    self.assertEqual(
                        result["reasons_for"],
                        ["H1 struktur naik selaras", f"M15 pullback {pct}% searah"],
                    )


class Stage8ContinuationThresholdRRTests(unittest.TestCase):
    """Batch 4 — thresholds, R:R geometry/penalty, weakening, output shape.

    Thresholds are evaluated after the strict ``rr < 1.5`` penalty (which can
    cross 80/60 downward or clamp at zero). R:R geometry uses the 15m nearest
    directional zone (lower invalidation for UP, upper for DOWN), the
    highest-index m15 swing fallback, an opposite-zone target or fixed 2R
    target fallback, and returns an invalid plan when risk <= 0. Weakening is
    observable via ``WEAKENING`` (HTF aligns at 18, not 30) and a matching M5
    ``FAILED_BREAKOUT`` zeroing breakout_retest while any breakout reason_for
    persists. Contract tests only, no production change.
    """

    def test_score_threshold_boundaries_60_80(self):
        h1 = _structure("1h", bias="BULLISH")
        state = _state(state=TREND_UP, direction="UP")
        pb = _structure(
            "15m", bias="BULLISH", pullback=_pullback("BULLISH", 50.0, "M15")
        )
        bos = _structure(
            "5m",
            bias="NEUTRAL",
            events=[_m5_event("BOS", "BULLISH", T0 - M5_MS, event_id="bos")],
        )

        with self.subTest("raw 83 clears 80 without penalty -> POTENTIAL"):
            aoi = _aoi(
                "15m",
                [
                    _zone("d1", "BULLISH", 96, 100, "DEMAND", "15m"),
                    _zone("r1", "BEARISH", 107, 108, "RESISTANCE", "15m"),
                ],
            )
            result = analyze_continuation(
                {"1h": h1, "15m": pb, "5m": bos}, {"15m": aoi}, state
            )
            self.assertEqual(result["score"], 83)
            self.assertEqual(result["label"], "POTENTIAL BULLISH CONTINUATION")
            self.assertTrue(result["available"])
            self.assertEqual(
                result["reasons_for"],
                [
                    "H1 struktur naik selaras",
                    "M15 pullback 50.0% searah",
                    "harga berada di dalam AOI DEMAND (15m)",
                    "M5 BOS searah (momentum bertahan)",
                    "R:R 1.75",
                ],
            )
            self.assertEqual(result["reasons_against"], [])
            self.assertEqual(result["rr"]["rr"], 1.75)

        with self.subTest("raw 78 stays below 80 -> CONTINUATION WATCH"):
            m5 = _structure(
                "5m",
                bias="NEUTRAL",
                events=[
                    _m5_event("BOS", "BULLISH", T0 - M5_MS, event_id="bos"),
                    _m5_event("BREAKOUT", "BULLISH", T0 - 2 * M5_MS, event_id="bo"),
                ],
            )
            result = analyze_continuation({"1h": h1, "15m": pb, "5m": m5}, {}, state)
            self.assertEqual(result["score"], 78)
            self.assertEqual(result["label"], "CONTINUATION WATCH")
            self.assertTrue(result["available"])
            self.assertEqual(result["reasons_against"], [])

        with self.subTest("raw 60 reaches the watch threshold; 55 stays below"):
            aoi = _aoi("15m", [_zone("d1", "BULLISH", 92, 93, "DEMAND", "15m")])
            m5_watch = _structure("5m", bias="BULLISH")
            watch = analyze_continuation(
                {"1h": h1, "15m": pb, "5m": m5_watch}, {"15m": aoi}, state
            )
            self.assertEqual(watch["score"], 60)
            self.assertEqual(watch["label"], "CONTINUATION WATCH")
            self.assertTrue(watch["available"])
            self.assertEqual(
                watch["reasons_for"],
                [
                    "H1 struktur naik selaras",
                    "M15 pullback 50.0% searah",
                    "harga dekat AOI DEMAND (15m)",
                    "R:R 2.00",
                ],
            )
            self.assertEqual(watch["reasons_against"], [])

            m5_low = _structure(
                "5m", bias="BULLISH", pullback=_pullback("BULLISH", 40.0, "M5")
            )
            low = analyze_continuation(
                {"1h": h1, "15m": _structure("15m", bias="BULLISH"), "5m": m5_low},
                {"15m": aoi},
                state,
            )
            self.assertEqual(low["score"], 55)
            self.assertEqual(low["label"], "NO CONTINUATION")
            self.assertFalse(low["available"])
            self.assertEqual(
                low["reasons_for"],
                [
                    "H1 struktur naik selaras",
                    "M5 pullback 40.0% searah",
                    "harga dekat AOI DEMAND (15m)",
                    "R:R 2.00",
                ],
            )
            self.assertEqual(
                low["reasons_against"], ["skor di bawah ambang kontinuasi"]
            )

        with self.subTest("raw 83 penalized by 10 -> 73 CONTINUATION WATCH"):
            aoi = _aoi(
                "15m",
                [
                    _zone("d1", "BULLISH", 99, 101, "DEMAND", "15m"),
                    _zone("r1", "BEARISH", 101.4, 102, "RESISTANCE", "15m"),
                ],
            )
            result = analyze_continuation(
                {"1h": h1, "15m": pb, "5m": bos}, {"15m": aoi}, state
            )
            self.assertEqual(result["score"], 73)
            self.assertEqual(result["label"], "CONTINUATION WATCH")
            self.assertTrue(result["available"])
            self.assertEqual(result["reasons_against"], ["R:R 1.40 < 1.5"])

        with self.subTest("raw 90 penalized by 10 -> exactly 80 POTENTIAL"):
            m5 = _structure(
                "5m",
                bias="NEUTRAL",
                events=[
                    _m5_event("BOS", "BULLISH", T0 - 2 * M5_MS, event_id="bos"),
                    _m5_event("CHoCH", "BULLISH", T0 - M5_MS, event_id="choch"),
                ],
            )
            result = analyze_continuation(
                {"1h": h1, "15m": pb, "5m": m5}, {"15m": aoi}, state
            )
            self.assertEqual(result["components"]["structure_confirmation"], 15.0)
            self.assertEqual(result["score"], 80)
            self.assertEqual(result["label"], "POTENTIAL BULLISH CONTINUATION")
            self.assertTrue(result["available"])
            self.assertEqual(result["reasons_against"], ["R:R 1.40 < 1.5"])

        with self.subTest("raw 70 penalized by 10 -> exactly 60 CONTINUATION WATCH"):
            aoi = _aoi(
                "15m",
                [
                    _zone("d1", "BULLISH", 92, 93, "DEMAND", "15m"),
                    _zone("r1", "BEARISH", 102, 103, "RESISTANCE", "15m"),
                ],
            )
            m5 = _structure(
                "5m",
                bias="BULLISH",
                events=[
                    _m5_event("BREAKOUT", "BULLISH", T0 - M5_MS, event_id="bo")
                ],
            )
            result = analyze_continuation(
                {"1h": h1, "15m": pb, "5m": m5}, {"15m": aoi}, state
            )
            self.assertEqual(result["components"]["aoi_reaction"], 8.0)
            self.assertEqual(result["components"]["momentum"], 7.0)
            self.assertEqual(result["components"]["breakout_retest"], 10.0)
            self.assertEqual(result["score"], 60)
            self.assertEqual(result["label"], "CONTINUATION WATCH")
            self.assertTrue(result["available"])
            self.assertEqual(result["reasons_against"], ["R:R 0.25 < 1.5"])

        with self.subTest("raw 68 penalized by 10 -> 58 NO CONTINUATION"):
            aoi = _aoi(
                "15m",
                [
                    _zone("d1", "BULLISH", 80, 82, "DEMAND", "15m"),
                    _zone("r1", "BEARISH", 103, 104, "RESISTANCE", "15m"),
                ],
            )
            result = analyze_continuation(
                {"1h": h1, "15m": pb, "5m": bos}, {"15m": aoi}, state
            )
            self.assertEqual(result["score"], 58)
            self.assertEqual(result["label"], "NO CONTINUATION")
            self.assertFalse(result["available"])
            self.assertEqual(
                result["reasons_for"],
                [
                    "H1 struktur naik selaras",
                    "M15 pullback 50.0% searah",
                    "M5 BOS searah (momentum bertahan)",
                ],
            )
            self.assertEqual(
                result["reasons_against"],
                ["R:R 0.15 < 1.5", "skor di bawah ambang kontinuasi"],
            )

        with self.subTest("penalty clamps at zero for a zero-component score"):
            aoi = _aoi(
                "15m",
                [
                    _zone("d1", "BULLISH", 80, 82, "DEMAND", "15m"),
                    _zone("r1", "BEARISH", 103, 104, "RESISTANCE", "15m"),
                ],
            )
            m15 = _structure("15m", bias="NEUTRAL")
            result = analyze_continuation(
                {"1h": h1, "15m": m15},
                {"15m": aoi},
                _state(state=UNCERTAIN, direction="NEUTRAL"),
            )
            self.assertEqual(result["components"], {k: 0.0 for k in WEIGHTS})
            self.assertEqual(result["score"], 0)
            self.assertEqual(result["label"], "NO CONTINUATION")
            self.assertFalse(result["available"])
            self.assertEqual(result["reasons_for"], [])
            self.assertEqual(
                result["reasons_against"],
                [
                    "H1 tidak selaras dengan arah kontinuasi",
                    "R:R 0.15 < 1.5",
                    "skor di bawah ambang kontinuasi",
                ],
            )

    def test_rr_geometry_entry_zone_and_target_selection(self):
        h1 = _structure("1h", bias="BULLISH")
        state = _state(state=TREND_UP, direction="UP")
        h1_bear = _structure("1h", bias="BEARISH")
        state_bear = _state(state=TREND_DOWN, direction="DOWN")

        with self.subTest("bullish entry lower invalidation and target lower"):
            aoi = _aoi(
                "15m",
                [
                    _zone("d1", "BULLISH", 99, 101, "DEMAND", "15m"),
                    _zone("s1", "BEARISH", 104, 105, "SUPPLY", "15m"),
                ],
            )
            m15 = _structure(
                "15m", bias="BULLISH", pullback=_pullback("BULLISH", 50.0, "M15")
            )
            result = analyze_continuation({"1h": h1, "15m": m15}, {"15m": aoi}, state)
            expected_rr = {
                "entry_area": 100.0,
                "invalidation_price": 99.0,
                "targets": [104.0],
                "risk": 1.0,
                "reward": 4.0,
                "rr": 4.0,
                "valid": True,
            }
            self.assertEqual(result["rr"], expected_rr)
            self.assertEqual(result["entry_area"], 100.0)
            self.assertEqual(result["invalidation_price"], 99.0)
            self.assertEqual(result["targets"], [104.0])
            self.assertEqual(result["score"], 60)
            self.assertEqual(result["label"], "CONTINUATION WATCH")
            self.assertEqual(
                result["reasons_for"],
                [
                    "H1 struktur naik selaras",
                    "M15 pullback 50.0% searah",
                    "harga berada di dalam AOI DEMAND (15m)",
                    "R:R 4.00",
                ],
            )

        with self.subTest("bearish entry upper invalidation and target upper"):
            aoi = _aoi(
                "15m",
                [
                    _zone("s1", "BEARISH", 99, 101, "SUPPLY", "15m"),
                    _zone("d1", "BULLISH", 95, 96, "DEMAND", "15m"),
                ],
            )
            m15 = _structure(
                "15m", bias="BEARISH", pullback=_pullback("BEARISH", 50.0, "M15")
            )
            result = analyze_continuation(
                {"1h": h1_bear, "15m": m15}, {"15m": aoi}, state_bear
            )
            expected_rr = {
                "entry_area": 100.0,
                "invalidation_price": 101.0,
                "targets": [96.0],
                "risk": 1.0,
                "reward": 4.0,
                "rr": 4.0,
                "valid": True,
            }
            self.assertEqual(result["rr"], expected_rr)
            self.assertEqual(result["entry_area"], 100.0)
            self.assertEqual(result["invalidation_price"], 101.0)
            self.assertEqual(result["targets"], [96.0])
            self.assertEqual(result["direction"], "BEARISH")
            self.assertEqual(
                result["reasons_for"],
                [
                    "H1 struktur turun selaras",
                    "M15 pullback 50.0% searah",
                    "harga berada di dalam AOI SUPPLY (15m)",
                    "R:R 4.00",
                ],
            )

        with self.subTest("side constraint filters mismatched entry and target zones"):
            aoi = _aoi(
                "15m",
                [
                    _zone("d1", "BULLISH", 101, 102, "DEMAND", "15m"),
                    _zone("s1", "BEARISH", 90, 91, "SUPPLY", "15m"),
                ],
            )
            m15 = _structure(
                "15m", bias="BULLISH", pullback=_pullback("BULLISH", 50.0, "M15")
            )
            result = analyze_continuation({"1h": h1, "15m": m15}, {"15m": aoi}, state)
            self.assertEqual(result["components"]["aoi_reaction"], 0.0)
            self.assertEqual(result["score"], 45)
            self.assertEqual(result["label"], "NO CONTINUATION")
            self.assertFalse(result["available"])
            self.assertEqual(
                result["rr"],
                {
                    "entry_area": 100.0,
                    "invalidation_price": None,
                    "targets": [],
                    "risk": None,
                    "reward": None,
                    "rr": None,
                    "valid": False,
                },
            )
            self.assertEqual(result["entry_area"], 100.0)
            self.assertIsNone(result["invalidation_price"])
            self.assertEqual(result["targets"], [])
            self.assertEqual(
                result["reasons_for"],
                ["H1 struktur naik selaras", "M15 pullback 50.0% searah"],
            )
            self.assertEqual(
                result["reasons_against"], ["skor di bawah ambang kontinuasi"]
            )

        with self.subTest("5m AOI scores reaction but yields no R:R geometry"):
            aoi = _aoi("5m", [_zone("d5", "BULLISH", 95, 96, "DEMAND", "5m")])
            result = analyze_continuation(
                {"1h": h1, "15m": _structure("15m", bias="BULLISH")},
                {"5m": aoi},
                state,
            )
            self.assertEqual(result["components"]["aoi_reaction"], 8.0)
            self.assertEqual(result["score"], 38)
            self.assertEqual(
                result["reasons_for"],
                ["H1 struktur naik selaras", "harga dekat AOI DEMAND (5m)"],
            )
            self.assertEqual(
                result["reasons_against"], ["skor di bawah ambang kontinuasi"]
            )
            self.assertEqual(
                result["rr"],
                {
                    "entry_area": 100.0,
                    "invalidation_price": None,
                    "targets": [],
                    "risk": None,
                    "reward": None,
                    "rr": None,
                    "valid": False,
                },
            )

        with self.subTest("entry zone boundary at price yields zero-risk invalid"):
            aoi_bull = _aoi(
                "15m",
                [
                    _zone("d1", "BULLISH", 100, 101, "DEMAND", "15m"),
                    _zone("s1", "BEARISH", 103, 104, "SUPPLY", "15m"),
                ],
            )
            bull = analyze_continuation(
                {"1h": h1, "15m": _structure("15m", bias="BULLISH")},
                {"15m": aoi_bull},
                state,
            )
            self.assertEqual(bull["components"]["aoi_reaction"], 15.0)
            self.assertEqual(bull["score"], 45)
            self.assertEqual(
                bull["rr"],
                {
                    "entry_area": 100.0,
                    "invalidation_price": 100.0,
                    "targets": [103.0],
                    "risk": 0.0,
                    "reward": 3.0,
                    "rr": None,
                    "valid": False,
                },
            )
            self.assertEqual(bull["entry_area"], 100.0)
            self.assertEqual(bull["invalidation_price"], 100.0)
            self.assertEqual(bull["targets"], [103.0])

            aoi_bear = _aoi(
                "15m",
                [
                    _zone("s1", "BEARISH", 99, 100, "SUPPLY", "15m"),
                    _zone("d1", "BULLISH", 95, 96, "DEMAND", "15m"),
                ],
            )
            bear = analyze_continuation(
                {"1h": h1_bear, "15m": _structure("15m", bias="BEARISH")},
                {"15m": aoi_bear},
                state_bear,
            )
            self.assertEqual(bear["components"]["aoi_reaction"], 15.0)
            self.assertEqual(bear["score"], 45)
            self.assertEqual(
                bear["rr"],
                {
                    "entry_area": 100.0,
                    "invalidation_price": 100.0,
                    "targets": [96.0],
                    "risk": 0.0,
                    "reward": 4.0,
                    "rr": None,
                    "valid": False,
                },
            )
            self.assertEqual(bear["targets"], [96.0])

    def test_rr_geometry_swing_and_2r_target_fallbacks(self):
        h1 = _structure("1h", bias="BULLISH")
        state = _state(state=TREND_UP, direction="UP")
        h1_bear = _structure("1h", bias="BEARISH")
        state_bear = _state(state=TREND_DOWN, direction="DOWN")

        with self.subTest("bullish swing fallback uses highest-index LOW, not extremum"):
            swings = [
                Swing(
                    kind="LOW",
                    index=3,
                    ts=T0 - 100 * M5_MS,
                    price=90.0,
                    confirmed_index=4,
                    confirmed_ts=T0 - 99 * M5_MS,
                ),
                Swing(
                    kind="LOW",
                    index=12,
                    ts=T0 - 80 * M5_MS,
                    price=98.0,
                    confirmed_index=13,
                    confirmed_ts=T0 - 79 * M5_MS,
                ),
                Swing(
                    kind="HIGH",
                    index=20,
                    ts=T0 - 60 * M5_MS,
                    price=97.0,
                    confirmed_index=21,
                    confirmed_ts=T0 - 59 * M5_MS,
                ),
            ]
            m15 = _structure(
                "15m",
                bias="BULLISH",
                pullback=_pullback("BULLISH", 50.0, "M15"),
                swings=swings,
            )
            result = analyze_continuation({"1h": h1, "15m": m15}, {}, state)
            self.assertEqual(result["components"]["aoi_reaction"], 0.0)
            self.assertEqual(result["score"], 45)
            self.assertEqual(
                result["rr"],
                {
                    "entry_area": 100.0,
                    "invalidation_price": 98.0,
                    "targets": [104.0],
                    "risk": 2.0,
                    "reward": 4.0,
                    "rr": 2.0,
                    "valid": True,
                },
            )
            self.assertEqual(result["entry_area"], 100.0)
            self.assertEqual(result["invalidation_price"], 98.0)
            self.assertEqual(result["targets"], [104.0])
            self.assertEqual(
                result["reasons_for"],
                [
                    "H1 struktur naik selaras",
                    "M15 pullback 50.0% searah",
                    "R:R 2.00",
                ],
            )

        with self.subTest("bearish swing fallback uses highest-index HIGH, not extremum"):
            swings = [
                Swing(
                    kind="HIGH",
                    index=7,
                    ts=T0 - 100 * M5_MS,
                    price=104.0,
                    confirmed_index=8,
                    confirmed_ts=T0 - 99 * M5_MS,
                ),
                Swing(
                    kind="HIGH",
                    index=15,
                    ts=T0 - 80 * M5_MS,
                    price=101.5,
                    confirmed_index=16,
                    confirmed_ts=T0 - 79 * M5_MS,
                ),
                Swing(
                    kind="LOW",
                    index=20,
                    ts=T0 - 60 * M5_MS,
                    price=90.0,
                    confirmed_index=21,
                    confirmed_ts=T0 - 59 * M5_MS,
                ),
            ]
            m15 = _structure(
                "15m",
                bias="BEARISH",
                pullback=_pullback("BEARISH", 50.0, "M15"),
                swings=swings,
            )
            result = analyze_continuation(
                {"1h": h1_bear, "15m": m15}, {}, state_bear
            )
            self.assertEqual(result["score"], 45)
            self.assertEqual(
                result["rr"],
                {
                    "entry_area": 100.0,
                    "invalidation_price": 101.5,
                    "targets": [97.0],
                    "risk": 1.5,
                    "reward": 3.0,
                    "rr": 2.0,
                    "valid": True,
                },
            )
            self.assertEqual(result["invalidation_price"], 101.5)
            self.assertEqual(result["targets"], [97.0])

        with self.subTest("missing invalidation keeps target but returns invalid plan"):
            aoi = _aoi(
                "15m", [_zone("s1", "BEARISH", 103, 104, "RESISTANCE", "15m")]
            )
            result = analyze_continuation(
                {"1h": h1, "15m": _structure("15m", bias="BULLISH")},
                {"15m": aoi},
                state,
            )
            self.assertEqual(result["score"], 30)
            self.assertEqual(
                result["rr"],
                {
                    "entry_area": 100.0,
                    "invalidation_price": None,
                    "targets": [103.0],
                    "risk": None,
                    "reward": None,
                    "rr": None,
                    "valid": False,
                },
            )
            self.assertEqual(result["entry_area"], 100.0)
            self.assertIsNone(result["invalidation_price"])
            self.assertEqual(result["targets"], [103.0])
            self.assertEqual(result["reasons_for"], ["H1 struktur naik selaras"])
            self.assertEqual(
                result["reasons_against"], ["skor di bawah ambang kontinuasi"]
            )

        with self.subTest("no opposite target falls back to fixed 2R target"):
            aoi = _aoi(
                "15m",
                [
                    _zone("d1", "BULLISH", 97, 98, "DEMAND", "15m"),
                    _zone("s1", "BEARISH", 90, 91, "SUPPLY", "15m"),
                ],
            )
            result = analyze_continuation(
                {"1h": h1, "15m": _structure("15m", bias="BULLISH")},
                {"15m": aoi},
                state,
            )
            self.assertEqual(result["components"]["aoi_reaction"], 8.0)
            self.assertEqual(result["score"], 38)
            self.assertEqual(
                result["rr"],
                {
                    "entry_area": 100.0,
                    "invalidation_price": 97.0,
                    "targets": [106.0],
                    "risk": 3.0,
                    "reward": 6.0,
                    "rr": 2.0,
                    "valid": True,
                },
            )
            self.assertEqual(
                result["reasons_for"],
                [
                    "H1 struktur naik selaras",
                    "harga dekat AOI DEMAND (15m)",
                    "R:R 2.00",
                ],
            )

            aoi_bear = _aoi(
                "15m",
                [
                    _zone("s1", "BEARISH", 102, 103, "SUPPLY", "15m"),
                    _zone("d1", "BULLISH", 110, 111, "DEMAND", "15m"),
                ],
            )
            bear = analyze_continuation(
                {"1h": h1_bear, "15m": _structure("15m", bias="BEARISH")},
                {"15m": aoi_bear},
                state_bear,
            )
            self.assertEqual(bear["components"]["aoi_reaction"], 8.0)
            self.assertEqual(bear["score"], 38)
            self.assertEqual(
                bear["rr"],
                {
                    "entry_area": 100.0,
                    "invalidation_price": 103.0,
                    "targets": [94.0],
                    "risk": 3.0,
                    "reward": 6.0,
                    "rr": 2.0,
                    "valid": True,
                },
            )
            self.assertEqual(bear["invalidation_price"], 103.0)
            self.assertEqual(bear["targets"], [94.0])

    def test_rr_penalty_is_strictly_less_than_1_5(self):
        h1 = _structure("1h", bias="BULLISH")
        state = _state(state=TREND_UP, direction="UP")
        m15 = _structure("15m", bias="BULLISH")

        with self.subTest("rr exactly 1.5 receives a positive reason, no penalty"):
            aoi = _aoi(
                "15m",
                [
                    _zone("d1", "BULLISH", 98, 99, "DEMAND", "15m"),
                    _zone("r1", "BEARISH", 103, 104, "RESISTANCE", "15m"),
                ],
            )
            result = analyze_continuation({"1h": h1, "15m": m15}, {"15m": aoi}, state)
            self.assertEqual(result["rr"]["rr"], 1.5)
            self.assertEqual(result["components"]["aoi_reaction"], 8.0)
            self.assertEqual(result["score"], 38)
            self.assertEqual(
                result["reasons_for"],
                [
                    "H1 struktur naik selaras",
                    "harga dekat AOI DEMAND (15m)",
                    "R:R 1.50",
                ],
            )
            self.assertEqual(
                result["reasons_against"], ["skor di bawah ambang kontinuasi"]
            )

        with self.subTest("rr 1.49 is penalized with a reason against"):
            aoi = _aoi(
                "15m",
                [
                    _zone("d1", "BULLISH", 98, 99, "DEMAND", "15m"),
                    _zone("r1", "BEARISH", 102.98, 104, "RESISTANCE", "15m"),
                ],
            )
            result = analyze_continuation({"1h": h1, "15m": m15}, {"15m": aoi}, state)
            self.assertEqual(result["rr"]["rr"], 1.49)
            self.assertEqual(result["score"], 28)
            self.assertEqual(
                result["reasons_for"],
                ["H1 struktur naik selaras", "harga dekat AOI DEMAND (15m)"],
            )
            self.assertEqual(
                result["reasons_against"],
                ["R:R 1.49 < 1.5", "skor di bawah ambang kontinuasi"],
            )

        with self.subTest("rr None adds no R:R reason and no penalty"):
            result = analyze_continuation({"1h": h1, "15m": m15}, {}, state)
            self.assertIsNone(result["rr"]["rr"])
            self.assertEqual(result["score"], 30)
            self.assertEqual(result["reasons_for"], ["H1 struktur naik selaras"])
            self.assertEqual(
                result["reasons_against"], ["skor di bawah ambang kontinuasi"]
            )

        with self.subTest("zero-risk invalid plan adds no R:R reason and no penalty"):
            aoi = _aoi(
                "15m",
                [
                    _zone("d1", "BULLISH", 100, 101, "DEMAND", "15m"),
                    _zone("s1", "BEARISH", 103, 104, "SUPPLY", "15m"),
                ],
            )
            result = analyze_continuation({"1h": h1, "15m": m15}, {"15m": aoi}, state)
            self.assertIsNone(result["rr"]["rr"])
            self.assertFalse(result["rr"]["valid"])
            self.assertEqual(result["rr"]["risk"], 0.0)
            self.assertEqual(result["score"], 45)
            self.assertEqual(
                result["reasons_for"],
                ["H1 struktur naik selaras", "harga berada di dalam AOI DEMAND (15m)"],
            )
            self.assertEqual(
                result["reasons_against"], ["skor di bawah ambang kontinuasi"]
            )

    def test_weakening_failed_breakout_and_output_consistency(self):
        h1 = _structure("1h", bias="BULLISH")
        state = _state(state=TREND_UP, direction="UP")

        with self.subTest("TREND and PULLBACK align at 30; WEAKENING aligns at 18"):
            for st, expected, reason in (
                (TREND_UP, 30.0, "H1 struktur naik selaras"),
                (PULLBACK, 30.0, "H1 struktur naik selaras"),
                (WEAKENING, 18.0, "H1 bias selaras (belum tren penuh)"),
            ):
                with self.subTest(state=st):
                    result = analyze_continuation(
                        {"1h": h1}, {}, _state(state=st, direction="UP")
                    )
                    self.assertEqual(result["components"]["htf_alignment"], expected)
                    self.assertEqual(result["score"], int(expected))
                    self.assertEqual(result["reasons_for"], [reason])
                    self.assertEqual(
                        result["reasons_against"],
                        ["skor di bawah ambang kontinuasi"],
                    )

        with self.subTest("opposite 15m bias subtracts 15 from weakening alignment"):
            result = analyze_continuation(
                {"1h": h1, "15m": _structure("15m", bias="BULLISH")},
                {},
                _state(state=WEAKENING, direction="UP", bias={"15m": "DOWN"}),
            )
            self.assertEqual(result["components"]["htf_alignment"], 3.0)
            self.assertEqual(result["score"], 3)
            self.assertEqual(
                result["reasons_for"], ["H1 bias selaras (belum tren penuh)"]
            )
            self.assertEqual(
                result["reasons_against"],
                ["M15 berlawanan arah dengan H1", "skor di bawah ambang kontinuasi"],
            )

        with self.subTest("weakening without a directional state is not aligned"):
            result = analyze_continuation(
                {"1h": h1, "15m": _structure("15m", bias="BULLISH")},
                {},
                _state(state=WEAKENING, direction="NEUTRAL"),
            )
            self.assertEqual(result["direction"], "BULLISH")
            self.assertEqual(result["components"]["htf_alignment"], 0.0)
            self.assertEqual(result["score"], 0)
            self.assertEqual(result["reasons_for"], [])
            self.assertEqual(
                result["reasons_against"],
                [
                    "H1 tidak selaras dengan arah kontinuasi",
                    "skor di bawah ambang kontinuasi",
                ],
            )

        with self.subTest("matching FAILED_BREAKOUT zeroes breakout_retest"):
            m5 = _structure(
                "5m",
                bias="NEUTRAL",
                events=[
                    _m5_event(
                        "FAILED_BREAKOUT", "BULLISH", T0 - 2 * M5_MS, event_id="fb"
                    )
                ],
            )
            result = analyze_continuation({"1h": h1, "5m": m5}, {}, state)
            self.assertEqual(result["components"]["breakout_retest"], 0.0)
            self.assertEqual(result["score"], 30)
            self.assertEqual(result["reasons_for"], ["H1 struktur naik selaras"])
            self.assertEqual(
                result["reasons_against"],
                ["M5 failed breakout searah", "skor di bawah ambang kontinuasi"],
            )

        with self.subTest("failed breakout keeps a pre-existing breakout reason_for"):
            m5 = _structure(
                "5m",
                bias="NEUTRAL",
                events=[
                    _m5_event(
                        "BREAKOUT", "BULLISH", T0 - 3 * M5_MS, event_id="bo"
                    ),
                    _m5_event(
                        "FAILED_BREAKOUT", "BULLISH", T0 - M5_MS, event_id="fb"
                    ),
                ],
            )
            result = analyze_continuation({"1h": h1, "5m": m5}, {}, state)
            self.assertEqual(result["components"]["breakout_retest"], 0.0)
            self.assertEqual(result["score"], 30)
            self.assertEqual(
                result["reasons_for"],
                ["H1 struktur naik selaras", "M5 breakout/retest searah"],
            )
            self.assertEqual(
                result["reasons_against"],
                ["M5 failed breakout searah", "skor di bawah ambang kontinuasi"],
            )

        with self.subTest("opposite-direction or pending FAILED_BREAKOUT is ignored"):
            for failed in (
                _m5_event(
                    "FAILED_BREAKOUT", "BEARISH", T0 - M5_MS, event_id="fb"
                ),
                _m5_event(
                    "FAILED_BREAKOUT",
                    "BULLISH",
                    T0 - M5_MS,
                    event_id="fb",
                    confirmation_state="PENDING",
                ),
            ):
                with self.subTest(failed=failed):
                    m5 = _structure(
                        "5m",
                        bias="NEUTRAL",
                        events=[
                            _m5_event(
                                "BREAKOUT", "BULLISH", T0 - 2 * M5_MS, event_id="bo"
                            ),
                            failed,
                        ],
                    )
                    result = analyze_continuation({"1h": h1, "5m": m5}, {}, state)
                    self.assertEqual(result["components"]["breakout_retest"], 10.0)
                    self.assertEqual(result["score"], 40)
                    self.assertEqual(
                        result["reasons_for"],
                        ["H1 struktur naik selaras", "M5 breakout/retest searah"],
                    )
                    self.assertEqual(
                        result["reasons_against"],
                        ["skor di bawah ambang kontinuasi"],
                    )

        with self.subTest("INVALIDATED FAILED_BREAKOUT still counts as evidence"):
            m5 = _structure(
                "5m",
                bias="NEUTRAL",
                events=[
                    _m5_event(
                        "BREAKOUT", "BULLISH", T0 - 3 * M5_MS, event_id="bo"
                    ),
                    _m5_event(
                        "FAILED_BREAKOUT",
                        "BULLISH",
                        T0 - 2 * M5_MS,
                        event_id="fb",
                        confirmation_state="INVALIDATED",
                    ),
                ],
            )
            result = analyze_continuation({"1h": h1, "5m": m5}, {}, state)
            self.assertEqual(result["components"]["breakout_retest"], 0.0)
            self.assertEqual(result["score"], 30)
            self.assertEqual(
                result["reasons_for"],
                ["H1 struktur naik selaras", "M5 breakout/retest searah"],
            )
            self.assertEqual(
                result["reasons_against"],
                ["M5 failed breakout searah", "skor di bawah ambang kontinuasi"],
            )

        with self.subTest("output shape, reason order, mirroring, and determinism"):
            m15 = _structure(
                "15m", bias="BULLISH", pullback=_pullback("BEARISH", 50.0, "M15")
            )
            m5 = _structure(
                "5m",
                bias="NEUTRAL",
                events=[
                    _m5_event(
                        "BREAKOUT", "BULLISH", T0 - 3 * M5_MS, event_id="bo"
                    ),
                    _m5_event(
                        "FAILED_BREAKOUT", "BULLISH", T0 - M5_MS, event_id="fb"
                    ),
                ],
            )
            aoi = _aoi(
                "15m",
                [
                    _zone("d1", "BULLISH", 80, 82, "DEMAND", "15m"),
                    _zone("r1", "BEARISH", 103, 104, "RESISTANCE", "15m"),
                ],
            )
            combined_state = _state(
                state=TREND_UP, direction="UP", bias={"15m": "DOWN"}
            )
            structures = {"1h": h1, "15m": m15, "5m": m5}
            result = analyze_continuation(structures, {"15m": aoi}, combined_state)

            self.assertEqual(
                set(result),
                {
                    "available",
                    "direction",
                    "label",
                    "score",
                    "components",
                    "reasons_for",
                    "reasons_against",
                    "rr",
                    "entry_area",
                    "invalidation_price",
                    "targets",
                },
            )
            self.assertEqual(set(result["components"]), set(WEIGHTS))
            self.assertEqual(
                set(result["rr"]),
                {
                    "entry_area",
                    "invalidation_price",
                    "targets",
                    "risk",
                    "reward",
                    "rr",
                    "valid",
                },
            )
            self.assertEqual(result["components"]["htf_alignment"], 15.0)
            self.assertEqual(result["score"], 5)
            self.assertEqual(result["label"], "NO CONTINUATION")
            self.assertFalse(result["available"])
            self.assertEqual(result["direction"], "BULLISH")
            self.assertEqual(
                result["reasons_for"],
                ["H1 struktur naik selaras", "M5 breakout/retest searah"],
            )
            self.assertEqual(
                result["reasons_against"],
                [
                    "M15 berlawanan arah dengan H1",
                    "pullback M15 berlawanan",
                    "M5 failed breakout searah",
                    "R:R 0.15 < 1.5",
                    "skor di bawah ambang kontinuasi",
                ],
            )
            self.assertEqual(result["entry_area"], result["rr"]["entry_area"])
            self.assertEqual(
                result["invalidation_price"], result["rr"]["invalidation_price"]
            )
            self.assertEqual(result["targets"], result["rr"]["targets"])
            self.assertEqual(result["entry_area"], 100.0)
            self.assertEqual(result["invalidation_price"], 80.0)
            self.assertEqual(result["targets"], [103.0])

            again = analyze_continuation(structures, {"15m": aoi}, combined_state)
            self.assertEqual(again, result)


class Stage8ContinuationNumericalSafetyTests(unittest.TestCase):
    """Batch 5 — numerical safety and remaining fallback contracts."""

    def test_price_and_last_ts_fallback_contracts(self):
        state = _state(state=TREND_UP, direction="UP")

        with self.subTest("1m last_price has highest precedence"):
            structures = {
                "1m": _structure("1m", last_price=120.0),
                "15m": _structure("15m", bias="BULLISH", last_price=110.0),
                "1h": _structure("1h", bias="BULLISH", last_price=100.0),
            }
            aois = {
                "15m": _aoi(
                    "15m",
                    [_zone("d1", "BULLISH", 118.0, 122.0, "DEMAND", "M15")],
                )
            }
            result = analyze_continuation(structures, aois, state)
            self.assertEqual(result["components"]["aoi_reaction"], 15.0)
            self.assertEqual(result["score"], 45)
            self.assertEqual(result["entry_area"], 120.0)
            self.assertEqual(result["invalidation_price"], 118.0)
            self.assertEqual(result["targets"], [124.0])
            self.assertEqual(
                result["rr"],
                {
                    "entry_area": 120.0,
                    "invalidation_price": 118.0,
                    "targets": [124.0],
                    "risk": 2.0,
                    "reward": 4.0,
                    "rr": 2.0,
                    "valid": True,
                },
            )
            self.assertEqual(
                result["reasons_for"],
                [
                    "H1 struktur naik selaras",
                    "harga berada di dalam AOI DEMAND (M15)",
                    "R:R 2.00",
                ],
            )

        with self.subTest("None last_price is skipped to the next timeframe"):
            structures = {
                "1m": _structure("1m", last_price=None),
                "5m": _structure("5m", last_price=None),
                "15m": _structure("15m", bias="BULLISH", last_price=110.0),
                "1h": _structure("1h", bias="BULLISH", last_price=100.0),
            }
            aois = {
                "15m": _aoi(
                    "15m",
                    [_zone("d1", "BULLISH", 108.0, 112.0, "DEMAND", "M15")],
                )
            }
            result = analyze_continuation(structures, aois, state)
            self.assertEqual(result["components"]["aoi_reaction"], 15.0)
            self.assertEqual(result["score"], 45)
            self.assertEqual(result["entry_area"], 110.0)
            self.assertEqual(result["invalidation_price"], 108.0)
            self.assertEqual(result["targets"], [114.0])
            self.assertEqual(result["rr"]["rr"], 2.0)

        with self.subTest("missing last_price everywhere falls back to 0.0"):
            structures = {
                "1h": _structure("1h", bias="BULLISH", last_price=None),
                "15m": _structure("15m", bias="BULLISH", last_price=None),
            }
            result = analyze_continuation(structures, {}, state)
            self.assertEqual(result["score"], 30)
            self.assertEqual(result["entry_area"], 0.0)
            self.assertEqual(
                result["rr"],
                {
                    "entry_area": 0.0,
                    "invalidation_price": None,
                    "targets": [],
                    "risk": None,
                    "reward": None,
                    "rr": None,
                    "valid": False,
                },
            )
            self.assertEqual(result["reasons_for"], ["H1 struktur naik selaras"])
            self.assertEqual(
                result["reasons_against"], ["skor di bawah ambang kontinuasi"]
            )

        with self.subTest("missing m5 last_ts disables all M5 event evidence"):
            events = [
                _m5_event("BOS", "BULLISH", T0 - 2 * M5_MS, event_id="m5:BOS:1"),
                _m5_event("CHoCH", "BULLISH", T0 - 2 * M5_MS, event_id="m5:CHoCH:2"),
                _m5_event(
                    "BREAKOUT", "BULLISH", T0 - 3 * M5_MS, event_id="m5:BREAKOUT:3"
                ),
            ]
            h1 = _structure("1h", bias="BULLISH")
            for bias, expected_momentum in (("NEUTRAL", 0.0), ("BULLISH", 7.0)):
                with self.subTest(bias=bias):
                    m5 = _structure(
                        "5m", bias=bias, last_ts=None, events=events
                    )
                    result = analyze_continuation({"1h": h1, "5m": m5}, {}, state)
                    self.assertEqual(
                        result["components"],
                        {
                            "htf_alignment": 30.0,
                            "pullback_quality": 0.0,
                            "aoi_reaction": 0.0,
                            "momentum": expected_momentum,
                            "structure_confirmation": 0.0,
                            "breakout_retest": 0.0,
                        },
                    )
                    self.assertEqual(result["score"], int(30 + expected_momentum))
                    self.assertEqual(
                        result["reasons_for"], ["H1 struktur naik selaras"]
                    )
                    self.assertEqual(
                        result["reasons_against"],
                        ["skor di bawah ambang kontinuasi"],
                    )

    def test_zero_risk_distance_via_swing_fallback(self):
        state = _state(state=TREND_UP, direction="UP")

        with self.subTest("bullish swing LOW at price gives zero-risk invalid plan"):
            m15 = _structure(
                "15m",
                bias="BULLISH",
                swings=[
                    Swing(
                        kind="LOW",
                        index=5,
                        ts=T0 - 50 * M5_MS,
                        price=100.0,
                        confirmed_index=6,
                        confirmed_ts=T0 - 49 * M5_MS,
                    )
                ],
            )
            aois = {
                "15m": _aoi(
                    "15m",
                    [_zone("s1", "BEARISH", 103.0, 104.0, "SUPPLY", "M15")],
                )
            }
            result = analyze_continuation(
                {"1h": _structure("1h", bias="BULLISH"), "15m": m15},
                aois,
                state,
            )
            self.assertEqual(result["components"]["aoi_reaction"], 0.0)
            self.assertEqual(result["score"], 30)
            self.assertEqual(
                result["rr"],
                {
                    "entry_area": 100.0,
                    "invalidation_price": 100.0,
                    "targets": [103.0],
                    "risk": 0.0,
                    "reward": 3.0,
                    "rr": None,
                    "valid": False,
                },
            )
            self.assertEqual(result["entry_area"], 100.0)
            self.assertEqual(result["invalidation_price"], 100.0)
            self.assertEqual(result["targets"], [103.0])
            self.assertEqual(result["reasons_for"], ["H1 struktur naik selaras"])
            self.assertEqual(
                result["reasons_against"], ["skor di bawah ambang kontinuasi"]
            )

        with self.subTest("bearish swing HIGH at price yields price-equal 2R target"):
            m15 = _structure(
                "15m",
                bias="BEARISH",
                swings=[
                    Swing(
                        kind="HIGH",
                        index=5,
                        ts=T0 - 50 * M5_MS,
                        price=100.0,
                        confirmed_index=6,
                        confirmed_ts=T0 - 49 * M5_MS,
                    )
                ],
            )
            result = analyze_continuation(
                {
                    "1h": _structure("1h", bias="BEARISH"),
                    "15m": m15,
                },
                {},
                _state(state=TREND_DOWN, direction="DOWN"),
            )
            self.assertEqual(result["score"], 30)
            self.assertEqual(
                result["rr"],
                {
                    "entry_area": 100.0,
                    "invalidation_price": 100.0,
                    "targets": [100.0],
                    "risk": 0.0,
                    "reward": 0.0,
                    "rr": None,
                    "valid": False,
                },
            )
            self.assertEqual(result["entry_area"], 100.0)
            self.assertEqual(result["invalidation_price"], 100.0)
            self.assertEqual(result["targets"], [100.0])
            self.assertEqual(result["reasons_for"], ["H1 struktur turun selaras"])
            self.assertEqual(
                result["reasons_against"], ["skor di bawah ambang kontinuasi"]
            )

    def test_zero_structure_atr_with_5m_aoi_fallback(self):
        h1 = _structure("1h", bias="BULLISH")
        state = _state(state=TREND_UP, direction="UP")
        invalid_plan = {
            "entry_area": 100.0,
            "invalidation_price": None,
            "targets": [],
            "risk": None,
            "reward": None,
            "rr": None,
            "valid": False,
        }
        structure_variants = (
            ("missing 15m", {"1h": h1}),
            (
                "zero 15m ATR",
                {"1h": h1, "15m": _structure("15m", bias="BULLISH", atr=0.0)},
            ),
        )

        for label, structures in structure_variants:
            with self.subTest(tf=label, zone="inside"):
                aois = {
                    "15m": _aoi("15m", []),
                    "5m": _aoi(
                        "5m",
                        [_zone("5d1", "BULLISH", 99.0, 101.0, "DEMAND", "M5")],
                    ),
                }
                result = analyze_continuation(structures, aois, state)
                self.assertEqual(result["components"]["aoi_reaction"], 15.0)
                self.assertEqual(result["score"], 45)
                self.assertEqual(
                    result["reasons_for"],
                    [
                        "H1 struktur naik selaras",
                        "harga berada di dalam AOI DEMAND (M5)",
                    ],
                )
                self.assertEqual(result["rr"], invalid_plan)

            with self.subTest(tf=label, zone="near"):
                aois = {
                    "15m": _aoi("15m", []),
                    "5m": _aoi(
                        "5m",
                        [_zone("5d1", "BULLISH", 92.0, 94.0, "DEMAND", "M5")],
                    ),
                }
                result = analyze_continuation(structures, aois, state)
                self.assertEqual(result["components"]["aoi_reaction"], 0.0)
                self.assertEqual(result["score"], 30)
                self.assertEqual(
                    result["reasons_for"], ["H1 struktur naik selaras"]
                )
                self.assertEqual(
                    result["reasons_against"], ["skor di bawah ambang kontinuasi"]
                )
                self.assertEqual(result["rr"], invalid_plan)

    def test_non_finite_numeric_inputs_follow_ieee_comparisons(self):
        # Dataclass inputs accept arbitrary floats (no validation); the engine
        # has no explicit finiteness guard, so NaN/Inf propagate through plain
        # IEEE comparisons. Pinned, not endorsement of non-finite market data.
        h1 = _structure("1h", bias="BULLISH")
        state = _state(state=TREND_UP, direction="UP")

        with self.subTest("NaN 15m ATR disables proximity but not inside scoring"):
            m15 = _structure("15m", bias="BULLISH", atr=float("nan"))
            near_aoi = {
                "15m": _aoi(
                    "15m",
                    [_zone("d1", "BULLISH", 92.0, 94.0, "DEMAND", "M15")],
                )
            }
            result = analyze_continuation({"1h": h1, "15m": m15}, near_aoi, state)
            self.assertEqual(result["components"]["aoi_reaction"], 0.0)
            self.assertEqual(result["score"], 30)
            self.assertEqual(
                result["reasons_for"], ["H1 struktur naik selaras", "R:R 2.00"]
            )
            self.assertEqual(result["invalidation_price"], 92.0)
            self.assertEqual(result["targets"], [116.0])

            inside_aoi = {
                "15m": _aoi(
                    "15m",
                    [_zone("d1", "BULLISH", 99.0, 101.0, "DEMAND", "M15")],
                )
            }
            result = analyze_continuation({"1h": h1, "15m": m15}, inside_aoi, state)
            self.assertEqual(result["components"]["aoi_reaction"], 15.0)
            self.assertEqual(result["score"], 45)
            self.assertEqual(
                result["reasons_for"],
                [
                    "H1 struktur naik selaras",
                    "harga berada di dalam AOI DEMAND (M15)",
                    "R:R 2.00",
                ],
            )
            self.assertEqual(result["invalidation_price"], 99.0)
            self.assertEqual(result["targets"], [102.0])

        with self.subTest("Inf 15m ATR treats any finite distance as near"):
            m15 = _structure("15m", bias="BULLISH", atr=float("inf"))
            aoi = {
                "15m": _aoi(
                    "15m",
                    [_zone("d1", "BULLISH", 92.0, 94.0, "DEMAND", "M15")],
                )
            }
            result = analyze_continuation({"1h": h1, "15m": m15}, aoi, state)
            self.assertEqual(result["components"]["aoi_reaction"], 8.0)
            self.assertEqual(result["score"], 38)
            self.assertEqual(
                result["reasons_for"],
                [
                    "H1 struktur naik selaras",
                    "harga dekat AOI DEMAND (M15)",
                    "R:R 2.00",
                ],
            )
            self.assertEqual(result["invalidation_price"], 92.0)
            self.assertEqual(result["targets"], [116.0])

        with self.subTest("NaN AOI ATR skips the 2.5x distance cap"):
            aoi = {
                "15m": _aoi(
                    "15m",
                    [_zone("d1", "BULLISH", 50.0, 55.0, "DEMAND", "M15")],
                    atr=float("nan"),
                )
            }
            result = analyze_continuation(
                {"1h": h1, "15m": _structure("15m", bias="BULLISH")},
                aoi,
                state,
            )
            self.assertEqual(result["components"]["aoi_reaction"], 0.0)
            self.assertEqual(result["score"], 30)
            self.assertEqual(
                result["reasons_for"], ["H1 struktur naik selaras", "R:R 2.00"]
            )
            self.assertEqual(result["invalidation_price"], 50.0)
            self.assertEqual(result["targets"], [200.0])
            self.assertEqual(result["rr"]["rr"], 2.0)

        with self.subTest("NaN last_price selects no zone and yields invalid plan"):
            structures = {
                "1h": h1,
                "15m": _structure(
                    "15m", bias="BULLISH", last_price=float("nan")
                ),
            }
            aoi = {
                "15m": _aoi(
                    "15m",
                    [_zone("d1", "BULLISH", 99.0, 101.0, "DEMAND", "M15")],
                )
            }
            result = analyze_continuation(structures, aoi, state)
            self.assertEqual(result["direction"], "BULLISH")
            self.assertEqual(result["score"], 30)
            self.assertEqual(result["label"], "NO CONTINUATION")
            self.assertFalse(result["available"])
            self.assertEqual(result["components"]["aoi_reaction"], 0.0)
            self.assertTrue(math.isnan(result["entry_area"]))
            self.assertTrue(math.isnan(result["rr"]["entry_area"]))
            self.assertIsNone(result["invalidation_price"])
            self.assertEqual(result["targets"], [])
            self.assertIsNone(result["rr"]["risk"])
            self.assertIsNone(result["rr"]["reward"])
            self.assertIsNone(result["rr"]["rr"])
            self.assertFalse(result["rr"]["valid"])
            self.assertEqual(result["reasons_for"], ["H1 struktur naik selaras"])
            self.assertEqual(
                result["reasons_against"], ["skor di bawah ambang kontinuasi"]
            )
            again = analyze_continuation(structures, aoi, state)
            self.assertEqual(again["score"], result["score"])
            self.assertEqual(again["components"], result["components"])
            self.assertTrue(math.isnan(again["entry_area"]))
            self.assertFalse(again["rr"]["valid"])

    def test_missing_invalidation_when_only_wrong_kind_swings_exist(self):
        with self.subTest("bullish ignores HIGH-only swings"):
            m15 = _structure(
                "15m",
                bias="BULLISH",
                swings=[
                    Swing(
                        kind="HIGH",
                        index=10,
                        ts=T0 - 50 * M5_MS,
                        price=105.0,
                        confirmed_index=11,
                        confirmed_ts=T0 - 49 * M5_MS,
                    )
                ],
            )
            aois = {
                "15m": _aoi(
                    "15m",
                    [_zone("s1", "BEARISH", 103.0, 104.0, "SUPPLY", "M15")],
                )
            }
            result = analyze_continuation(
                {"1h": _structure("1h", bias="BULLISH"), "15m": m15},
                aois,
                _state(state=TREND_UP, direction="UP"),
            )
            self.assertEqual(result["score"], 30)
            self.assertEqual(
                result["rr"],
                {
                    "entry_area": 100.0,
                    "invalidation_price": None,
                    "targets": [103.0],
                    "risk": None,
                    "reward": None,
                    "rr": None,
                    "valid": False,
                },
            )
            self.assertEqual(result["entry_area"], 100.0)
            self.assertIsNone(result["invalidation_price"])
            self.assertEqual(result["targets"], [103.0])
            self.assertEqual(result["reasons_for"], ["H1 struktur naik selaras"])
            self.assertEqual(
                result["reasons_against"], ["skor di bawah ambang kontinuasi"]
            )

        with self.subTest("bearish ignores LOW-only swings"):
            m15 = _structure(
                "15m",
                bias="BEARISH",
                swings=[
                    Swing(
                        kind="LOW",
                        index=10,
                        ts=T0 - 50 * M5_MS,
                        price=95.0,
                        confirmed_index=11,
                        confirmed_ts=T0 - 49 * M5_MS,
                    )
                ],
            )
            aois = {
                "15m": _aoi(
                    "15m",
                    [_zone("d1", "BULLISH", 95.0, 96.0, "DEMAND", "M15")],
                )
            }
            result = analyze_continuation(
                {"1h": _structure("1h", bias="BEARISH"), "15m": m15},
                aois,
                _state(state=TREND_DOWN, direction="DOWN"),
            )
            self.assertEqual(result["score"], 30)
            self.assertEqual(
                result["rr"],
                {
                    "entry_area": 100.0,
                    "invalidation_price": None,
                    "targets": [96.0],
                    "risk": None,
                    "reward": None,
                    "rr": None,
                    "valid": False,
                },
            )
            self.assertEqual(result["entry_area"], 100.0)
            self.assertIsNone(result["invalidation_price"])
            self.assertEqual(result["targets"], [96.0])
            self.assertEqual(result["reasons_for"], ["H1 struktur turun selaras"])
            self.assertEqual(
                result["reasons_against"], ["skor di bawah ambang kontinuasi"]
            )
