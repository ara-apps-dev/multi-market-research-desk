"""Test keamanan paper trading (tahap 3).

Mencakup:
- file lock mencegah dua runner memproses state yang sama,
- crash recovery (state tidak korup, tidak ada candle/trade ganda),
- emergency stop tetap aktif setelah restart dan tidak ikut ter-reset,
- unrealized PnL memengaruhi halt sesuai konfigurasi,
- retry network error dengan exponential backoff,
- live trading tetap nonaktif.

Semua test memakai data sintetis dan direktori sementara; tidak ada network
dan tidak menyentuh file state nyata di ``data/``.
"""

from __future__ import annotations

import dataclasses
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import ccxt
import numpy as np
import pandas as pd

from core.config import MarketConfig, RiskConfig, Settings
from core.lockfile import FileLock, LockError
from core.paths import PROJECT_ROOT
from live.guard import LiveTradingDisabled, live_trading_allowed, run_live
from market_data.collector import MarketDataCollector, MarketDataError
from paper.runner import PaperTrader, risk_state_path_for
from risk.manager import RiskManager
from tests.helpers import HOUR_MS, START_MS, make_breakout_ohlcv, make_settings


def _extend_flat(df: pd.DataFrame, n: int = 20) -> pd.DataFrame:
    """Tambahkan ``n`` bar flat setelah bar terakhir (timestamp lanjut)."""
    price = float(df["close"].iloc[-1])
    start_ts = int(df["timestamp"].iloc[-1]) + HOUR_MS
    extra = pd.DataFrame(
        {
            "timestamp": start_ts + np.arange(n, dtype="int64") * HOUR_MS,
            "open": np.full(n, price),
            "high": np.full(n, price * 1.001),
            "low": np.full(n, price * 0.999),
            "close": np.full(n, price),
            "volume": np.full(n, 10.0),
        }
    )
    return pd.concat([df, extra], ignore_index=True)


