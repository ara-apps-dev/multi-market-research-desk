"""HTF/LTF direction, confirmation and conflict through the Stage 8 pipeline."""

import unittest
from unittest.mock import patch

from analysis.aoi import AOIReport
from analysis.mtf import MTFContext, iso_utc, timeframe_ms
from analysis.opportunity import CONTINUATION, NO_TRADE, WAIT, evaluate_opportunity
from analysis.stage8 import run_analysis
from analysis.state import TRANSITION, TREND_DOWN, TREND_UP, UNCERTAIN, StateReport
from analysis.structure import StructureReport
from analysis.transition import analyze_transition
from analysis.warnings import TF_CONFLICT, evaluate_warnings
from tests.helpers import START_MS, make_ohlcv

CUTOFF = START_MS + 3_600_000
CONTINUATION_UP = {"available": True, "direction": "UP"}
REVERSAL_DOWN = {"available": True, "direction": "DOWN", "tier": 4}


def _event(timeframe, kind="BOS", direction="BULLISH"):
    timestamp = CUTOFF - timeframe_ms(timeframe)
    return {
        "event": kind, "ts": timestamp, "ts_utc": iso_utc(timestamp), "timeframe": timeframe,
        "event_id": f"{timeframe}:{kind}", "price": 100.0, "direction": direction,
        "confirmation_state": "CONFIRMED", "confirmed_at_ts": CUTOFF,
        "invalidation_price": None, "level": 100.0,
    }


def _report(timeframe, *events):
    return StructureReport(
        timeframe, 1, 1.0, [], [], list(events), bias="BULLISH", last_price=100.0,
        last_ts=CUTOFF - timeframe_ms(timeframe), closed_through_ms=CUTOFF,
    )


def _zone_report(timeframe):
    zones = []
    if timeframe == "15m":
        zones.append({
            "id": "demand-15m", "timeframe": timeframe, "type": "DEMAND", "bias": "BULLISH",
            "lower": 98.0, "upper": 100.0, "mid": 99.0, "strength_score": 100,
            "status": "FRESH", "touch_count": 0, "display_timeframe": "M15",
            "invalidation": {"price": 97.0},
        })
    return AOIReport(timeframe, 1.0, zones)


