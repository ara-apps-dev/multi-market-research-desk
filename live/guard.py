"""Guard untuk live trading.

Live trading SENGAJA tidak diimplementasikan dan nonaktif secara default.
Project ini tidak menerima, meminta, atau menyimpan API key exchange.
"""

from __future__ import annotations

import logging
import os

from core.config import Settings

logger = logging.getLogger(__name__)

CONFIRM_PHRASE = "I_UNDERSTAND_LIVE_RISK"


class LiveTradingDisabled(RuntimeError):
    pass


def live_trading_allowed(settings: Settings) -> tuple[bool, str]:
    if not settings.runtime.live_trading_enabled:
        return False, "live_trading_enabled=false pada config"
    confirm = os.environ.get(settings.runtime.live_confirm_env, "")
    if confirm != CONFIRM_PHRASE:
        return False, (
            f"env {settings.runtime.live_confirm_env} belum bernilai '{CONFIRM_PHRASE}'"
        )
    return True, ""


def assert_live_allowed(settings: Settings) -> None:
    allowed, reason = live_trading_allowed(settings)
    if not allowed:
        raise LiveTradingDisabled(f"Live trading diblokir: {reason}")


def run_live(*_args, **_kwargs) -> None:
    """Placeholder yang selalu menolak eksekusi live."""
    raise LiveTradingDisabled(
        "Live trading tidak tersedia pada versi ini. Gunakan backtest/paper trading. "
        "API key exchange tidak didukung dan tidak boleh disimpan di project."
    )
