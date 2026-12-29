import unittest

from dashboard.scalp_research import _strong_close, evaluate_scalp

CUTOFF = 1_800_000_000


def _bars(period, values):
    return [
        {"symbol": "BTCUSD", "source": "MT5_BROKER", "timeframe": {60: "M1", 300: "M5", 900: "M15", 3600: "H1"}[period],
         "open_epoch": CUTOFF - period * (len(values) - i),
         "open": opening, "high": high, "low": low, "close": close}
        for i, (opening, high, low, close) in enumerate(values)
    ]


def _history():
    return {
        "H1": _bars(3600, [(p - 1, p + 2, p - 2, p) for p in range(92, 100)]),
        "M15": _bars(900, [(p - 1, p + 2, p - 2, p) for p in range(92, 100)]),
        "M5": _bars(300, [(100, 130, 90, 102)] * 3 + [(108, 110, 99, 101)] * 3),
        "M1": _bars(60, [(100, 102, 98, 101)] * 5 + [(101, 104, 100, 103)]),
    }


class ScalpResearchTests(unittest.TestCase):
    def setUp(self):
        self.quote = {
            "state": "OBSERVED_REVIEW_REQUIRED", "account_mode": "DEMO", "age_seconds": 2,
            "bid": 103, "ask": 103.3, "tick_size": .01, "tick_value": .01, "volume_min": .01,
            "risk_budget": 1, "estimated_min_lot_margin": .9, "free_margin": 10,
            "stops_level": 5, "point": .01,
        }
        self.profile = {"commission_verified": True, "commission_per_lot_round_trip": 0,
                        "round_trip_slippage_spreads_assumed": 1}

    def test_confirmed_pullback_is_research_candidate(self):
        r = evaluate_scalp(_history(), self.quote, self.profile, CUTOFF)
        self.assertEqual((r["state"], r["direction"], r["execution"]), ("CANDIDATE", "LONG", "OFF"))
        self.assertEqual(r["patterns_60"], 1)
        self.assertGreater(r["net_rr"], 1.25)

    def test_short_is_symmetric(self):
        history = _history()
        for rows in history.values():
            for row in rows:
                row.update(open=200 - row["open"], high=200 - row["low"], low=200 - row["high"],
                           close=200 - row["close"])
        result = evaluate_scalp(history, self.quote | {"bid": 97, "ask": 97.3}, self.profile, CUTOFF)
        self.assertEqual((result["state"], result["direction"]), ("CANDIDATE", "SHORT"))

    def test_high_cost_or_minimum_lot_rejects_pattern(self):
        for changes in ({"ask": 118}, {"risk_budget": .001}):
            result = evaluate_scalp(_history(), self.quote | changes, self.profile, CUTOFF)
            self.assertEqual((result["state"], result["patterns_60"]), ("FILTERED", 1))

    def test_partial_and_gapped_candles_do_not_trigger(self):
        self.assertEqual(evaluate_scalp(_history(), self.quote, self.profile, CUTOFF - 1)["state"], "DATA_WAIT")
        history = _history()
        del history["M1"][-2]
        self.assertEqual(evaluate_scalp(history, self.quote, self.profile, CUTOFF)["state"], "DATA_WAIT")

    def test_m1_sweep_reclaim_can_qualify_with_aligned_h1(self):
        history = _history()
        history["M1"][-1].update(open=99, high=102, low=97, close=101.5)
        result = evaluate_scalp(history, self.quote, self.profile, CUTOFF)
        self.assertEqual((result["state"], result["m1_trigger"]), ("CANDIDATE", "SWEEP_RECLAIM"))
        self.assertEqual(result["daily"]["observed_minutes"], 1)
        self.assertEqual(result["daily"]["window_minutes"], 1440)
        self.assertEqual(result["daily"]["distinct_setups"], 1)

    def test_same_m5_setup_counts_once_over_multiple_m1_breakouts(self):
        history = _history()
        history["M1"] += _bars(60, [(103, 107, 101, 106), (106, 110, 102, 109)])
        history["M1"][-2]["open_epoch"] = CUTOFF
        history["M1"][-1]["open_epoch"] = CUTOFF + 60
        result = evaluate_scalp(history, self.quote, self.profile, CUTOFF + 120)
        self.assertEqual(result["patterns_60"], 3)
        self.assertEqual(result["daily"]["distinct_setups"], 1)

    def test_strong_close_requires_body_and_direction(self):
        long = {"open": 101, "high": 109, "low": 100, "close": 108}
        short = {"open": 108, "high": 109, "low": 100, "close": 101}
        wick = {"open": 108, "high": 109, "low": 100, "close": 108.5}
        self.assertTrue(_strong_close(long, "LONG"))
        self.assertTrue(_strong_close(short, "SHORT"))
        self.assertFalse(_strong_close(long, "SHORT"))
        self.assertFalse(_strong_close(wick, "LONG"))

    def test_h1_classifies_continuation_reversal_and_transition(self):
        history = _history()
        history["H1"] = _bars(3600, [(p - 1, p + 2, p - 2, p) for p in range(92, 100)])
        unfinished = dict(history["H1"][-1], open_epoch=CUTOFF, close=1)
        history["H1"].append(unfinished)
        result = evaluate_scalp(history, self.quote, self.profile, CUTOFF)
        self.assertEqual((result["state"], result["h1_bias"], result["market_context"]),
                         ("CANDIDATE", "LONG", "CONTINUATION"))

        history["H1"] = _bars(3600, [(p + 1, p + 2, p - 2, p) for p in range(100, 92, -1)])
        result = evaluate_scalp(history, self.quote, self.profile, CUTOFF)
        self.assertEqual((result["state"], result["h1_bias"], result["market_context"]),
                         ("FILTERED", "SHORT", "TRANSITION"))
        history["M15"][-1].update(close=101, high=102)
        result = evaluate_scalp(history, self.quote, self.profile, CUTOFF)
        self.assertEqual((result["state"], result["market_context"]), ("FILTERED", "REVERSAL"))

    def test_missing_closed_h1_filters_selective_candidate(self):
        history = _history()
        history["H1"] = _bars(3600, [(p - 1, p + 2, p - 2, p) for p in range(92, 100)])[:-1]
        result = evaluate_scalp(history, self.quote, self.profile, CUTOFF)
        self.assertEqual((result["state"], result["market_context"]), ("FILTERED", "UNAVAILABLE"))

    def test_weak_m1_breakout_is_observed_but_filtered(self):
        history = _history()
        history["M1"][-1].update(open=102.8, close=103)
        result = evaluate_scalp(history, self.quote, self.profile, CUTOFF)
        self.assertEqual((result["state"], result["patterns_60"], result["execution"]), ("FILTERED", 1, "OFF"))
        self.assertNotIn("goal_min", result["daily"])
        self.assertNotIn("plan", result)

    def test_stale_or_unverified_cost_is_not_candidate(self):
        for quote, profile in ((self.quote | {"age_seconds": 21}, self.profile),
                               (self.quote, self.profile | {"commission_verified": False})):
            self.assertEqual(evaluate_scalp(_history(), quote, profile, CUTOFF)["state"], "COST_WAIT")


if __name__ == "__main__":
    unittest.main()
