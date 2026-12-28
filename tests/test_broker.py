"""Test broker simulasi: fee, slippage, dan serialisasi."""

from __future__ import annotations

import unittest

from execution.broker import SimulatedBroker


class TestSimulatedBroker(unittest.TestCase):
    def test_buy_sell_accounting(self) -> None:
        broker = SimulatedBroker(cash=10.0, fee_pct=0.001, slippage_pct=0.0005)
        position = broker.buy(price=100.0, requested_notional=5.0, ts=1, atr=1.0, bar_index=5)
        self.assertIsNotNone(position)
        self.assertAlmostEqual(position.entry_price, 100.05, places=8)
        self.assertAlmostEqual(position.qty, 5.0 / 100.05, places=12)
        self.assertAlmostEqual(broker.cash, 10.0 - 5.0 - 0.005, places=10)

        trade = broker.sell(price=110.0, ts=2, reason="signal")
        self.assertFalse(broker.in_position)
        expected_gross = position.qty * 110.0 * (1 - 0.0005)
        expected_fee = expected_gross * 0.001
        expected_net = expected_gross - expected_fee - 5.0 - 0.005
        self.assertAlmostEqual(trade["net_pnl"], expected_net, places=8)
        self.assertAlmostEqual(
            broker.cash, 10.0 - 5.0 - 0.005 + expected_gross - expected_fee, places=8
        )
        self.assertGreater(trade["gross_pnl"], 0)

    def test_buy_is_capped_by_cash(self) -> None:
        broker = SimulatedBroker(cash=10.0, fee_pct=0.001, slippage_pct=0.0)
        position = broker.buy(price=100.0, requested_notional=100.0, ts=1, atr=1.0, bar_index=0)
        self.assertAlmostEqual(position.notional, 10.0 / 1.001, places=8)
        self.assertGreaterEqual(broker.cash, 0.0)

    def test_invalid_operations_raise(self) -> None:
        broker = SimulatedBroker(cash=10.0)
        with self.assertRaises(RuntimeError):
            broker.sell(price=100.0, ts=1, reason="signal")
        broker.buy(price=100.0, requested_notional=5.0, ts=1, atr=1.0, bar_index=0)
        with self.assertRaises(RuntimeError):
            broker.buy(price=100.0, requested_notional=5.0, ts=2, atr=1.0, bar_index=1)
        with self.assertRaises(ValueError):
            SimulatedBroker(cash=0.0)

    def test_serialization_roundtrip(self) -> None:
        broker = SimulatedBroker(cash=10.0, fee_pct=0.001, slippage_pct=0.0005)
        broker.buy(price=100.0, requested_notional=5.0, ts=10, atr=2.0, bar_index=3)
        restored = SimulatedBroker.from_dict(broker.to_dict())
        self.assertAlmostEqual(restored.cash, broker.cash, places=12)
        self.assertTrue(restored.in_position)
        self.assertAlmostEqual(restored.position.entry_price, broker.position.entry_price, places=12)
        self.assertEqual(restored.position.entry_ts, 10)
        self.assertAlmostEqual(restored.equity(100.0), broker.equity(100.0), places=10)


if __name__ == "__main__":
    unittest.main()
