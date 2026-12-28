"""Tes Stage 8 Track A: struktur, state, opportunity, warning, dan keamanan.

Hanya riset/analisis. Tidak ada order, tidak ada klaim profit.
"""

from __future__ import annotations

import json
import re
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np

from analysis.aoi import AOIReport
from analysis.mtf import MTF_TIMEFRAMES, TF_MS
from analysis.opportunity import ALL_STATUSES
from analysis.stage8 import build_diagnostic, run_analysis
from analysis.state import ALL_STATES, DIRECTION, TREND_STATES, candidate_state
from analysis.structure import analyze_structure
from analysis.warnings import WARNING_CODES
from market_data.storage import save_ohlcv
from forward.manifest import partition_path
from tests.helpers import START_MS, make_ohlcv

ROOT = Path(__file__).resolve().parents[1]
MQ5_PATH = ROOT / "mt5" / "Stage8MTFVisualizer.mq5"
BARS = 300
FIXED_GENERATED_AT = "2026-12-18T00:00:00+00:00"


def _write_forward(data_dir: Path, bars: int = BARS) -> None:
    """Tulis partisi forward sintetis untuk 4 timeframe (timestamp di-rescale)."""
    for idx, tf in enumerate(MTF_TIMEFRAMES):
        df = make_ohlcv(n=bars, seed=7 + idx)
        df["timestamp"] = START_MS + np.arange(bars, dtype="int64") * TF_MS[tf]
        save_ohlcv(df, partition_path(data_dir, "BTC/USDT", tf, START_MS))


class Stage8StructureTests(unittest.TestCase):
    def test_structure_events_are_not_confirmed_before_they_occur(self) -> None:
        df = make_ohlcv(n=300, seed=11)
        report = analyze_structure(df, "1h")
        for event in report.events:
            confirmed = event.get("confirmed_at_ts")
            if confirmed is not None:
                self.assertGreaterEqual(int(confirmed), int(event["ts"]))

    def test_structure_rejects_unsupported_timeframe(self) -> None:
        with self.assertRaises(ValueError):
            analyze_structure(make_ohlcv(n=50), "4h")

    def test_candidate_state_returns_known_state(self) -> None:
        report = analyze_structure(make_ohlcv(n=300, seed=3), "1h")
        cand = candidate_state(report, "1h")
        self.assertIn(cand["state"], ALL_STATES)
        self.assertIn(cand["direction"], {"UP", "DOWN", "NEUTRAL"})


class Stage8AOIPredicateTests(unittest.TestCase):
    """Kunci perilaku predikat nearest() yang diterima (lihat development_state.md)."""

    @staticmethod
    def _zone(
        bias: str, lower: float, upper: float, status: str = "FRESH"
    ) -> dict[str, object]:
        return {"bias": bias, "lower": lower, "upper": upper, "status": status}

    def test_bullish_zone_must_lie_at_or_below_price(self) -> None:
        report = AOIReport(
            timeframe="15m",
            atr=10.0,
            zones=[
                self._zone("BULLISH", 100.0, 110.0),
                self._zone("BULLISH", 125.0, 135.0),
            ],
        )
        zone = report.nearest(120.0, "BULLISH")
        self.assertIsNotNone(zone)
        self.assertEqual(zone["lower"], 100.0)

    def test_bearish_zone_must_lie_at_or_above_price(self) -> None:
        report = AOIReport(
            timeframe="15m",
            atr=10.0,
            zones=[
                self._zone("BEARISH", 70.0, 80.0),
                self._zone("BEARISH", 90.0, 100.0),
            ],
        )
        zone = report.nearest(85.0, "BEARISH")
        self.assertIsNotNone(zone)
        self.assertEqual(zone["upper"], 100.0)

    def test_invalidated_zone_is_never_nearest(self) -> None:
        report = AOIReport(
            timeframe="15m",
            atr=10.0,
            zones=[self._zone("BULLISH", 100.0, 110.0, status="INVALIDATED")],
        )
        self.assertIsNone(report.nearest(120.0, "BULLISH"))


class Stage8PipelineTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = TemporaryDirectory()
        cls.data_dir = Path(cls._tmp.name)
        _write_forward(cls.data_dir)
        cls.result = run_analysis(
            cls.data_dir, "BTC/USDT", generated_at=FIXED_GENERATED_AT
        )

    @classmethod
    def tearDownClass(cls) -> None:
        cls._tmp.cleanup()

    def test_state_is_known_and_summary_complete(self) -> None:
        self.assertIn(self.result.state.state, ALL_STATES)
        summary = self.result.state.summary()
        for key in ("state", "prev_state", "direction", "cooldown_applied", "bias"):
            self.assertIn(key, summary)

    def test_state_hysteresis_invariants(self) -> None:
        report = self.result.state
        if report.cooldown_applied:
            self.assertEqual(report.state, report.prev_state)
        if report.transition is not None:
            self.assertEqual(report.state, "TRANSITION")
        if report.prev_state in TREND_STATES and report.state in TREND_STATES:
            self.assertEqual(DIRECTION[report.state], DIRECTION[report.prev_state])

    def test_opportunity_never_requests_trade(self) -> None:
        opp = self.result.opportunity
        self.assertIs(opp["open_trade_command"], False)
        self.assertIn(opp["status"], ALL_STATUSES)
        self.assertGreaterEqual(opp["score"], 0)
        self.assertLessEqual(opp["score"], 100)

    def test_warning_codes_known_and_penalty_matches_impacts(self) -> None:
        warnings = self.result.warnings
        for item in warnings["warnings"]:
            self.assertIn(item["code"], WARNING_CODES)
            self.assertLessEqual(item["score_impact"], 0)
        self.assertEqual(
            warnings["score_penalty"],
            sum(int(item["score_impact"]) for item in warnings["warnings"]),
        )

    def test_diagnostic_safety_flags(self) -> None:
        safety = build_diagnostic(self.result)["safety"]
        self.assertEqual(safety["live_trading"], "DISABLED")
        self.assertEqual(safety["paper_trading"], "DISABLED")
        self.assertEqual(safety["ml"], "DISABLED")
        self.assertIs(safety["orders_emitted"], False)
        self.assertIs(safety["claims_profitability"], False)
        self.assertIs(safety["claims_predictive_accuracy"], False)

    def test_pipeline_is_deterministic(self) -> None:
        again = run_analysis(self.data_dir, "BTC/USDT", generated_at=FIXED_GENERATED_AT)
        self.assertEqual(
            json.dumps(self.result.snapshot, sort_keys=True, default=str),
            json.dumps(again.snapshot, sort_keys=True, default=str),
        )


class Stage8MT5SafetyTests(unittest.TestCase):
    def test_mql5_indicator_contains_no_order_calls(self) -> None:
        source = MQ5_PATH.read_text(encoding="utf-8", errors="replace")
        code = re.sub(r"/\*.*?\*/", "", source, flags=re.DOTALL)
        code = re.sub(r"//[^\n]*", "", code)
        self.assertIsNone(re.search(r"\bOrder(Send|SendAsync)\s*\(", code))
        self.assertIsNone(re.search(r"\bCTrade\b", code))
        self.assertIsNone(re.search(r"Trade\\Trade\.mqh", code))
        self.assertIn("#property indicator_chart_window", code)


if __name__ == "__main__":
    unittest.main()
