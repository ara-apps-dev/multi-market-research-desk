import unittest

from dashboard.scalp_replay import MAX_HOLD_BARS, _exit_on_bar, replay


PLAN = {"sign": 1, "entry": 100, "sl": 95, "tp": 110, "be": 101,
        "be_trigger": 107, "cost": 1, "value_at_min_lot": 1}


def _bar(low, high, opening=100, close=100, epoch=0):
    return {"open": opening, "high": high, "low": low, "close": close,
            "open_epoch": epoch, "spread_points": 1}


class ScalpReplayTests(unittest.TestCase):
    def test_same_candle_sl_and_tp_prefers_stop_and_respects_gap(self):
        result, _ = _exit_on_bar(PLAN, _bar(90, 112, opening=94), 1, False)
        self.assertEqual(result, ("SL", 94))

    def test_break_even_starts_next_candle(self):
        result, active = _exit_on_bar(PLAN, _bar(99, 108), 1, False)
        self.assertIsNone(result)
        self.assertTrue(active)
        result, _ = _exit_on_bar(PLAN, _bar(100, 105, opening=103), 2, active)
        self.assertEqual(result, ("BE", 101))

    def test_time_limit(self):
        self.assertEqual(_exit_on_bar(PLAN, _bar(99, 104, close=103), MAX_HOLD_BARS, True)[0],
                         ("BE", 100))
        self.assertEqual(_exit_on_bar(PLAN, _bar(102, 104, opening=103, close=103), MAX_HOLD_BARS, True)[0],
                         ("TIME", 103))

    def test_next_open_and_daily_loss_cap(self):
        quote = {"state": "OBSERVED_REVIEW_REQUIRED", "account_mode": "DEMO", "point": .1}
        profile = {"daily_loss_limit_usd": 5, "commission_verified": True}
        signal = {"state": "PATTERN", "direction": "LONG", "market_context": "REVERSAL"}
        entries = []

        def build(*args, reference_bid):
            entries.append(reference_bid)
            return {"state": "CANDIDATE", "plan": PLAN}

        result = replay([_bar(98, 103), _bar(94, 103, opening=102, epoch=60),
                         _bar(94, 104, opening=101, epoch=120)],
                        {60: signal, 120: signal}, quote, profile, build)
        self.assertEqual(entries, [102])
        self.assertEqual((result["entries"], result["SL"], result["net_usd"]), (1, 1, -6))
        self.assertEqual((result["closed"], result["max_drawdown_usd"], result["profit_factor"]), (1, 6, 0))
        self.assertEqual(result["by_context"]["REVERSAL"], {"entries": 1, "closed": 1, "net_usd": -6})

    def test_stress_doubles_closed_bar_spread(self):
        quote = {"state": "OBSERVED_REVIEW_REQUIRED", "account_mode": "DEMO", "point": .25}
        profile = {"daily_loss_limit_usd": 5, "commission_verified": True}

        def build(signal, historical_quote, profile, reference_bid):
            self.assertAlmostEqual(historical_quote["ask"] - historical_quote["bid"], .5)
            return {"state": "FILTERED"}

        result = replay([_bar(95, 104), _bar(95, 107, epoch=60)],
                        {60: {"state": "PATTERN", "direction": "LONG"}},
                        quote, profile, build, spread_multiplier=2)
        self.assertEqual(result["entries"], 0)
