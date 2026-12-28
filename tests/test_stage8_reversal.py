"""Phase C.3.3 Batches 1–2 — Reversal Engine contract tests.

Isolated contracts against analysis/reversal.py (production read-only).

Implementation contracts verified here:
- Inputs: per-TF ``StructureReport`` (``trend``, ``events``, ``swings``,
  ``last_price``, ``last_ts``), per-TF ``AOIReport``, and the emitted
  ``StateReport``. The engine consumes ``state.state`` and ``state.prev_state``
  (not ``state.direction`` or ``state.bias``); ``state.direction``/``bias``
  are not read by ``_htf_trend``.
- Dominant H1 trend resolution order: emitted ``state.state`` TREND_UP/DOWN,
  then ``structures["1h"].trend["trend"]`` UP/DOWN, then
  ``state.prev_state`` if it is a trend state, else no reversal context.
- Reversal direction is the opposite of the dominant trend, reported as
  ``"DOWN"``/``"UP"`` (not BULLISH/BEARISH).
- Tiered scoring: 8 weighted checklist items (sum 100). Weights: htf_aoi 15,
  trend_weakening 15, failed_breakout 15, liquidity_sweep 15, choch 15,
  opposite_bos 15, momentum_shift 5, rejection 5.
  Tiers: no H1 evidence / LTF only -> EARLY WARNING (LTF only if no H1 item);
  CHoCH + opposite BOS -> HTF REVERSAL CONFIRMED; CHoCH + sweep/failed
  breakout -> STRUCTURAL REVERSAL; score >= 35 with weakening or failed
  breakout -> POTENTIAL REVERSAL; otherwise EARLY WARNING (score > 0) or
  NO REVERSAL (score 0).
- ``available`` is ``tier >= TIER_EARLY`` even for LTF-only early warnings;
  ``transition_required`` is ``tier >= TIER_STRUCTURAL``.
- Evidence lists are not entry signals and do not assert invalidation of the
  higher-timeframe trend; a lower-timeframe reversal is only an early warning.

Deterministic synthetic fixtures only; no network, no datasets.
"""

from __future__ import annotations

import unittest

from analysis.aoi import AOIReport
from analysis.mtf import iso_utc
from analysis.reversal import (
    EARLY_WARNING,
    HTF_REVERSAL_LABEL,
    NO_REVERSAL,
    TIER_EARLY,
    TIER_HTF,
    TIER_NONE,
    WEIGHTS,
    analyze_reversal,
)
from analysis.state import (
    StateReport,
    TREND_DOWN,
    TREND_UP,
    UNCERTAIN,
)
from analysis.structure import StructureReport
from analysis.swings import Swing
from tests.helpers import START_MS

H1_MS = 3_600_000
M15_MS = 900_000
M5_MS = 300_000
T0 = START_MS + 100 * H1_MS

NO_TREND_REASON = "tidak ada tren H1 dominan yang bisa dibalik"
NOTE = (
    "reversal hanya diklaim bila bukti H1 cukup; "
    "signal LTF tunggal diperlakukan sebagai peringatan dini"
)


def _structure(
    timeframe: str,
    *,
    atr: float = 10.0,
    last_price: float | None = 100.0,
    last_ts: int | None = T0,
    bias: str = "NEUTRAL",
    events: list[dict[str, object]] | None = None,
    swings: list[Swing] | None = None,
    trend: dict[str, object] | None = None,
    bars: int = 60,
) -> StructureReport:
    return StructureReport(
        timeframe=timeframe,
        bars=bars,
        atr=atr,
        swings=list(swings or []),
        labels=[],
        events=list(events or []),
        trend=dict(trend or {}),
        bias=bias,
        last_price=last_price,
        last_ts=last_ts,
    )


def _event(
    kind: str,
    direction: str,
    ts: int,
    *,
    event_id: str,
    timeframe: str = "1h",
    level: float | None = None,
    price: float = 100.0,
) -> dict[str, object]:
    return {
        "event": kind,
        "event_id": event_id,
        "timeframe": timeframe,
        "display_timeframe": {"1h": "H1", "15m": "M15", "5m": "M5", "1m": "M1"}[
            timeframe
        ],
        "ts": int(ts),
        "ts_utc": iso_utc(int(ts)),
        "price": float(price),
        "level": float(level) if level is not None else None,
        "direction": direction,
        "confirmation_state": "CONFIRMED",
        "confirmed_at_ts": int(ts),
    }


