import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import pandas as pd

from analysis.aoi import AOIReport
from analysis.confluence import compare_zones
from analysis.entry_review import review_entry
from analysis.mtf import MTFContext
from analysis.structure import StructureReport

MINUTE = 60_000
BASE = 1_800_000_000_000


def bar(minute, close=101):
    return {"timestamp": BASE + minute * MINUTE, "low": 99, "high": 103, "close": close}


def event(tf, kind, minute, confirmation, state="CONFIRMED", direction="BULLISH"):
    return {
        "timeframe": tf, "event": kind, "ts": BASE + minute * MINUTE,
        "confirmed_at_ts": BASE + confirmation * MINUTE, "confirmation_state": state,
        "event_id": f"{tf}-{minute}-{kind}", "direction": direction, "level": 101,
    }


class Stage9EntryTests(unittest.TestCase):
    def setUp(self):
        self.frames = {
            "1h": pd.DataFrame([bar(-60)]),
            "15m": pd.DataFrame([bar(-15), bar(0)]),
            "5m": pd.DataFrame([bar(0), bar(5), bar(10), bar(15)]),
            "1m": pd.DataFrame([bar(i) for i in range(5, 8)]),
        }
        self.m5_events = [event("5m", "RETEST", 0, 5)]
        self.m1_events = [event("1m", "CHoCH", 6, 7)]
        self.opportunity = {"direction": "UP", "status": "WAIT", "targets": [110], "score": 70}
        self.zone = {
            "id": "primary", "timeframe": "5m", "type": "DEMAND", "created_at": BASE,
            "bias": "BULLISH", "lower": 100, "upper": 102, "strength_score": 80,
            "status": "FRESH", "invalidation": {"price": 98, "type": "close_below"},
        }
        self.aois = {"5m": AOIReport("5m", 3, [self.zone])}

    def review(self, minute=8):
        cutoff = BASE + minute * MINUTE
        steps = {"1h": 60, "15m": 15, "5m": 5, "1m": 1}
        frames = {
            tf: frame[frame.timestamp + steps[tf] * MINUTE <= cutoff]
            for tf, frame in self.frames.items()
        }
        context = MTFContext("BTC/USDT", cutoff, "synthetic", frames)
        structures = {
            tf: StructureReport(tf, len(frames[tf]), 1, [], [], events=events,
                                last_ts=context.last_ts(tf), closed_through_ms=context.closed_through_ms(tf))
            for tf, events in (("5m", self.m5_events), ("1m", self.m1_events))
        }
        return review_entry(context, structures, self.aois, self.opportunity, compare_zones(self.aois))

    def test_candidate_and_stable_identity_across_refreshes(self):
        first = self.review()
        self.assertEqual(first["decision"], "CANDIDATE")
        self.assertEqual(first["trigger"]["type"], "CHoCH")
        self.assertEqual(first["quality"]["worst_edge_rr_before_costs"], 2)
        self.frames["1m"] = pd.DataFrame([bar(i) for i in range(5, 9)])
        self.assertEqual(first["candidate_id"], self.review(9)["candidate_id"])
        self.assertFalse(first["open_trade_command"])

    def test_pending_future_and_early_triggers_do_not_qualify(self):
        self.m1_events = [event("1m", "BOS", 6, 7, "PENDING"),
                          event("1m", "BOS", 7, 9), event("1m", "BOS", 4, 5)]
        self.assertEqual(self.review()["reason_codes"], ["M1_CONFIRMATION_REQUIRED"])

    def test_requires_m5_price_touch_and_confirmation(self):
        self.frames["5m"].loc[0, ["low", "high"]] = [103, 104]
        self.assertEqual(self.review()["reason_codes"], ["M5_CONFIRMATION_REQUIRED"])

    def test_gap_and_historical_invalidation(self):
        self.frames["1m"] = pd.DataFrame([bar(5, 97), bar(6), bar(7)])
        self.assertEqual(self.review()["reason_codes"], ["INVALIDATION_BREACHED"])
        self.frames["1m"] = pd.DataFrame([bar(5), bar(7)])
        self.assertEqual(self.review()["reason_codes"], ["M1_EVIDENCE_GAP"])

    def test_higher_frame_overlap_conflict_and_one_vote_per_frame(self):
        self.aois["1h"] = AOIReport("1h", 3, [
            dict(self.zone, id="a", timeframe="1h"), dict(self.zone, id="b", timeframe="1h")
        ])
        self.assertEqual(self.review()["confluence"]["net_frame_score"], 1)
        self.aois["1h"].zones[1]["bias"] = "BEARISH"
        self.assertEqual(self.review()["reason_codes"], ["M5_ZONE_CONFLICTS_WITH_HIGHER_TIMEFRAME"])

    def test_expiry_and_stale_trigger_boundaries(self):
        self.frames["1m"] = pd.DataFrame([bar(i) for i in range(5, 20)])
        self.assertEqual(self.review(10)["reason_codes"], ["M1_TRIGGER_STALE"])
        self.assertEqual(self.review(20)["reason_codes"], ["SETUP_EXPIRED"])

    def test_skip_bad_geometry_and_wait_outside_entry(self):
        self.opportunity["targets"] = [103]
        self.assertEqual(self.review()["reason_codes"], ["ENTRY_ZONE_RR_BELOW_MINIMUM"])
        self.opportunity["targets"] = [110]
        self.frames["1m"] = pd.DataFrame([bar(5), bar(6), bar(7, 104)])
        self.assertEqual(self.review()["reason_codes"], ["PRICE_OUTSIDE_ENTRY_ZONE"])

    def test_missing_frame_and_stage8_veto(self):
        self.opportunity["status"] = "NO_TRADE"
        self.assertEqual(self.review()["reason_codes"], ["STAGE8_NO_TRADE"])
        del self.frames["15m"]
        self.assertEqual(self.review()["reason_codes"], ["MISSING_OR_STALE_DATA"])

    def test_short_candidate_requires_bearish_evidence(self):
        self.zone.update(bias="BEARISH", type="SUPPLY",
                         invalidation={"price": 104, "type": "close_above"})
        self.opportunity.update(direction="DOWN", targets=[92])
        self.m5_events = [event("5m", "RETEST", 0, 5, direction="BEARISH")]
        self.assertEqual(self.review()["reason_codes"], ["M1_CONFIRMATION_REQUIRED"])
        self.m1_events = [event("1m", "BOS", 6, 7, direction="BEARISH")]
        self.assertEqual(self.review()["decision"], "CANDIDATE")
        self.frames["1m"] = pd.DataFrame([bar(5, 104), bar(6), bar(7)])
        self.assertEqual(self.review()["reason_codes"], ["INVALIDATION_BREACHED"])

    def test_existing_export_contains_read_only_entry_contract(self):
        from analysis.stage8 import export_artifacts, run_analysis
        from tests.test_stage8_analysis import _write_forward

        with TemporaryDirectory() as tmp:
            data = Path(tmp) / "synthetic"
            _write_forward(data, bars=80)
            result = run_analysis(data, generated_at="2026-12-27T00:00:00+00:00")
            files = export_artifacts(result, Path(tmp) / "out", svg_timeframes=())
            report = json.loads(Path(files["diagnostic_json"]).read_text())
            review = report["entry_review"]
            self.assertEqual(review["schema_version"], "stage9-entry-review-1.0")
            self.assertEqual(review["asof_utc"], report["asof_utc"])
            self.assertIn(review["decision"], {"SKIP", "WAIT", "CANDIDATE"})
            self.assertTrue(review["reason_codes"])
            self.assertIs(review["open_trade_command"], False)
            self.assertIs(report["safety"]["orders_emitted"], False)
