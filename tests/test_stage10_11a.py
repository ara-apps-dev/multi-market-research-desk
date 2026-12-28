import json
from datetime import datetime, timezone
from decimal import Decimal
from tempfile import TemporaryDirectory
from threading import Thread
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from contextlib import redirect_stdout
from io import StringIO
import unittest

from analysis.local_qwen import LocalOllama, render_answer
from analysis.research_cli import main
from analysis.trade_plan import PlanningInputs, build_trade_plan, structural_targets
from analysis.aoi import AOIReport
from types import SimpleNamespace


def review(direction="UP"):
    return {
        "symbol": "BTC/USDT", "asof_utc": "2026-12-27T00:00:00+00:00",
        "direction": direction, "decision": "CANDIDATE", "candidate_id": "abc",
        "entry_zone": {"lower": 100, "upper": 102, "bias": "BULLISH" if direction == "UP" else "BEARISH"},
        "invalidation": {"price": 98.3 if direction == "UP" else 104.2,
                         "type": "close_below" if direction == "UP" else "close_above"},
        "trigger": {"type": "BOS", "confirmed_at_utc": "2026-12-27T00:00:00+00:00"},
        "reason_codes": ["M5_SETUP_AND_M1_TRIGGER_CONFIRMED"], "open_trade_command": False,
    }


def inputs(**override):
    values = {
        "equity": 1000, "risk_pct": 1, "free_margin": 200,
        "margin_per_lot": 50, "min_lots": ".1", "max_lots": 5, "lot_step": ".1",
        "tick_size": ".5", "tick_value_per_lot": ".5", "spread_price": ".2",
        "round_trip_slippage_price": ".2", "round_trip_commission_per_lot": ".1",
        "min_stop_distance_price": 1, "account_currency": "USD", "account_mode": "NETTING",
    }
    values.update(override)
    return PlanningInputs.from_mapping(values)


class Stage10Tests(unittest.TestCase):
    def test_risk_budget_includes_costs_and_caps_total_three_legs(self):
        plan = build_trade_plan(review(), inputs(), [120, 110, 115])
        self.assertEqual(plan["decision"], "HYPOTHETICAL_PLAN")
        self.assertEqual(plan["stop_price"], "98.0")
        self.assertEqual([x["target"] for x in plan["allocations"]], ["110", "115", "120"])
        self.assertEqual(sum(Decimal(x["lots"]) for x in plan["allocations"]),
                         Decimal(plan["total_lots"]))
        self.assertLessEqual(Decimal(plan["estimated_total_loss_at_stop"]), Decimal("10"))
        self.assertEqual(plan["break_even"]["price"], "102.5")
        self.assertEqual(plan["allocation_mode"], "PARTIAL_EXITS")
        self.assertIs(plan["open_trade_command"], False)

    def test_margin_and_minimum_lot_reduce_or_block_allocations(self):
        plan = build_trade_plan(review(), inputs(free_margin=10), [110, 115, 120])
        self.assertEqual(len(plan["allocations"]), 2)
        self.assertEqual(Decimal(plan["estimated_margin"]), Decimal(10))
        self.assertEqual(build_trade_plan(review(), inputs(free_margin=7), [110])["total_lots"], "0.1")
        self.assertEqual(build_trade_plan(review(), inputs(free_margin=4), [110])["reason_codes"],
                         ["MIN_VOLUME_EXCEEDS_RISK_OR_MARGIN"])
        self.assertEqual(build_trade_plan(review(), inputs(risk_pct=".01"), [110])["reason_codes"],
                         ["MIN_VOLUME_EXCEEDS_RISK_OR_MARGIN"])

    def test_short_rounding_target_sequence_and_hedging(self):
        plan = build_trade_plan(review("DOWN"), inputs(account_mode="HEDGING"), [80.1, 90.1, 85.1])
        self.assertEqual(plan["stop_price"], "104.5")
        self.assertEqual(plan["break_even"]["price"], "99.5")
        self.assertEqual(plan["allocation_mode"], "SEPARATE_ALLOCATIONS")
        self.assertEqual([x["target"] for x in plan["allocations"]], ["90.5", "85.5", "80.5"])

    def test_wait_missing_inputs_broker_distances_and_cost_gate(self):
        self.assertEqual(build_trade_plan(dict(review(), decision="WAIT"), inputs(), [110])["reason_codes"],
                         ["STAGE9_CANDIDATE_REQUIRED"])
        self.assertEqual(build_trade_plan(review(), None, [])["reason_codes"],
                         ["ACCOUNT_AND_INSTRUMENT_INPUTS_REQUIRED"])
        self.assertEqual(build_trade_plan(review(), inputs(), [103, 110])["reason_codes"],
                         ["NET_RR_BELOW_ONE_AT_FIRST_TARGET"])
        self.assertEqual(build_trade_plan(review(), inputs(min_stop_distance_price=3), [110])["reason_codes"],
                         ["BROKER_STOP_DISTANCE"])
        self.assertEqual(build_trade_plan(review(), inputs(), [])["reason_codes"], ["NO_STRUCTURAL_TARGET"])

    def test_target_levels_exclude_invalidated_or_wrong_side_zones(self):
        def zone(lower, bias="BEARISH", status="FRESH"):
            return dict(lower=lower, bias=bias, status=status)

        result = SimpleNamespace(aois={"1h": AOIReport("1h", 5, [
            zone(110), zone(105, status="INVALIDATED"), zone(101), zone(106, bias="BULLISH"),
        ])})
        self.assertEqual(structural_targets(result, review()["entry_zone"], "UP"), [110])

    def test_invalid_inputs(self):
        for override in ({"lot_step": 0}, {"min_lots": ".15"}, {"equity": "NaN"},
                         {"account_mode": "UNKNOWN"}, {"free_margin": 1001},
                         {"margin_per_lot": True}, {"risk_pct": -1}):
            with self.subTest(override=override), self.assertRaises(ValueError):
                inputs(**override)


