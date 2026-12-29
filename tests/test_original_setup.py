import unittest
from unittest.mock import patch

from dashboard.original_setup import read_original_setups


class OriginalSetupTests(unittest.TestCase):
    @patch("dashboard.original_setup.build_intent")
    def test_research_targets_and_single_demo_preview_are_separate(self, build):
        build.side_effect = [
            {
                "symbol": "BTCUSD", "state": "PLAN", "target_price": 50001, "volume": .01,
                "account_login": 987654321, "review": {"direction": "UP"},
                "plan": {"stop_price": "49800", "allocations": [
                    {"label": "TP1", "target": "50001", "lots": "0.01", "net_rr": "1.5"},
                    {"label": "TP2", "target": "50100", "lots": "0.01", "net_rr": "2.0"},
                ]},
            },
            {"symbol": "XAUUSD", "state": "WAIT", "reason": "NO_CANDIDATE"},
        ]
        payload = read_original_setups("/some/MQL5/Files")
        btc, xau = payload["setups"]
        self.assertEqual([leg["label"] for leg in btc["targets"]], ["TP1", "TP2"])
        self.assertEqual(btc["demo_order"], {"target": 50001, "lots": .01})
        self.assertNotIn("987654321", str(payload))
        self.assertEqual(xau["targets"], [])
        self.assertIsNone(xau["demo_order"])

    @patch("dashboard.original_setup.build_intent", side_effect=ValueError("private account details"))
    def test_unavailable_without_leaking_detail(self, _build):
        payload = read_original_setups("/some/MQL5/Files")
        self.assertEqual([row["state"] for row in payload["setups"]], ["UNAVAILABLE"] * 2)
        self.assertNotIn("private account details", str(payload))