def _zone(
    zone_id: str,
    bias: str,
    lower: float,
    upper: float,
    zone_type: str,
    display: str = "H1",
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
    state: str,
    direction: str,
    prev_state: str | None = None,
    bias: dict[str, str] | None = None,
) -> StateReport:
    return StateReport(
        timeframe="1h",
        state=state,
        prev_state=state if prev_state is None else prev_state,
        direction=direction,
        bias=dict(bias or {}),
    )


def _swing(kind: str, price: float, index: int, ts: int) -> Swing:
    return Swing(
        kind=kind,
        index=index,
        ts=int(ts),
        price=float(price),
        confirmed_index=index + 1,
        confirmed_ts=int(ts) + H1_MS,
    )


class Stage8ReversalContractTests(unittest.TestCase):
    def test_valid_bullish_reversal(self):
        # Dominant H1 trend is DOWN; all reversal evidence is BULLISH.
        h1 = _structure(
            "1h",
            trend={
                "trend": "DOWN",
                "weakening": True,
                "last_high": "LH",
                "last_low": "LL",
            },
            swings=[
                _swing("LOW", 90.0, 10, T0 - 20 * H1_MS),
                _swing("HIGH", 104.0, 20, T0 - 5 * H1_MS),
            ],
            events=[
                _event(
                    "FAILED_BREAKOUT",
                    "BEARISH",
                    T0 - 4 * H1_MS,
                    event_id="1h:FAILED_BREAKOUT:1",
                    price=95.0,
                    level=94.0,
                ),
                _event(
                    "LIQUIDITY_SWEEP",
                    "BULLISH",
                    T0 - 3 * H1_MS,
                    event_id="1h:LIQUIDITY_SWEEP:2",
                    price=93.0,
                    level=92.0,
                ),
                _event(
                    "CHoCH",
                    "BULLISH",
                    T0 - 2 * H1_MS,
                    event_id="1h:CHoCH:3",
                    price=98.5,
                    level=98.0,
                ),
                _event(
                    "BOS",
                    "BULLISH",
                    T0 - 1 * H1_MS,
                    event_id="1h:BOS:4",
                    price=101.2,
                    level=101.0,
                ),
            ],
        )
        m15 = _structure(
            "15m",
            bias="BULLISH",
            events=[
                _event(
                    "BOS",
                    "BULLISH",
                    T0 - 2 * M15_MS,
                    timeframe="15m",
                    event_id="15m:BOS:1",
                    price=99.0,
                    level=98.0,
                ),
            ],
        )
        m5 = _structure(
            "5m",
            bias="BULLISH",
            events=[
                _event(
                    "LIQUIDITY_SWEEP",
                    "BULLISH",
                    T0 - 2 * M5_MS,
                    timeframe="5m",
                    event_id="5m:LIQUIDITY_SWEEP:1",
                    price=94.0,
                    level=93.0,
                ),
            ],
        )
        aois = {
            "1h": _aoi(
                "1h",
                [_zone("1h-DEMAND-1", "BULLISH", 99.0, 101.0, "DEMAND")],
                atr=10.0,
            )
        }
        state = _state(state=TREND_DOWN, direction="DOWN", bias={"15m": "DOWN"})

        result = analyze_reversal({"1h": h1, "15m": m15, "5m": m5}, aois, state)

        # Independent expectation: DOWN trend reversed by BULLISH evidence.
        # checklist hits: htf_aoi 15 (price 100 inside H1 demand 99..101),
        # trend_weakening 15 (H1 trend weakening), failed_breakout 15 (H1
        # BEARISH FAILED_BREAKOUT), liquidity_sweep 15 (H1 BULLISH sweep),
        # choch 15 (H1 BULLISH CHoCH), opposite_bos 15 (H1 BULLISH BOS),
        # momentum_shift 5 (M15 BULLISH BOS), rejection 5 (M5 BULLISH sweep).
        # Total 100; CHoCH + opposite BOS -> HTF REVERSAL CONFIRMED (tier 4).
        self.assertEqual(result["checklist"], {key: True for key in WEIGHTS})
        self.assertEqual(result["score"], 100)
        self.assertEqual(result["label"], HTF_REVERSAL_LABEL)
        self.assertEqual(result["tier"], TIER_HTF)
        self.assertTrue(result["available"])
        self.assertEqual(result["direction"], "UP")
        self.assertEqual(result["against_trend"], "DOWN")
        self.assertTrue(result["htf_confirmed"])
        self.assertFalse(result["ltf_only"])
        self.assertTrue(result["transition_required"])
        self.assertEqual(result["reasons_against"], [])
        self.assertEqual(
            result["reasons_for"],
            [
                "harga dekat AOI H1 DEMAND (BULLISH)",
                "struktur H1 melemah (swing tidak lagi progresif)",
                f"failed breakout H1 BEARISH pada {iso_utc(T0 - 4 * H1_MS)}",
                "liquidity sweep H1 BULLISH pada level 92.0",
                f"CHoCH H1 BULLISH pada {iso_utc(T0 - 2 * H1_MS)}",
                "BOS H1 BULLISH mengonfirmasi perubahan struktur",
                "LTF menampilkan pergeseran momentum berlawanan",
            ],
        )
        self.assertEqual(
            [(entry["type"], entry["timeframe"]) for entry in result["evidence"]],
            [
                ("HTF_AOI", "1h"),
                ("FAILED_BREAKOUT", "1h"),
                ("LIQUIDITY_SWEEP", "1h"),
                ("CHoCH", "1h"),
                ("BOS", "1h"),
                ("BOS", "15m"),
                ("LIQUIDITY_SWEEP", "5m"),
            ],
        )
        self.assertEqual(
            result["evidence"][0],
            {"type": "HTF_AOI", "timeframe": "1h", "zone_id": "1h-DEMAND-1"},
        )
        # Confirmation level: last BULLISH structural event in h1.events (BOS
        # level 101.0). Invalidation: expected HIGH side for an UP reversal.
        self.assertEqual(result["confirmation_level"], 101.0)
        self.assertEqual(result["invalidation_price"], 104.0)
        self.assertEqual(result["note"], NOTE)
        # Determinism: identical inputs yield identical output.
        self.assertEqual(
            analyze_reversal({"1h": h1, "15m": m15, "5m": m5}, aois, state), result
        )

    def test_valid_bearish_reversal(self):
        # Dominant H1 trend is UP; all reversal evidence is BEARISH.
        h1 = _structure(
            "1h",
            trend={
                "trend": "UP",
                "weakening": True,
                "last_high": "HH",
                "last_low": "HL",
            },
            swings=[
                _swing("LOW", 92.0, 10, T0 - 20 * H1_MS),
                _swing("HIGH", 105.0, 20, T0 - 5 * H1_MS),
            ],
            events=[
                _event(
                    "FAILED_BREAKOUT",
                    "BULLISH",
                    T0 - 4 * H1_MS,
                    event_id="1h:FAILED_BREAKOUT:1",
                    price=105.0,
                    level=106.0,
                ),
                _event(
                    "LIQUIDITY_SWEEP",
                    "BEARISH",
                    T0 - 3 * H1_MS,
                    event_id="1h:LIQUIDITY_SWEEP:2",
                    price=107.0,
                    level=108.0,
                ),
                _event(
                    "CHoCH",
                    "BEARISH",
                    T0 - 2 * H1_MS,
                    event_id="1h:CHoCH:3",
                    price=101.5,
                    level=102.0,
                ),
                _event(
                    "BOS",
                    "BEARISH",
                    T0 - 1 * H1_MS,
                    event_id="1h:BOS:4",
                    price=99.0,
                    level=98.0,
                ),
            ],
        )
        m15 = _structure(
            "15m",
            bias="BEARISH",
            events=[
                _event(
                    "CHoCH",
                    "BEARISH",
                    T0 - 2 * M15_MS,
                    timeframe="15m",
                    event_id="15m:CHoCH:1",
                    price=101.0,
                    level=102.0,
                ),
            ],
        )
        m5 = _structure(
            "5m",
            bias="BEARISH",
            events=[
                _event(
                    "FAILED_BREAKOUT",
                    "BEARISH",
                    T0 - 2 * M5_MS,
                    timeframe="5m",
                    event_id="5m:FAILED_BREAKOUT:1",
                    price=101.0,
                    level=102.0,
                ),
            ],
        )
        aois = {
            "1h": _aoi(
                "1h",
                [_zone("1h-SUPPLY-1", "BEARISH", 99.0, 101.0, "SUPPLY")],
                atr=10.0,
            )
        }
        state = _state(state=TREND_UP, direction="UP", bias={"15m": "UP"})

        result = analyze_reversal({"1h": h1, "15m": m15, "5m": m5}, aois, state)

        # Mirror expectation: UP trend reversed by BEARISH evidence; all eight
        # checklist items hit -> 100; CHoCH + opposite BOS -> HTF tier.
        self.assertEqual(result["checklist"], {key: True for key in WEIGHTS})
        self.assertEqual(result["score"], 100)
        self.assertEqual(result["label"], HTF_REVERSAL_LABEL)
        self.assertEqual(result["tier"], TIER_HTF)
        self.assertTrue(result["available"])
        self.assertEqual(result["direction"], "DOWN")
        self.assertEqual(result["against_trend"], "UP")
        self.assertTrue(result["htf_confirmed"])
        self.assertFalse(result["ltf_only"])
        self.assertTrue(result["transition_required"])
        self.assertEqual(result["reasons_against"], [])
        self.assertEqual(
            result["reasons_for"],
            [
                "harga dekat AOI H1 SUPPLY (BEARISH)",
                "struktur H1 melemah (swing tidak lagi progresif)",
                f"failed breakout H1 BULLISH pada {iso_utc(T0 - 4 * H1_MS)}",
                "liquidity sweep H1 BEARISH pada level 108.0",
                f"CHoCH H1 BEARISH pada {iso_utc(T0 - 2 * H1_MS)}",
                "BOS H1 BEARISH mengonfirmasi perubahan struktur",
                "LTF menampilkan pergeseran momentum berlawanan",
            ],
        )
        self.assertEqual(
            [(entry["type"], entry["timeframe"]) for entry in result["evidence"]],
            [
                ("HTF_AOI", "1h"),
                ("FAILED_BREAKOUT", "1h"),
                ("LIQUIDITY_SWEEP", "1h"),
                ("CHoCH", "1h"),
                ("BOS", "1h"),
                ("CHoCH", "15m"),
                ("FAILED_BREAKOUT", "5m"),
            ],
        )
        # Confirmation level: last BEARISH structural event in h1.events (BOS
        # level 98.0). Invalidation: expected LOW side for a DOWN reversal.
        self.assertEqual(result["confirmation_level"], 98.0)
        self.assertEqual(result["invalidation_price"], 92.0)
        self.assertEqual(result["note"], NOTE)
        self.assertEqual(
            analyze_reversal({"1h": h1, "15m": m15, "5m": m5}, aois, state), result
        )

    def test_insufficient_reversal_evidence(self):
        state = _state(state=TREND_DOWN, direction="DOWN")

        with self.subTest("no reversal evidence at all"):
            h1 = _structure(
                "1h", trend={"trend": "DOWN", "weakening": False}
            )
            result = analyze_reversal({"1h": h1}, {}, state)

            # No checklist item hits -> score 0 -> NO REVERSAL, unavailable.
            # Direction still reports the opposite trend ("UP").
            self.assertEqual(result["checklist"], {key: False for key in WEIGHTS})
            self.assertEqual(result["score"], 0)
            self.assertEqual(result["label"], NO_REVERSAL)
            self.assertEqual(result["tier"], TIER_NONE)
            self.assertFalse(result["available"])
            self.assertEqual(result["direction"], "UP")
            self.assertEqual(result["against_trend"], "DOWN")
            self.assertFalse(result["htf_confirmed"])
            self.assertFalse(result["ltf_only"])
            self.assertFalse(result["transition_required"])
            self.assertIsNone(result["confirmation_level"])
            self.assertIsNone(result["invalidation_price"])
            self.assertEqual(result["evidence"], [])
            self.assertEqual(result["reasons_for"], [])
            self.assertEqual(
                result["reasons_against"],
                [
                    "belum ada CHoCH H1 berlawanan tren",
                    "bukti reversal belum memenuhi ambang minimum",
                ],
            )

        with self.subTest("H1 AOI + weakening only = 30, below 35 potential threshold"):
            h1 = _structure(
                "1h", trend={"trend": "DOWN", "weakening": True}
            )
            aois = {
                "1h": _aoi(
                    "1h",
                    [_zone("1h-DEMAND-1", "BULLISH", 99.0, 101.0, "DEMAND")],
                    atr=10.0,
                )
            }
            result = analyze_reversal({"1h": h1}, aois, state)

            # htf_aoi 15 + trend_weakening 15 = 30 < 35 and no CHoCH, so the
            # tier is EARLY WARNING (available but not structural/HTF).
            self.assertEqual(
                result["checklist"],
                {
                    "htf_aoi": True,
                    "trend_weakening": True,
                    "failed_breakout": False,
                    "liquidity_sweep": False,
                    "choch": False,
                    "opposite_bos": False,
                    "momentum_shift": False,
                    "rejection": False,
                },
            )
            self.assertEqual(result["score"], 30)
            self.assertEqual(result["label"], EARLY_WARNING)
            self.assertEqual(result["tier"], TIER_EARLY)
            self.assertTrue(result["available"])
            self.assertEqual(result["direction"], "UP")
            self.assertFalse(result["htf_confirmed"])
            self.assertFalse(result["ltf_only"])
            self.assertFalse(result["transition_required"])
            self.assertEqual(
                result["reasons_against"],
                ["belum ada CHoCH H1 berlawanan tren"],
            )

        with self.subTest("LTF-only momentum is early warning, not HTF reversal"):
            h1 = _structure(
                "1h", trend={"trend": "DOWN", "weakening": False}
            )
            m15 = _structure(
                "15m",
                bias="BULLISH",
                events=[
                    _event(
                        "BOS",
                        "BULLISH",
                        T0 - 2 * M15_MS,
                        timeframe="15m",
                        event_id="15m:BOS:1",
                        price=99.0,
                        level=98.0,
                    ),
                ],
            )
            result = analyze_reversal({"1h": h1, "15m": m15}, {}, state)

            # momentum_shift 5 only -> no H1 evidence -> ltf_only True and
            # label "EARLY WARNING (LTF only)"; tier stays TIER_EARLY, so
            # available is True but transition_required is False.
            self.assertEqual(result["score"], 5)
            self.assertEqual(result["tier"], TIER_EARLY)
            self.assertEqual(result["label"], f"{EARLY_WARNING} (LTF only)")
            self.assertTrue(result["available"])
            self.assertTrue(result["ltf_only"])
            self.assertFalse(result["htf_confirmed"])
            self.assertFalse(result["transition_required"])
            self.assertEqual(
                result["reasons_for"],
                ["LTF menampilkan pergeseran momentum berlawanan"],
            )
            self.assertEqual(
                result["reasons_against"],
                [
                    "belum ada CHoCH H1 berlawanan tren",
                    "bukti hanya di M5/M1 — CHoCH M1 tunggal bukan reversal H1",
                ],
            )

        with self.subTest("LTF events in the dominant-trend direction are ignored"):
            h1 = _structure(
                "1h", trend={"trend": "DOWN", "weakening": False}
            )
            m15 = _structure(
                "15m",
                bias="BEARISH",
                events=[
                    _event(
                        "CHoCH",
                        "BEARISH",
                        T0 - 2 * M15_MS,
                        timeframe="15m",
                        event_id="15m:CHoCH:1",
                        price=95.0,
                        level=96.0,
                    ),
                ],
            )
            result = analyze_reversal({"1h": h1, "15m": m15}, {}, state)

            # momentum_shift searches only BULLISH events (opposite the DOWN
            # trend); a BEARISH M15 event does not score.
            self.assertFalse(result["checklist"]["momentum_shift"])
            self.assertEqual(result["score"], 0)
            self.assertEqual(result["label"], NO_REVERSAL)
            self.assertFalse(result["available"])
            self.assertFalse(result["ltf_only"])

    def test_conflicting_or_absent_trend_context(self):
        with self.subTest("absent trend context short-circuits to empty output"):
            h1 = _structure(
                "1h",
                trend={"trend": "MIXED", "weakening": True},
                events=[
                    _event(
                        "CHoCH",
                        "BULLISH",
                        T0 - 1 * H1_MS,
                        event_id="1h:CHoCH:1",
                        price=101.0,
                        level=101.0,
                    ),
                    _event(
                        "BOS",
                        "BULLISH",
                        T0 - 1 * H1_MS,
                        event_id="1h:BOS:2",
                        price=102.0,
                        level=102.0,
                    ),
                ],
            )
            aois = {
                "1h": _aoi(
                    "1h",
                    [_zone("1h-DEMAND-1", "BULLISH", 99.0, 101.0, "DEMAND")],
                    atr=10.0,
                )
            }
            state = _state(
                state=UNCERTAIN, prev_state=UNCERTAIN, direction="NEUTRAL"
            )
            result = analyze_reversal({"1h": h1}, aois, state)

            # No emitted trend, H1 trend is MIXED, prev_state is not a trend:
            # the engine returns the fixed empty dict and ignores evidence.
            self.assertEqual(
                result,
                {
                    "available": False,
                    "direction": None,
                    "label": NO_REVERSAL,
                    "tier": TIER_NONE,
                    "score": 0,
                    "against_trend": None,
                    "checklist": {},
                    "evidence": [],
                    "reasons_for": [],
                    "reasons_against": [NO_TREND_REASON],
                    "htf_confirmed": False,
                    "ltf_only": False,
                    "confirmation_level": None,
                    "invalidation_price": None,
                    "transition_required": False,
                    "note": NO_TREND_REASON,
                },
            )

        with self.subTest("emitted state wins over conflicting H1 structure trend"):
            h1 = _structure(
                "1h",
                trend={"trend": "DOWN", "weakening": True},
                events=[
                    _event(
                        "CHoCH",
                        "BEARISH",
                        T0 - 2 * H1_MS,
                        event_id="1h:CHoCH:1",
                        price=101.0,
                        level=102.0,
                    ),
                    _event(
                        "BOS",
                        "BEARISH",
                        T0 - 1 * H1_MS,
                        event_id="1h:BOS:2",
                        price=98.0,
                        level=98.0,
                    ),
                ],
            )
            state = _state(state=TREND_UP, direction="UP")
            result = analyze_reversal({"1h": h1}, {}, state)

            # state.state TREND_UP wins over h1.trend DOWN: against_trend is
            # "UP" and the reversal direction is "DOWN". trend_weakening 15 +
            # CHoCH 15 + opposite_bos 15 = 45; CHoCH + opposite BOS -> HTF.
            self.assertEqual(result["against_trend"], "UP")
            self.assertEqual(result["direction"], "DOWN")
            self.assertEqual(result["score"], 45)
            self.assertEqual(result["tier"], TIER_HTF)
            self.assertEqual(result["label"], HTF_REVERSAL_LABEL)
            self.assertTrue(result["available"])
            self.assertTrue(result["htf_confirmed"])
            self.assertTrue(result["transition_required"])
            self.assertEqual(
                result["checklist"],
                {
                    "htf_aoi": False,
                    "trend_weakening": True,
                    "failed_breakout": False,
                    "liquidity_sweep": False,
                    "choch": True,
                    "opposite_bos": True,
                    "momentum_shift": False,
                    "rejection": False,
                },
            )
            self.assertEqual(result["confirmation_level"], 98.0)
            self.assertIsNone(result["invalidation_price"])
            self.assertEqual(
                result["reasons_for"],
                [
                    "struktur H1 melemah (swing tidak lagi progresif)",
                    f"CHoCH H1 BEARISH pada {iso_utc(T0 - 2 * H1_MS)}",
                    "BOS H1 BEARISH mengonfirmasi perubahan struktur",
                ],
            )
            self.assertEqual(result["reasons_against"], [])

        with self.subTest("previous trend state is used when current state is uncertain"):
            h1 = _structure(
                "1h", trend={"trend": "MIXED", "weakening": False}
            )
            state = _state(
                state=UNCERTAIN, prev_state=TREND_DOWN, direction="NEUTRAL"
            )
            result = analyze_reversal({"1h": h1}, {}, state)

            # prev_state TREND_DOWN resolves the dominant trend to DOWN.
            self.assertEqual(result["against_trend"], "DOWN")
            self.assertEqual(result["direction"], "UP")
            self.assertEqual(result["score"], 0)
            self.assertEqual(result["label"], NO_REVERSAL)
            self.assertFalse(result["available"])
            self.assertEqual(
                result["reasons_against"],
                [
                    "belum ada CHoCH H1 berlawanan tren",
                    "bukti reversal belum memenuhi ambang minimum",
                ],
            )

    def test_empty_or_insufficient_market_data(self):
        with self.subTest("no structures at all"):
            state = _state(
                state=UNCERTAIN, prev_state=UNCERTAIN, direction="NEUTRAL"
            )
            result = analyze_reversal({}, {}, state)

            self.assertEqual(
                result,
                {
                    "available": False,
                    "direction": None,
                    "label": NO_REVERSAL,
                    "tier": TIER_NONE,
                    "score": 0,
                    "against_trend": None,
                    "checklist": {},
                    "evidence": [],
                    "reasons_for": [],
                    "reasons_against": [NO_TREND_REASON],
                    "htf_confirmed": False,
                    "ltf_only": False,
                    "confirmation_level": None,
                    "invalidation_price": None,
                    "transition_required": False,
                    "note": NO_TREND_REASON,
                },
            )
            # Determinism on empty input.
            self.assertEqual(analyze_reversal({}, {}, state), result)

        with self.subTest("zero-bar 1h structure and no priced bars"):
            empty_h1 = _structure(
                "1h",
                bars=0,
                atr=0.0,
                last_price=None,
                last_ts=None,
                trend={"trend": "UNDEFINED", "weakening": False},
            )
            # A BEARISH H1 zone spanning 0 would match price 0 if the price > 0
            # guard were absent; the guard keeps htf_aoi False.
            aois = {
                "1h": _aoi(
                    "1h",
                    [_zone("1h-SUPPLY-1", "BEARISH", -5.0, 5.0, "SUPPLY")],
                    atr=10.0,
                )
            }
            state = _state(state=TREND_UP, direction="UP")
            result = analyze_reversal({"1h": empty_h1}, aois, state)

            # Trend comes from emitted state TREND_UP; with last_ts None and
            # no priced bars, every checklist item is False -> score 0.
            self.assertEqual(result["against_trend"], "UP")
            self.assertEqual(result["direction"], "DOWN")
            self.assertEqual(result["checklist"], {key: False for key in WEIGHTS})
            self.assertEqual(result["score"], 0)
            self.assertEqual(result["label"], NO_REVERSAL)
            self.assertEqual(result["tier"], TIER_NONE)
            self.assertFalse(result["available"])
            self.assertFalse(result["htf_confirmed"])
            self.assertFalse(result["ltf_only"])
            self.assertFalse(result["transition_required"])
            self.assertIsNone(result["confirmation_level"])
            self.assertIsNone(result["invalidation_price"])
            self.assertEqual(result["evidence"], [])
            self.assertEqual(result["reasons_for"], [])
            self.assertEqual(
                result["reasons_against"],
                [
                    "belum ada CHoCH H1 berlawanan tren",
                    "bukti reversal belum memenuhi ambang minimum",
                ],
            )
            self.assertEqual(result["note"], NOTE)


