"""Tests for the local research workspace's data and HTTP boundaries."""

from http.client import HTTPConnection
import json
from threading import Thread
from unittest import TestCase
from unittest.mock import Mock

from analysis.fresh_market import MarketDataUnavailable
from dashboard.server import Workspace, WorkspaceBusy, make_server


class WorkspaceHttpTests(TestCase):
    def setUp(self):
        self.workspace = Mock()
        self.workspace.snapshot.return_value = {"order_execution": "OFF"}
        self.workspace.answer.return_value = {"answer": "SKIP", "order_execution": "OFF"}
        self.server = make_server(self.workspace, 0)
        self.port = self.server.server_port
        self.origin = f"http://127.0.0.1:{self.port}"
        self.thread = Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.thread.join)
        self.addCleanup(self.server.shutdown)

    def request(self, method, path, body=None, headers=None):
        connection = HTTPConnection("127.0.0.1", self.port, timeout=3)
        try:
            connection.request(method, path, body, headers or {})
            response = connection.getresponse()
            return response.status, response.read()
        finally:
            connection.close()

    def ask(self, payload, origin=None, path="/api/ask"):
        return self.request("POST", path, json.dumps(payload), {
            "Origin": self.origin if origin is None else origin, "Content-Type": "application/json",
        })

    def test_static_dashboard_and_local_ask(self):
        status, page = self.request("GET", "/")
        self.assertEqual(status, 200)
        for title in (b"Data BTC", b"Analis Zona", b"Pemeriksa Entry", b"Qwen Lokal"):
            self.assertIn(title, page)
        status, body = self.ask({"question": "Kapan skip?"})
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)["order_execution"], "OFF")
        self.workspace.answer.assert_called_once_with("Kapan skip?")

    def test_activity_endpoint_reports_working_roles(self):
        self.workspace.activity.return_value = {"active": ["qwen"], "recent": []}
        status, body = self.request("GET", "/api/activity")
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)["active"], ["qwen"])

    def test_rejects_foreign_origin_host_and_unknown_action(self):
        self.assertEqual(self.ask({"question": "test"}, origin="https://example.org")[0], 403)
        self.assertEqual(self.request("GET", "/api/snapshot", headers={"Host": "example.org"})[0], 403)
        self.assertEqual(self.ask({"question": "test"}, path="/api/order")[0], 404)
        self.assertEqual(self.ask({"question": " "})[0], 400)
        self.workspace.answer.assert_not_called()

    def test_unavailable_market_returns_skip_without_a_snapshot(self):
        self.workspace.snapshot.side_effect = MarketDataUnavailable("feed offline")
        self.workspace.answer.side_effect = MarketDataUnavailable("feed offline")
        for status, body in (self.request("GET", "/api/snapshot"), self.ask({"question": "test"})):
            self.assertEqual(status, 503)
            self.assertEqual(json.loads(body), {
                "error": "feed offline", "decision": "SKIP", "order_execution": "OFF",
            })

    def test_busy_question_returns_conflict(self):
        self.workspace.answer.side_effect = WorkspaceBusy("busy")
        self.assertEqual(self.ask({"question": "test"})[0], 409)


class WorkspaceFreshnessTests(TestCase):
    def test_answer_releases_busy_lock_on_data_failure_and_does_not_call_model(self):
        market, model = Mock(), Mock()
        market.context.side_effect = MarketDataUnavailable("feed offline")
        workspace = Workspace(market, model)
        for _ in range(2):
            with self.assertRaises(MarketDataUnavailable):
                workspace.answer("test")
        model.select_topics.assert_not_called()

    def test_activity_uses_real_work_and_records_failures(self):
        workspace = Workspace(Mock(), Mock())
        with workspace._working("data"):
            self.assertEqual(workspace.activity()["active"], ["data"])
            with self.assertRaises(RuntimeError), workspace._working("qwen"):
                self.assertEqual(workspace.activity()["active"], ["data", "qwen"])
                raise RuntimeError("offline")
            self.assertEqual(workspace.activity()["recent"][0]["outcome"], "error")
        activity = workspace.activity()
        self.assertEqual(activity["active"], [])
        self.assertEqual(activity["recent"][0]["role"], "data")
        self.assertEqual(activity["recent"][0]["outcome"], "complete")
