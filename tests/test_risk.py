"""Test risk manager: position sizing, daily loss, drawdown, emergency stop."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from core.config import RiskConfig
from risk.manager import RiskManager
from tests.helpers import START_MS, HOUR_MS


class TestRiskManager(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.cfg = RiskConfig(
            max_risk_per_trade_pct=0.01,
            max_position_pct=0.95,
            daily_loss_limit_pct=0.03,
            max_drawdown_pct=0.10,
            max_consecutive_losses=4,
            min_equity_usdt=5.0,
            min_notional_usdt=1.0,
        )

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _manager(self, **kwargs) -> RiskManager:
        return RiskManager(
            self.cfg,
            state_path=self.root / "risk_state.json",
            emergency_file=self.root / "EMERGENCY_STOP",
            **kwargs,
        )

    def test_position_size_respects_risk_and_caps(self) -> None:
        risk = self._manager()
        # Risk 1% dari 10 = 0.10. Notional harus < 5 karena fee entry+exit
        # ikut dihitung dalam batas risiko.
        notional = risk.position_size(10.0, 10.0, entry_price=1000.0, stop_price=980.0)
        self.assertLess(notional, 5.0)
        self.assertGreater(notional, 4.0)
        # Kerugian riil saat stop (termasuk fee) tidak melebihi 1% equity.
        units = notional / 1000.0
        loss = units * 20.0 + notional * 0.001 + units * 980.0 * 0.001
        self.assertLessEqual(loss, 0.10 + 1e-9)

        capped = risk.position_size(10.0, 3.0, entry_price=100.0, stop_price=99.0)
        self.assertAlmostEqual(capped, 3.0 / 1.001, places=6)

        self.assertEqual(risk.position_size(10.0, 10.0, 100.0, 100.0), 0.0)
        self.assertEqual(risk.position_size(10.0, 10.0, 100.0, 120.0), 0.0)
        self.assertEqual(risk.position_size(4.0, 4.0, 100.0, 99.0), 0.0)

    def test_position_size_accounts_for_slippage(self) -> None:
        risk = self._manager()
        without_slip = risk.position_size(10.0, 10.0, 1000.0, 980.0, 0.001, 0.0)
        with_slip = risk.position_size(10.0, 10.0, 1000.0, 980.0, 0.001, 0.001)
        self.assertLess(with_slip, without_slip)
        # Slippage ekstrem yang membuat stop tidak masuk akal -> tolak.
        self.assertEqual(risk.position_size(10.0, 10.0, 1000.0, 999.0, 0.001, 1.5), 0.0)

    def test_daily_loss_limit_halts(self) -> None:
        risk = self._manager()
        risk.update_equity(10.0, START_MS)
        risk.on_trade_closed(-0.31, 9.69, START_MS + HOUR_MS)
        self.assertTrue(risk.halted)
        self.assertEqual(risk.state.halt_reason, "daily_loss")
        allowed, reason = risk.can_trade(9.69, START_MS + 2 * HOUR_MS)
        self.assertFalse(allowed)
        self.assertEqual(reason, "daily_loss")

    def test_daily_halt_clears_next_day(self) -> None:
        risk = self._manager()
        risk.update_equity(10.0, START_MS)
        risk.on_trade_closed(-0.31, 9.69, START_MS + HOUR_MS)
        self.assertTrue(risk.halted)
        allowed, _ = risk.can_trade(9.69, START_MS + 25 * HOUR_MS)
        self.assertTrue(allowed)

    def test_drawdown_halt_persists(self) -> None:
        risk = self._manager()
        risk.update_equity(10.0, START_MS)
        risk.update_equity(8.9, START_MS + HOUR_MS)
        self.assertEqual(risk.state.halt_reason, "max_drawdown")
        allowed, reason = risk.can_trade(8.9, START_MS + 48 * HOUR_MS)
        self.assertFalse(allowed)
        self.assertEqual(reason, "max_drawdown")

    def test_consecutive_losses_halt(self) -> None:
        cfg = RiskConfig(
            max_risk_per_trade_pct=0.01,
            max_position_pct=0.95,
            daily_loss_limit_pct=1.0,
            max_drawdown_pct=1.0,
            max_consecutive_losses=2,
            min_equity_usdt=1.0,
            min_notional_usdt=1.0,
        )
        risk = RiskManager(cfg, emergency_file=self.root / "EMERGENCY_STOP")
        risk.update_equity(10.0, START_MS)
        risk.on_trade_closed(-0.01, 9.99, START_MS + HOUR_MS)
        risk.on_trade_closed(-0.01, 9.98, START_MS + 2 * HOUR_MS)
        self.assertTrue(risk.halted)
        self.assertEqual(risk.state.halt_reason, "consecutive_losses")

    def test_emergency_stop_file_blocks_and_clears(self) -> None:
        risk = self._manager(persist=True)
        risk.update_equity(10.0, START_MS)
        risk.trigger_emergency_stop("test")
        self.assertTrue((self.root / "EMERGENCY_STOP").exists())
        allowed, reason = risk.can_trade(10.0, START_MS + HOUR_MS)
        self.assertFalse(allowed)
        self.assertEqual(reason, "emergency_stop")

        risk.clear_emergency_stop()
        allowed, _ = risk.can_trade(10.0, START_MS + 2 * HOUR_MS)
        self.assertTrue(allowed)

    def test_state_persisted_across_instances(self) -> None:
        risk = self._manager(persist=True)
        risk.update_equity(10.0, START_MS)
        risk.trigger_emergency_stop("crash test")

        reloaded = self._manager(persist=True)
        self.assertTrue(reloaded.halted)
        self.assertTrue(reloaded.emergency_active)

    def test_min_equity_blocks_trading(self) -> None:
        risk = self._manager()
        allowed, reason = risk.can_trade(4.0, START_MS)
        self.assertFalse(allowed)
        self.assertEqual(reason, "equity_below_minimum")

    def test_reset_halt_does_not_clear_emergency_stop(self) -> None:
        """reset_halt hanya mereset halt biasa; emergency stop harus tetap."""
        risk = self._manager(persist=True)
        risk.update_equity(10.0, START_MS)
        risk.trigger_emergency_stop("manual")
        self.assertTrue((self.root / "EMERGENCY_STOP").exists())

        risk.reset_halt()

        self.assertTrue((self.root / "EMERGENCY_STOP").exists())
        self.assertTrue(risk.emergency_active)
        allowed, reason = risk.can_trade(10.0, START_MS + HOUR_MS)
        self.assertFalse(allowed)
        self.assertEqual(reason, "emergency_stop")


if __name__ == "__main__":
    unittest.main()