class Stage8ReversalTemporalTests(unittest.TestCase):
    """Reproduce violations of as-of evidence eligibility without changing production."""

    def _analyze(self, h1_events=(), lower=None):
        structures = {"1h": _structure("1h", events=list(h1_events))}
        if lower is not None:
            structures[lower.timeframe] = lower
        return analyze_reversal(
            structures, {}, _state(state=TREND_DOWN, direction="DOWN")
        )

    def _assert_evidence(self, result, *, score, level, ids):
        self.assertEqual(
            (
                result["score"],
                result["confirmation_level"],
                [event["event_id"] for event in result["evidence"]],
            ),
            (score, level, ids),
        )

    def test_future_h1_bos_cannot_confirm_reversal(self):
        choch = _event("CHoCH", "BULLISH", T0, event_id="choch", level=102)
        future = _event("BOS", "BULLISH", T0 + H1_MS, event_id="future", level=110)

        result = self._analyze([choch, future])
        self._assert_evidence(result, score=15, level=102, ids=["choch"])
        self.assertEqual(result["tier"], TIER_EARLY)
        self.assertFalse(result["htf_confirmed"])
        self.assertFalse(result["transition_required"])

    def test_h1_choch_confirmed_after_cutoff_is_unavailable(self):
        late = _event("CHoCH", "BULLISH", T0 - H1_MS, event_id="late", level=108)
        late["confirmed_at_ts"] = T0 + H1_MS

        result = self._analyze([late])
        self._assert_evidence(result, score=0, level=None, ids=[])
        self.assertEqual(result["label"], NO_REVERSAL)

    def test_h1_confirmation_state_and_failed_breakout_eligibility(self):
        for kind, direction, status, confirmed_at in (
            ("CHoCH", "BULLISH", "PENDING", None),
            ("BOS", "BULLISH", "INVALIDATED", T0),
            ("FAILED_BREAKOUT", "BEARISH", "INVALIDATED", T0 + H1_MS),
        ):
            with self.subTest(kind=kind, status=status, confirmed_at=confirmed_at):
                event = _event(
                    kind, direction, T0 - H1_MS, event_id="ineligible", level=108
                )
                event.update(confirmation_state=status, confirmed_at_ts=confirmed_at)
                self._assert_evidence(
                    self._analyze([event]), score=0, level=None, ids=[]
                )

    def test_lower_timeframe_uses_its_own_cutoff_and_confirmation_state(self):
        cutoff = T0 - M15_MS
        for timeframe, kind, timestamp, status, confirmed_at in (
            ("15m", "BOS", cutoff + 1, "CONFIRMED", cutoff + 1),
            ("5m", "BOS", cutoff - M5_MS, "CONFIRMED", cutoff + 1),
            ("1m", "LIQUIDITY_SWEEP", cutoff, "PENDING", None),
        ):
            with self.subTest(timeframe=timeframe, kind=kind, status=status):
                event = _event(
                    kind, "BULLISH", timestamp, event_id="ltf", timeframe=timeframe
                )
                event.update(confirmation_state=status, confirmed_at_ts=confirmed_at)
                lower = _structure(timeframe, last_ts=cutoff, events=[event])
                result = self._analyze(lower=lower)
                self._assert_evidence(result, score=0, level=None, ids=[])
                self.assertFalse(result["ltf_only"])

    def test_cutoff_inclusive_and_legacy_evidence_remains_eligible(self):
        legacy = _event("BOS", "BULLISH", T0, event_id="legacy", level=109)
        del legacy["confirmation_state"]
        del legacy["confirmed_at_ts"]
        choch = _event("CHoCH", "BULLISH", T0 - H1_MS, event_id="choch", level=102)
        choch["confirmed_at_ts"] = T0
        failed = _event("FAILED_BREAKOUT", "BEARISH", T0, event_id="failed")
        failed["confirmation_state"] = "INVALIDATED"

        for event, level in ((legacy, 109), (choch, 102), (failed, None)):
            with self.subTest(event=event["event_id"]):
                self._assert_evidence(
                    self._analyze([event]), score=15, level=level, ids=[event["event_id"]]
                )

        cutoff = T0 - M15_MS
        momentum = _event("BOS", "BULLISH", cutoff, event_id="ltf", timeframe="15m")
        lower = _structure("15m", last_ts=cutoff, events=[momentum])
        result = self._analyze(lower=lower)
        self._assert_evidence(result, score=5, level=None, ids=["ltf"])
        self.assertTrue(result["ltf_only"])


if __name__ == "__main__":
    unittest.main()
