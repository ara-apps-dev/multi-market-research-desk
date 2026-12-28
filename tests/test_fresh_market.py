import io
import unittest
from contextlib import redirect_stderr
from unittest.mock import patch

from analysis.fresh_market import FreshMarket, MarketDataUnavailable
from analysis.mtf import MTF_TIMEFRAMES, timeframe_ms
from analysis.research_cli import main

MINUTE = 60_000
CUTOFF = 1_800_000_000_000
NOW = (CUTOFF + 6_000) * 1_000_000


def payload(step, *, newest=CUTOFF, count=125):
    opening = newest // step * step
    rows = [
        [stamp // 1000, "100", "103", "99", "101", "101", "1", 1]
        for stamp in range(opening - count * step, opening + step, step)
    ]
    return {"error": [], "result": {"XBTUSDT": rows, "last": rows[-2][0]}}


class FreshMarketTests(unittest.TestCase):
    @patch("analysis.fresh_market.time.sleep")
    @patch("analysis.fresh_market.time.time_ns", return_value=NOW)
    @patch("analysis.fresh_market._download", side_effect=lambda pair, interval, since: payload(interval * MINUTE))
    def test_common_cutoff_excludes_open_bar_and_caches_same_minute(self, download, clock, _sleep):
        feed = FreshMarket()
        result = feed.context("BTC/USDT")
        self.assertIs(feed.context("BTC/USDT"), result)
        self.assertEqual(download.call_count, 4)
        self.assertEqual(result.cutoff_ms, CUTOFF)
        self.assertFalse(result.is_partial())
        for tf in MTF_TIMEFRAMES:
            with self.subTest(tf=tf):
                self.assertEqual(len(result.frames[tf]), 125)
                self.assertLess(result.last_ts(tf), CUTOFF)
                self.assertEqual(result.closed_through_ms(tf), CUTOFF)
        clock.return_value += MINUTE * 1_000_000
        with self.assertRaisesRegex(MarketDataUnavailable, "terbaru belum tersedia"):
            feed.context("BTC/USDT")

    @patch("analysis.fresh_market.time.time_ns", return_value=NOW)
    @patch("analysis.fresh_market._download")
    def test_gap_duplicate_and_invalid_value_fail_closed(self, download, _clock):
        for scenario in ("gap", "duplicate", "price"):
            with self.subTest(scenario=scenario):
                reply = payload(60 * MINUTE)
                rows = reply["result"]["XBTUSDT"]
                if scenario == "gap":
                    del rows[2]
                elif scenario == "duplicate":
                    rows.insert(2, rows[1][:])
                else:
                    rows[3][1] = "0"
                download.return_value = reply
                with self.assertRaises(MarketDataUnavailable):
                    FreshMarket().context("BTC/USDT")

    @patch("analysis.fresh_market._download", side_effect=OSError("offline"))
    @patch("analysis.research_cli.run_analysis")
    @patch("analysis.research_cli.LocalOllama.select_topics")
    def test_cli_skips_without_using_historical_data_or_model_on_fetch_error(
        self, model, history, _download
    ):
        error = io.StringIO()
        with redirect_stderr(error):
            code = main(["--fresh", "ask", "--model", "qwen3:4b", "Apa zona entry?"])
        self.assertEqual(code, 1)
        self.assertIn("SKIP: data terbaru tidak tersedia", error.getvalue())
        self.assertIn("Eksekusi order: OFF", error.getvalue())
        history.assert_not_called()
        model.assert_not_called()