class Stage8MTFIntegrationTests(unittest.TestCase):
    def test_pipeline_with_only_m1_exports_partial_no_trade(self):
        frame = make_ohlcv(n=48)
        step = timeframe_ms("1m")
        frame["timestamp"] = START_MS + frame.index * step
        context = MTFContext("BTC/USDT", START_MS + len(frame) * step, "", {"1m": frame})
        with patch("analysis.stage8.build_context", return_value=context):
            result = run_analysis("unused", generated_at=iso_utc(context.cutoff_ms))
        self.assertEqual(result.snapshot["data_status"], "PARTIAL")
        self.assertTrue(result.snapshot["staleness"]["1h"]["stale"])
        self.assertIsNone(result.opportunity["direction"])
        self.assertEqual(result.opportunity["status"], NO_TRADE)
        self.assertFalse(result.opportunity["open_trade_command"])

    def test_h1_to_m5_conflict_uses_emitted_h1_context_even_without_m15_bias(self):
        state = StateReport("1h", TREND_UP, TREND_UP, "UP", bias={"1h": "DOWN", "5m": "DOWN"})
        result = evaluate_warnings({}, {}, state, direction="UP", rr=None, zone=None)
        self.assertTrue(result["htf_ltf_conflict"])
        self.assertIn(TF_CONFLICT, result["codes"])

    def test_m1_alone_cannot_provide_the_direction_or_hard_conflict(self):
        structures = {"1m": _report("1m", _event("1m"))}
        state = StateReport("1h", UNCERTAIN, UNCERTAIN, "NEUTRAL", bias={"1m": "UP"})
        result = evaluate_opportunity(structures, {}, state, CONTINUATION_UP, {}, {}, {})
        self.assertIsNone(result["direction"])
        self.assertEqual(result["status"], NO_TRADE)
        m1_state = StateReport("1m", TREND_UP, TREND_UP, "UP")
        result = evaluate_opportunity(structures, {}, m1_state, CONTINUATION_UP, {}, {}, {})
        self.assertEqual(result["status"], NO_TRADE)
        trend = StateReport("1h", TREND_DOWN, TREND_DOWN, "DOWN", bias={"1h": "DOWN", "1m": "UP"})
        warnings = evaluate_warnings(structures, {}, trend, direction="DOWN", rr=None, zone=None)
        self.assertFalse(warnings["htf_ltf_conflict"])

    def test_opposite_reversal_needs_a_confirmed_transition_to_the_same_direction(self):
        state = StateReport("1h", TREND_UP, TREND_UP, "UP")
        structures = {"1h": _report("1h")}
        pending = evaluate_opportunity(structures, {}, state, {}, REVERSAL_DOWN, {}, {})
        self.assertEqual(pending["direction"], "UP")
        self.assertTrue(any("transisi H1" in reason for reason in pending["reasons_against"]))
        awaiting = StateReport("1h", TRANSITION, TREND_UP, "NEUTRAL", transition={"to": TREND_DOWN})
        confirmed = {"detected": True, "from_state": TREND_UP, "to_state": TRANSITION,
                     "confirmation_state": "CONFIRMED"}
        for evidence, expected in ((confirmed, "DOWN"), (dict(confirmed, to_state=TREND_UP), "UP")):
            with self.subTest(evidence=evidence):
                result = evaluate_opportunity(structures, {}, awaiting, {}, REVERSAL_DOWN, evidence, {})
                self.assertEqual(result["direction"], expected)

    def test_explicit_transition_checks_h1_evidence_in_the_proposed_direction(self):
        state = StateReport("1h", TRANSITION, TREND_UP, "NEUTRAL", transition={"to": TREND_DOWN})
        for direction, expected in (("BEARISH", "CONFIRMED"), ("BULLISH", "PENDING")):
            with self.subTest(direction=direction):
                h1 = _report("1h", _event("1h", "LIQUIDITY_SWEEP", direction), _event("1h", "CHoCH", direction))
                result = analyze_transition({"1h": h1}, {}, state)
                self.assertEqual(result["to_state"], TRANSITION)
                self.assertEqual(result["confirmation_state"], expected)

    def test_pipeline_caps_high_score_under_conflict_and_exports_the_reason(self):
        for bias_m5, expected_status in (("DOWN", WAIT), ("UP", CONTINUATION)):
            with self.subTest(bias_m5=bias_m5):
                frames = {}
                for tf in ("1h", "15m", "5m", "1m"):
                    frame = make_ohlcv(n=1)
                    frame["timestamp"] = [CUTOFF - timeframe_ms(tf)]
                    frames[tf] = frame
                context = MTFContext("BTC/USDT", CUTOFF, "", frames)
                state = StateReport(
                    "1h", TREND_UP, TREND_UP, "UP", bias={"1h": "UP", "15m": "UP", "5m": bias_m5}
                )

                def structure(_frame, tf, **_kwargs):
                    return _report(tf, _event(tf)) if tf in ("15m", "5m") else _report(tf)

                with (
                    patch("analysis.stage8.build_context", return_value=context),
                    patch("analysis.stage8.analyze_structure", side_effect=structure),
                    patch("analysis.stage8.generate_aois", side_effect=lambda _, report: _zone_report(report.timeframe)),
                    patch("analysis.stage8.evaluate_state", return_value=state),
                    patch("analysis.stage8.analyze_continuation", return_value=CONTINUATION_UP),
                ):
                    result = run_analysis("unused", generated_at=iso_utc(CUTOFF))
                self.assertGreaterEqual(result.opportunity["score"], 80)
                self.assertEqual(result.opportunity["status"], expected_status)
                self.assertFalse(result.opportunity["open_trade_command"])
                self.assertEqual(result.snapshot["opportunity"], result.opportunity)
                self.assertEqual(result.snapshot["warnings"]["htf_ltf_conflict"], bias_m5 == "DOWN")
                if bias_m5 == "DOWN":
                    self.assertTrue(any("konflik" in reason for reason in result.opportunity["reasons_against"]))


if __name__ == "__main__":
    unittest.main()
