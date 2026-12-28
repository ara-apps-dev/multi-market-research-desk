"""As-of evidence contracts for Stage 8 warnings and opportunity scoring."""

import unittest
from unittest.mock import patch

from analysis.mtf import MTFContext, closed_frame, timeframe_ms
from analysis.opportunity import evaluate_opportunity
from analysis.stage8 import run_analysis
from analysis.state import PULLBACK, TRANSITION, TREND_UP, StateReport, candidate_state, evaluate_state
from analysis.structure import StructureReport, analyze_structure, confirmed_event_as_of
from analysis.warnings import LATE_ENTRY, UNCONFIRMED_BREAKOUT, WEAK_CONFIRMATION, evaluate_warnings
from tests.helpers import START_MS, make_ohlcv

CUTOFF = START_MS + 86_400_000


def _report(timeframe, events):
    return StructureReport(
        timeframe, 20, 1.0, [], [], events, last_price=100.0, last_ts=CUTOFF,
    )


def _warnings(structures):
    state = StateReport("1h", TREND_UP, TREND_UP, "UP")
    result = evaluate_warnings(structures, {}, state, direction="UP", rr=None, zone=None)
    return {warning["code"] for warning in result["warnings"]}


def _event(kind="BOS", **overrides):
    return {
        "event": kind,
        "ts": CUTOFF,
        "direction": "BULLISH",
        "magnitude_atr": 4,
        **overrides,
    }


def _unavailable_events():
    yield _event(ts=CUTOFF + 1)
    yield _event(confirmation_state="CONFIRMED", confirmed_at_ts=CUTOFF + 1)
    yield _event(confirmation_state="PENDING")
    yield _event(confirmation_state="INVALIDATED")


class Stage8TemporalEvidenceTests(unittest.TestCase):
    def test_warning_requires_available_ltf_confirmation(self):
        for event in _unavailable_events():
            with self.subTest(event=event):
                self.assertIn(WEAK_CONFIRMATION, _warnings({"5m": _report("5m", [event])}))
        exact = _event(confirmation_state="CONFIRMED", confirmed_at_ts=CUTOFF)
        self.assertNotIn(WEAK_CONFIRMATION, _warnings({"5m": _report("5m", [exact])}))

    def test_late_entry_warning_requires_available_h1_impulse(self):
        for event in _unavailable_events():
            with self.subTest(event=event):
                self.assertNotIn(LATE_ENTRY, _warnings({"1h": _report("1h", [event])}))
        self.assertIn(LATE_ENTRY, _warnings({"1h": _report("1h", [_event()])}))

    def test_pending_breakout_is_an_annotation_only_when_it_has_occurred(self):
        future = _event("BREAKOUT", ts=CUTOFF + 1, confirmation_state="PENDING")
        exact = _event("BREAKOUT", confirmation_state="PENDING")
        self.assertNotIn(UNCONFIRMED_BREAKOUT, _warnings({"1m": _report("1m", [future])}))
        self.assertIn(UNCONFIRMED_BREAKOUT, _warnings({"1m": _report("1m", [exact])}))

    def test_opportunity_needs_available_bos_for_structure_and_momentum(self):
        state = StateReport("1h", TREND_UP, TREND_UP, "UP")
        cases = [(event, 0) for event in _unavailable_events()]
        cases.append((_event(confirmation_state="CONFIRMED", confirmed_at_ts=CUTOFF), 10))
        for event, expected in cases:
            with self.subTest(event=event):
                result = evaluate_opportunity({"5m": _report("5m", [event])}, {}, state, {}, {}, {}, {})
                components = result["components"]
                self.assertEqual((components["ltf_structure"], components["momentum"]), (expected, expected))