class _PaperFixture(unittest.TestCase):
    """Setup umum: tmp dir, settings, data dan paper state terpisah."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.settings = make_settings(self.root)
        self.df = make_breakout_ohlcv(200)
        self.data_path = self.root / "ohlcv_BTCUSDT_1h.csv"
        self.state_path = self.root / "paper_state.json"
        self.emergency_file = self.root / "EMERGENCY_STOP"

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def make_trader(self) -> PaperTrader:
        trader = PaperTrader(
            self.settings, state_path=self.state_path, data_path=self.data_path
        )
        # Jangan pernah menyentuh file emergency asli di data/.
        trader.risk.emergency_file = self.emergency_file
        return trader


class TestFileLock(_PaperFixture):
    def test_second_runner_is_blocked_while_lock_held(self) -> None:
        first = self.make_trader()
        second = self.make_trader()
        self.assertEqual(first.lock_path, second.lock_path)

        lock = FileLock(first.lock_path)
        lock.acquire()
        try:
            with self.assertRaises(LockError):
                second.run_once(df=self.df, replay_bars=150)
        finally:
            lock.release()

        # Tidak ada state yang ditulis oleh percobaan yang diblokir.
        self.assertFalse(self.state_path.exists())
        self.assertEqual(second.trade_log, [])

    def test_runner_works_after_lock_released(self) -> None:
        first = self.make_trader()
        second = self.make_trader()

        lock = FileLock(first.lock_path)
        lock.acquire()
        lock.release()

        summary = second.run_once(df=self.df, replay_bars=150)
        self.assertGreater(summary["processed_bars"], 0)
        self.assertTrue(self.state_path.exists())

    def test_lock_released_on_exception(self) -> None:
        trader = self.make_trader()
        with self.assertRaises(RuntimeError):
            with FileLock(trader.lock_path):
                raise RuntimeError("simulasi crash di dalam lock")

        # Lock harus sudah dilepas sehingga bisa diambil lagi.
        again = FileLock(trader.lock_path)
        again.acquire()
        self.assertTrue(again.acquired)
        again.release()

    def test_lock_released_after_successful_run(self) -> None:
        trader = self.make_trader()
        trader.run_once(df=self.df, replay_bars=150)

        probe = FileLock(trader.lock_path)
        probe.acquire()
        self.assertTrue(probe.acquired)
        probe.release()


class TestCrashRecovery(_PaperFixture):
    def test_crash_before_save_keeps_previous_state(self) -> None:
        trader = self.make_trader()
        first = trader.run_once(df=self.df, replay_bars=150)
        state_before = json.loads(self.state_path.read_text(encoding="utf-8"))

        extended = _extend_flat(self.df, n=20)
        with mock.patch.object(
            trader, "_save_state", side_effect=RuntimeError("simulasi crash")
        ):
            with self.assertRaises(RuntimeError):
                trader.run_once(df=extended)

        # Snapshot di disk tidak berubah: tidak ada state setengah jadi.
        self.assertEqual(
            json.loads(self.state_path.read_text(encoding="utf-8")), state_before
        )
        self.assertEqual(first["last_processed_ts"], state_before["last_processed_ts"])

        # Restart dari disk memproses bar baru tepat sekali.
        recovered = self.make_trader()
        summary = recovered.run_once(df=extended)
        self.assertEqual(summary["last_processed_ts"], int(extended["timestamp"].iloc[-1]))
        self.assertEqual(summary["processed_bars"], len(extended) - 200)

        # Tidak ada candle/trade yang diproses dua kali.
        again = recovered.run_once(df=extended)
        self.assertEqual(again["processed_bars"], 0)
        self.assertEqual(again["total_trades"], summary["total_trades"])
        entry_ts = [t["entry_ts"] for t in recovered.trade_log]
        self.assertEqual(len(entry_ts), len(set(entry_ts)))

    def test_crash_does_not_duplicate_realized_pnl(self) -> None:
        trader = self.make_trader()
        trader.run_once(df=self.df, replay_bars=150)
        before = json.loads(self.state_path.read_text(encoding="utf-8"))
        risk_before = json.loads(
            risk_state_path_for(self.state_path).read_text(encoding="utf-8")
        )

        extended = _extend_flat(self.df, n=20)
        with mock.patch.object(
            trader, "_save_state", side_effect=RuntimeError("simulasi crash")
        ):
            with self.assertRaises(RuntimeError):
                trader.run_once(df=extended)

        after = json.loads(self.state_path.read_text(encoding="utf-8"))
        risk_after = json.loads(
            risk_state_path_for(self.state_path).read_text(encoding="utf-8")
        )
        self.assertEqual(after["trades"], before["trades"])
        self.assertEqual(
            risk_after["realized_pnl_today"], risk_before["realized_pnl_today"]
        )

    def test_risk_snapshot_consistent_after_recovery(self) -> None:
        trader = self.make_trader()
        trader.run_once(df=self.df, replay_bars=150)

        risk_file = json.loads(
            risk_state_path_for(self.state_path).read_text(encoding="utf-8")
        )
        paper = json.loads(self.state_path.read_text(encoding="utf-8"))
        for key in ("realized_pnl_today", "consecutive_losses", "halted", "peak_equity"):
            self.assertEqual(risk_file[key], paper["risk"][key])


class TestEmergencyPersistence(_PaperFixture):
    def test_emergency_survives_restart(self) -> None:
        trader = self.make_trader()
        trader.run_once(df=self.df, replay_bars=150)
        trader.risk.trigger_emergency_stop("uji restart")
        self.assertTrue(self.emergency_file.exists())

        restarted = self.make_trader()
        self.assertTrue(restarted.risk.emergency_active)
        self.assertTrue(restarted.risk.halted)

        summary = restarted.run_once(df=self.df, replay_bars=150)
        self.assertEqual(summary["num_new_trades"], 0)
        self.assertTrue(summary["risk"]["emergency_active"])

    def test_reset_halt_does_not_remove_emergency(self) -> None:
        trader = self.make_trader()
        trader.run_once(df=self.df, replay_bars=150)
        trader.risk.trigger_emergency_stop("uji reset")

        trader.risk.reset_halt()
        self.assertTrue(self.emergency_file.exists())
        self.assertTrue(trader.risk.halted, "emergency tidak boleh hilang lewat reset_halt")

        restarted = self.make_trader()
        self.assertTrue(restarted.risk.halted)


class TestUnrealizedRiskHalt(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.cfg = RiskConfig(
            max_risk_per_trade_pct=0.01,
            max_position_pct=0.95,
            daily_loss_limit_pct=0.03,
            max_drawdown_pct=0.90,
            max_consecutive_losses=99,
            min_equity_usdt=0.0,
            min_notional_usdt=0.1,
        )

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _risk(self, **overrides) -> RiskManager:
        cfg = dataclasses.replace(self.cfg, **overrides)
        return RiskManager(
            cfg,
            state_path=self.root / "risk_state.json",
            emergency_file=self.root / "EMERGENCY_STOP",
            persist=False,
            check_emergency=True,
        )

    def test_unrealized_pnl_triggers_daily_halt(self) -> None:
        risk = self._risk(monitor_unrealized_pnl=True)
        risk.update_equity(10.0, START_MS)
        risk.update_equity(9.6, START_MS + HOUR_MS)  # -4% mark-to-market
        self.assertTrue(risk.state.halted)
        self.assertEqual(risk.state.halt_reason, "daily_loss")

    def test_disabled_unrealized_pnl_does_not_halt(self) -> None:
        risk = self._risk(monitor_unrealized_pnl=False)
        risk.update_equity(10.0, START_MS)
        risk.update_equity(9.0, START_MS + HOUR_MS)  # -10% unrealized
        self.assertFalse(risk.state.halted)

    def test_realized_daily_loss_still_halts(self) -> None:
        risk = self._risk(monitor_unrealized_pnl=False)
        risk.update_equity(10.0, START_MS)
        risk.on_trade_closed(-0.4, 9.6, START_MS + HOUR_MS)
        self.assertTrue(risk.state.halted)
        self.assertEqual(risk.state.halt_reason, "daily_loss")


class TestNetworkRetry(unittest.TestCase):
    def test_retry_with_backoff_then_success(self) -> None:
        class FlakyExchange:
            has = {"fetchOHLCV": True}

            def __init__(self, *args, **kwargs) -> None:
                self.calls = 0

            def load_markets(self) -> None:
                return None

            def fetch_ohlcv(self, *args, **kwargs):
                self.calls += 1
                if self.calls == 1:
                    raise ccxt.NetworkError("gangguan sementara")
                return [[START_MS, 100.0, 101.0, 99.0, 100.5, 10.0]]

        config = MarketConfig(
            exchange_id="binance", fallback_exchange_ids=(), max_retries=3
        )
        collector = MarketDataCollector(config)
        with mock.patch.object(ccxt, "binance", FlakyExchange), mock.patch(
            "market_data.collector.time.sleep"
        ) as sleep:
            df = collector.fetch_ohlcv(since_ms=0, limit=1)

        self.assertEqual(len(df), 1)
        sleep.assert_called_once_with(2)  # 2**1 (exponential backoff)

    def test_retry_exhausted_raises(self) -> None:
        class DeadExchange:
            has = {"fetchOHLCV": True}

            def __init__(self, *args, **kwargs) -> None:
                pass

            def load_markets(self) -> None:
                return None

            def fetch_ohlcv(self, *args, **kwargs):
                raise ccxt.NetworkError("mati")

        config = MarketConfig(
            exchange_id="binance", fallback_exchange_ids=(), max_retries=2
        )
        collector = MarketDataCollector(config)
        with mock.patch.object(ccxt, "binance", DeadExchange), mock.patch(
            "market_data.collector.time.sleep"
        ) as sleep:
            with self.assertRaises(MarketDataError):
                collector.fetch_ohlcv(since_ms=0, limit=1)
        self.assertEqual(sleep.call_count, 2)


class TestNoDuplicateProcessing(_PaperFixture):
    def test_repeated_runs_do_not_duplicate_candles_or_trades(self) -> None:
        trader = self.make_trader()
        first = trader.run_once(df=self.df, replay_bars=150)
        second = trader.run_once(df=self.df)
        third = trader.run_once(df=self.df)

        for run in (second, third):
            self.assertEqual(run["processed_bars"], 0)
            self.assertEqual(run["total_trades"], first["total_trades"])
            self.assertEqual(run["last_processed_ts"], first["last_processed_ts"])

        entry_ts = [t["entry_ts"] for t in trader.trade_log]
        self.assertEqual(len(entry_ts), len(set(entry_ts)))

    def test_restart_does_not_reprocess_last_candle(self) -> None:
        trader = self.make_trader()
        first = trader.run_once(df=self.df, replay_bars=150)

        restarted = self.make_trader()
        second = restarted.run_once(df=self.df)
        self.assertEqual(second["processed_bars"], 0)
        self.assertEqual(second["total_trades"], first["total_trades"])


class TestLiveStillDisabled(unittest.TestCase):
    def test_default_settings_live_disabled(self) -> None:
        settings = Settings()
        self.assertFalse(settings.runtime.live_trading_enabled)
        allowed, _ = live_trading_allowed(settings)
        self.assertFalse(allowed)

    def test_project_config_live_disabled(self) -> None:
        path = PROJECT_ROOT / "config" / "settings.json"
        self.assertTrue(path.exists())
        settings = Settings.load(path)
        self.assertFalse(settings.runtime.live_trading_enabled)
        self.assertFalse(settings.ml.enabled)

    def test_run_live_always_raises(self) -> None:
        with self.assertRaises(LiveTradingDisabled):
            run_live(Settings())


if __name__ == "__main__":
    unittest.main()
