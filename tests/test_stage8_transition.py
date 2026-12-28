"""Deterministic contracts for Stage 8 transition detection and H1 evidence."""

import unittest

from analysis.mtf import iso_utc
from analysis.state import BREAKOUT, RANGE, TREND_DOWN, TREND_UP, WEAKENING, StateReport
from analysis.structure import StructureReport
from analysis.transition import analyze_transition
from tests.helpers import START_MS

H1_MS = 3_600_000
CUTOFF = START_MS + 24 * H1_MS


def _report(timeframe="1h", *, close=100.0, events=()):
    return StructureReport(
        timeframe, 24, 2.0, [], [], list(events), last_price=close, last_ts=CUTOFF
    )


def _event(kind, *, direction="BULLISH", ts=CUTOFF, invalidation=None):
    return {
        "event": kind,
        "event_id": f"{kind}-{ts}",
        "timeframe": "1h",
        "direction": direction,
        "ts": ts,
        "ts_utc": iso_utc(ts),
        "price": 100.0,
        "confirmation_state": "CONFIRMED",
        "confirmed_at_ts": ts,
        "invalidation_price": invalidation,
    }


def _analyze(structures, *, before=RANGE, after=TREND_UP, transition=None):
    state = StateReport(
        "1h", after, before, "NEUTRAL", since_ts=CUTOFF, transition=transition
    )
    return analyze_transition(structures, {}, state)


class Stage8TransitionContractTests(unittest.TestCase):
    def test_unchanged_state_has_no_transition(self):
        result = _analyze({}, before=RANGE, after=RANGE)
        self.assertFalse(result["available"])
        self.assertFalse(result["detected"])
        self.assertIsNone(result["event"])
        self.assertEqual(result["confirmation_state"], "NONE")
        self.assertEqual(result["since_utc"], iso_utc(CUTOFF))

    def test_detected_state_changes_remain_pending_without_h1_evidence(self):
        for before, after, name in (
            (TREND_UP, WEAKENING, "trend_to_weakening"),
            (RANGE, BREAKOUT, "range_to_breakout"),
            (WEAKENING, TREND_DOWN, f"{WEAKENING.lower()}_to_{TREND_DOWN.lower()}"),
        ):
            with self.subTest(before=before, after=after):
                result = _analyze({}, before=before, after=after)
                self.assertTrue(result["available"])
                self.assertTrue(result["detected"])
                self.assertEqual((result["from_state"], result["to_state"]), (before, after))
                self.assertEqual(result["event"], name)
                self.assertEqual(result["confirmation_state"], "PENDING")
                self.assertEqual(result["evidence"], [])

    def test_emitted_transition_overrides_inferred_event_even_if_state_is_held(self):
        emitted = {"event": "hysteresis_hold", "note": "waiting for evidence"}
        result = _analyze({}, before=RANGE, after=RANGE, transition=emitted)
        self.assertEqual(result["event"], "hysteresis_hold")
        self.assertEqual(result["note"], "waiting for evidence")
        self.assertEqual(result["confirmation_state"], "PENDING")

    def test_h1_sweep_and_choch_must_match_target_direction(self):
        for after, direction, other in (
            (TREND_UP, "BULLISH", "BEARISH"),
            (TREND_DOWN, "BEARISH", "BULLISH"),
        ):
            with self.subTest(after=after):
                sweep = _event("LIQUIDITY_SWEEP", direction=direction, ts=CUTOFF - 20 * H1_MS)
                wrong = _event("CHoCH", direction=other, ts=CUTOFF - H1_MS)
                choch = _event("CHoCH", direction=direction)
                result = _analyze({"1h": _report(events=[sweep, wrong])}, after=after)
                self.assertEqual(result["confirmation_state"], "PENDING")
                structures = {"1h": _report(events=[sweep, wrong, choch])}
                result = _analyze(structures, after=after)
                self.assertEqual(result, _analyze(structures, after=after))
                self.assertEqual(result["confirmation_state"], "CONFIRMED")
                self.assertEqual(
                    [event["event_id"] for event in result["evidence"]],
                    [sweep["event_id"], choch["event_id"]],
                )

    def test_h1_close_must_strictly_cross_the_level(self):
        for after, close, expected in (
            (TREND_UP, 101, "CONFIRMED"),
            (TREND_DOWN, 99, "CONFIRMED"),
            (TREND_UP, 100, "PENDING"),
            (TREND_DOWN, 100, "PENDING"),
        ):
            with self.subTest(after=after, close=close):
                bos = _event("BOS", invalidation=100)
                result = _analyze({"1h": _report(close=close, events=[bos])}, after=after)
                self.assertEqual(result["confirmation_level"], 100)
                self.assertEqual(result["confirmation_state"], expected)


class Stage8TransitionEvidenceTests(unittest.TestCase):
    def test_lower_timeframe_price_cannot_substitute_for_h1_close(self):
        bos = _event("BOS", invalidation=100)
        for h1_close, m1_close, expected in (
            (99, 101, "PENDING"),
            (101, 99, "CONFIRMED"),
            (None, 101, "PENDING"),
        ):
            with self.subTest(h1_close=h1_close, m1_close=m1_close):
                structures = {
                    "1h": _report(close=h1_close, events=[bos]),
                    "1m": _report("1m", close=m1_close),
                }
                self.assertEqual(_analyze(structures)["confirmation_state"], expected)

    def test_unavailable_h1_choch_cannot_complete_a_sweep_pair(self):
        sweep = _event("LIQUIDITY_SWEEP", ts=CUTOFF - H1_MS)
        for ts, status, confirmed_at in (
            (CUTOFF + 1, "CONFIRMED", CUTOFF + 1),
            (CUTOFF, "CONFIRMED", CUTOFF + 1),
            (CUTOFF, "PENDING", None),
            (CUTOFF, "INVALIDATED", CUTOFF),
        ):
            with self.subTest(ts=ts, status=status, confirmed_at=confirmed_at):
                choch = _event("CHoCH", ts=ts)
                choch.update(confirmation_state=status, confirmed_at_ts=confirmed_at)
                result = _analyze({"1h": _report(events=[sweep, choch])})
                self.assertEqual(result["confirmation_state"], "PENDING")
                self.assertEqual(
                    [event["event_id"] for event in result["evidence"]], [sweep["event_id"]]
                )

    def test_future_bos_cannot_supply_the_close_confirmation_level(self):
        prior = _event("BOS", invalidation=102)
        future = _event("BOS", ts=CUTOFF + 1, invalidation=98)
        result = _analyze({"1h": _report(close=100, events=[prior, future])})
        self.assertEqual(
            (result["confirmation_state"], result["confirmation_level"]), ("PENDING", 102)
        )


if __name__ == "__main__":
    unittest.main()