class Stage8ClosedCandleTests(unittest.TestCase):
    def test_realized_bos_becomes_state_evidence_at_its_close(self):
        frame = make_ohlcv(n=150, seed=1)
        event = analyze_structure(frame, "1h").events_of("BOS")[0]
        close = event["confirmed_at_ts"]
        for asof, available in ((close - 1, False), (close, True)):
            with self.subTest(asof=asof):
                context = MTFContext("BTC/USDT", asof, "", {"1h": closed_frame(frame, "1h", asof)})
                with patch("analysis.stage8.build_context", return_value=context):
                    result = run_analysis("unused")
                report = result.structures["1h"]
                self.assertEqual(report.closed_through_ms, context.closed_through_ms("1h"))
                evidence = candidate_state(report, "1h")["event_ids"]
                self.assertEqual(event["event_id"] in evidence, available)
                self.assertEqual(event["event_id"] in result.state.supporting_event_ids, available)

    def test_confirmation_cap_stops_at_last_closed_bar_even_when_asof_is_later(self):
        frame = make_ohlcv(n=20)
        last_open = int(frame["timestamp"].iloc[-1])
        close = last_open + timeframe_ms("1h")
        report = analyze_structure(frame, "1h", asof_ms=close + 1000)
        legacy = analyze_structure(frame, "1h")
        self.assertEqual(report.closed_through_ms, close)
        exact = _event(ts=last_open, confirmation_state="CONFIRMED", confirmed_at_ts=close)
        self.assertTrue(confirmed_event_as_of(report, exact))
        self.assertFalse(confirmed_event_as_of(legacy, exact))
        self.assertFalse(confirmed_event_as_of(report, dict(exact, confirmed_at_ts=close + 1)))
        self.assertFalse(confirmed_event_as_of(report, dict(exact, ts=last_open + 1)))
        empty = analyze_structure(frame, "1h", asof_ms=START_MS)
        self.assertEqual(empty.bars, 0)
        self.assertIsNone(empty.closed_through_ms)

    def test_hysteresis_requires_matching_candidates_on_consecutive_closed_candles(self):
        frame = make_ohlcv(n=8)
        step = timeframe_ms("1h")
        last_open = int(frame["timestamp"].iloc[-1])
        close = last_open + step

        def replay(prefix, timeframe, *, asof_ms=None):
            ts = int(prefix["timestamp"].iloc[-1])
            pullback = (
                {"retracement_pct": 50, "ts": ts}
                if match_previous and ts == last_open - step else None
            )
            return StructureReport(
                timeframe, len(prefix), 1.0, [], [], trend={"trend": "UP"},
                pullback=pullback, last_ts=ts, closed_through_ms=ts + step,
            )

        current = StructureReport(
            "1h", len(frame), 1.0, [], [], trend={"trend": "UP"},
            pullback={"retracement_pct": 50, "ts": last_open},
            last_ts=last_open, closed_through_ms=close,
        )
        for bars, match_previous, expected in (
            (frame, True, PULLBACK),
            (frame, False, TREND_UP),
            (frame.drop(frame.index[-2]), True, TREND_UP),
        ):
            with self.subTest(candles=len(bars), match_previous=match_previous):
                context = MTFContext("BTC/USDT", close, "", {"1h": bars})
                with patch("analysis.state.analyze_structure", side_effect=replay):
                    result = evaluate_state(context, {"1h": current}, {})
                self.assertEqual(result.prev_state, TREND_UP)
                self.assertEqual(result.state, expected)
                self.assertEqual(result.cooldown_applied, expected == TREND_UP)


class Stage8RollingCooldownTests(unittest.TestCase):
    def _evaluate(self, *, age=5, event=None, target="UP"):
        frame = make_ohlcv(n=12)
        step = timeframe_ms("1h")
        last_open = int(frame["timestamp"].iloc[-1])
        context = MTFContext("BTC/USDT", last_open + step, "", {"1h": frame})
        first_change = last_open - age * step

        def replay(prefix, timeframe, *, asof_ms=None):
            ts = int(prefix["timestamp"].iloc[-1])
            in_middle_state = first_change - step <= ts < last_open - step
            pullback = (
                {"retracement_pct": 50, "ts": ts}
                if target == "UP" and in_middle_state else None
            )
            range_state = (
                {"width_atr": 1.0, "ts": ts}
                if target == "DOWN" and not in_middle_state else None
            )
            return StructureReport(
                timeframe, len(prefix), 1.0, [], [],
                trend={"trend": "MIXED" if range_state else "UP"},
                pullback=pullback, range=range_state, last_ts=ts, closed_through_ms=asof_ms,
            )

        events = []
        if event is not None:
            ts = first_change if event == "old" else last_open
            confirmation = ts + step
            if event == "later":
                confirmation += 1
            events = [_event(
                ts=ts, direction="BULLISH" if target == "UP" else "BEARISH",
                confirmation_state="PENDING" if event == "pending" else "CONFIRMED",
                confirmed_at_ts=confirmation, event_id="bos",
            )]
        report = StructureReport(
            "1h", len(frame), 1.0, [], [], events, trend={"trend": target},
            last_ts=last_open, closed_through_ms=context.cutoff_ms,
        )
        with patch("analysis.state.analyze_structure", side_effect=replay):
            return evaluate_state(context, {"1h": report}, {})

    def test_second_h1_state_change_holds_at_five_bars_but_releases_at_six(self):
        blocked = self._evaluate(age=5)
        self.assertEqual((blocked.state, blocked.prev_state, blocked.direction), (PULLBACK, PULLBACK, "UP"))
        self.assertTrue(blocked.cooldown_applied)
        self.assertIsNone(blocked.transition)
        self.assertIn("perubahan berulang", blocked.reason[-1])
        released = self._evaluate(age=6)
        self.assertEqual(released.state, TREND_UP)
        self.assertFalse(released.cooldown_applied)

    def test_only_new_asof_structural_evidence_releases_rolling_hold(self):
        for event in ("old", "later", "pending"):
            with self.subTest(event=event):
                blocked = self._evaluate(event=event)
                self.assertEqual(blocked.state, PULLBACK)
                self.assertTrue(blocked.cooldown_applied)
        released = self._evaluate(event="new")
        self.assertEqual(released.state, TREND_UP)
        self.assertFalse(released.cooldown_applied)

    def test_new_evidence_does_not_enable_a_direct_h1_trend_flip(self):
        blocked = self._evaluate(target="DOWN")
        self.assertEqual(blocked.state, TREND_UP)
        self.assertTrue(blocked.cooldown_applied)
        released = self._evaluate(event="new", target="DOWN")
        self.assertEqual(released.state, TRANSITION)
        self.assertEqual(released.transition["event"], "direct_trend_flip_blocked")


if __name__ == "__main__":
    unittest.main()
