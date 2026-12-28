"""Test live trading guard (harus selalu diblokir secara default)."""

from __future__ import annotations

import os
import unittest
from unittest.mock import patch

import dataclasses

from core.config import RuntimeConfig, Settings
from live.guard import (
    CONFIRM_PHRASE,
    LiveTradingDisabled,
    assert_live_allowed,
    live_trading_allowed,
    run_live,
)


class TestLiveGuard(unittest.TestCase):
    def test_disabled_by_default(self) -> None:
        settings = Settings()
        allowed, reason = live_trading_allowed(settings)
        self.assertFalse(allowed)
        self.assertIn("live_trading_enabled=false", reason)

    def test_raises_when_not_allowed(self) -> None:
        with self.assertRaises(LiveTradingDisabled):
            assert_live_allowed(Settings())

    def test_enabled_but_no_confirm_env(self) -> None:
        settings = dataclasses.replace(
            Settings(), runtime=RuntimeConfig(live_trading_enabled=True)
        )
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop(settings.runtime.live_confirm_env, None)
            allowed, _ = live_trading_allowed(settings)
        self.assertFalse(allowed)

    def test_enabled_with_confirm_env(self) -> None:
        settings = dataclasses.replace(
            Settings(), runtime=RuntimeConfig(live_trading_enabled=True)
        )
        with patch.dict(os.environ, {settings.runtime.live_confirm_env: CONFIRM_PHRASE}):
            allowed, _ = live_trading_allowed(settings)
        self.assertTrue(allowed)

    def test_run_live_always_refuses(self) -> None:
        with self.assertRaises(LiveTradingDisabled):
            run_live(Settings())


if __name__ == "__main__":
    unittest.main()