class LoopbackOllamaTests(unittest.TestCase):
    def setUp(self):
        self.tags = {"models": [{"name": "qwen3:8b", "size": 25}]}
        self.chat = {"message": {"content": json.dumps({"topics": ["trigger", "zone", "skip"]})}}
        self.requests = []
        fixture = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def do_GET(self):
                fixture.requests.append((self.path, None))
                self.respond(fixture.tags)

            def do_POST(self):
                payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                fixture.requests.append((self.path, payload))
                self.respond(fixture.chat)

            def respond(self, value):
                self.send_response(200)
                self.end_headers()
                self.wfile.write(json.dumps(value).encode())

        self.server = HTTPServer(("127.0.0.1", 0), Handler)
        self.thread = Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.agent = LocalOllama("qwen3:8b", port=self.server.server_port)
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.thread.join)
        self.addCleanup(self.server.shutdown)

    def test_local_protocol_and_grounded_render(self):
        selected = self.agent.select_topics("Pemicu dan zonanya?", review(), False)
        answer = render_answer(review(), selected, now=datetime(2026, 12, 27, tzinfo=timezone.utc))
        self.assertIn("Pemicu M1: BOS", answer)
        self.assertIn("100–102", answer)
        self.assertIn("Eksekusi order: OFF", answer)
        self.assertEqual([path for path, _ in self.requests], ["/api/tags", "/api/chat"])
        payload = self.requests[1][1]
        self.assertNotIn("tools", payload)
        self.assertEqual(payload["model"], "qwen3:8b")
        self.assertEqual(payload["format"]["properties"]["topics"]["items"]["enum"],
                         ["zone", "trigger", "skip"])

    def test_reject_tool_calls_unknown_topics_or_remote_models(self):
        self.chat["message"]["tool_calls"] = [{"function": {"name": "order"}}]
        with self.assertRaises(RuntimeError):
            self.agent.select_topics("test", review(), False)
        self.chat = {"message": {"content": '{"topics":["buy"]}'}}
        with self.assertRaises(RuntimeError):
            self.agent.select_topics("test", review(), False)
        self.tags["models"][0]["remote_host"] = "remote"
        with self.assertRaises(RuntimeError):
            self.agent.select_topics("test", review(), False)
        with self.assertRaises(ValueError):
            LocalOllama("qwen3:cloud")

    def test_full_cli_against_temporary_market_data(self):
        from tests.test_stage8_analysis import _write_forward

        with TemporaryDirectory() as temp:
            data = Path(temp)
            _write_forward(data, bars=80)
            output = StringIO()
            with redirect_stdout(output):
                status = main(["--data-dir", temp, "ask", "--model", "qwen3:8b",
                               "--port", str(self.server.server_port), "kapan harus skip?"])
            self.assertEqual(status, 0)
            self.assertIn("Qwen lokal (qwen3:8b)", output.getvalue())
            self.assertIn("Snapshot bukan pembacaan pasar saat ini", output.getvalue())
            self.assertIn("Eksekusi order: OFF", output.getvalue())
