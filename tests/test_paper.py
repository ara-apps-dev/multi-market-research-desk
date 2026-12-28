"""Test paper trading persisten (tanpa network)."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from market_data.storage import save_ohlcv
from paper.runner import PaperTrader, risk_state_path_for
from tests.helpers import make_breakout_ohlcv, make_settings


class TestPaperTrader(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.settings = make_settings(self.root)
        self.data_path = self.root / "ohlcv_BTCUSDT_1h.csv"
        self.df = make_breakout_ohlcv()
        save_ohlcv(self.df, self.data_path)
        self.state_path = self.root / "paper_state.json"

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_replay_then_resume_without_duplicates(self) -> None:
        trader = PaperTrader(self.settings, state_path=self.state_path, data_path=self.data_path)
        first = trader.run_once(replay_bars=150)
        self.assertEqual(first["processed_bars"], 150)
        self.assertGreaterEqual(first["equity_usdt"], 0.0)
        self.assertTrue(self.state_path.exists())

        second = trader.run_once()
        self.assertEqual(second["processed_bars"], 0)
        self.assertEqual(second["num_new_trades"], 0)
        self.assertEqual(second["last_processed_ts"], int(self.df["timestamp"].iloc[-1]))

    def test_state_persists_and_reloads(self) -> None:
        trader = PaperTrader(self.settings, state_path=self.state_path, data_path=self.data_path)
        summary = trader.run_once(replay_bars=120)
        self.assertIsNotNone(summary["last_processed_ts"])

        raw = json.loads(self.state_path.read_text(encoding="utf-8"))
        self.assertIn("broker", raw)
        self.assertIn("risk", raw)
        self.assertIn("trades", raw)

        reloaded = PaperTrader(self.settings, state_path=self.state_path, data_path=self.data_path)
        again = reloaded.run_once()
        self.assertEqual(again["processed_bars"], 0)
        self.assertEqual(again["total_trades"], summary["total_trades"])

    def test_fresh_state_waits_for_new_bar(self) -> None:
        trader = PaperTrader(self.settings, state_path=self.state_path, data_path=self.data_path)
        summary = trader.run_once()
        self.assertEqual(summary["processed_bars"], 0)
        self.assertEqual(summary["total_trades"], 0)
        self.assertEqual(summary["cash_usdt"], self.settings.backtest.initial_cash)

    def test_risk_state_file_is_separate(self) -> None:
        trader = PaperTrader(self.settings, state_path=self.state_path, data_path=self.data_path)
        trader.run_once(replay_bars=100)
        self.assertTrue(risk_state_path_for(self.state_path).exists())
        self.assertNotEqual(risk_state_path_for(self.state_path), self.state_path)

    def test_missing_data_raises(self) -> None:
        trader = PaperTrader(
            self.settings,
            state_path=self.state_path,
            data_path=self.root / "does_not_exist.csv",
        )
        with self.assertRaises(FileNotFoundError):
            trader.run_once()

    def test_uses_no_real_money(self) -> None:
        """Saldo virtual tidak boleh melebihi modal awal + profit maksimum wajar."""
        trader = PaperTrader(self.settings, state_path=self.state_path, data_path=self.data_path)
        summary = trader.run_once(replay_bars=150)
        self.assertLess(summary["equity_usdt"], self.settings.backtest.initial_cash * 2)


if __name__ == "__main__":
    unittest.main()
