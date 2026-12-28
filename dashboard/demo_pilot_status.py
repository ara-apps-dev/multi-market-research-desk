"""Read-only DEMO pilot status for the local dashboard."""

import csv
from datetime import datetime, timezone
import json
from pathlib import Path
import time

from dashboard.mt5_account_profile import read_broker_profiles


ROOT = Path(__file__).resolve().parent.parent
PROFILE_PATH = ROOT / "config" / "mt5_demo_profile.json"


def _last_csv_row(path):
    try:
        with path.open("r", encoding="utf-8-sig", newline="") as handle:
            rows = list(csv.DictReader(handle))
        return rows[-1] if rows else None
    except (OSError, csv.Error):
        return None


def read_demo_pilot_status(mt5_files=None, now=None):
    """Summarize visible DEMO gates without exposing account ID or controls."""
    now = time.time() if now is None else float(now)
    config = json.loads(PROFILE_PATH.read_text(encoding="utf-8"))
    blockers = []
    activation = None
    intent = None
    broker = {"profiles": [], "final_broker_validation_passed": False}

    if not config.get("pilot_enabled"):
        blockers.append("Pilot DEMO belum diaktifkan pada profil.")
    if not config.get("order_submission_enabled"):
        blockers.append("Pengiriman order DEMO masih OFF pada profil.")
    if config.get("commission_verified") is not True:
        blockers.append("Komisi broker belum diverifikasi.")

    if mt5_files is None:
        blockers.append("Folder file MT5 belum dikonfigurasi.")
    else:
        mt5_files = Path(mt5_files)
        activation = _last_csv_row(mt5_files / "demo_pilot_activation.csv")
        intent = _last_csv_row(mt5_files / "demo_pilot_intent.csv")
        broker = read_broker_profiles(mt5_files)

        expected_login = str(config.get("account_login_expected", ""))
        expected_server = config.get("account_server_expected")
        activation_matches = bool(
            activation
            and activation.get("account_login") == expected_login
            and activation.get("server") == expected_server
            and activation.get("mode") == "DEMO"
        )
        activation_enabled = activation_matches and activation.get("enabled") == "1"
        if not activation_enabled:
            blockers.append("File aktivasi DEMO masih OFF atau identitasnya tidak cocok.")

        profiles = broker.get("profiles", [])
        if len(profiles) != 2 or any(profile.get("state") == "BLOCKED" for profile in profiles):
            blockers.append("Profil broker BTCUSD/XAUUSD belum lolos pemeriksaan.")
        if profiles and not all(profile.get("terminal_trade_allowed") for profile in profiles):
            blockers.append("Izin Algo Trading terminal MT5 masih OFF.")
        if profiles and any(profile.get("age_seconds", 1e9) > 20 for profile in profiles):
            blockers.append("Profil broker lebih lama dari batas segar 20 detik.")

    intent_age = None
    candidate_ready = False
    if intent:
        try:
            written_epoch = float(intent.get("written_epoch", 0))
            expires_epoch = float(intent.get("expires_epoch", 0))
            volume = float(intent.get("volume", 0))
            entry_low = float(intent.get("entry_low", 0))
            entry_high = float(intent.get("entry_high", 0))
            stop_price = float(intent.get("stop_price", 0))
            target_price = float(intent.get("target_price", 0))
            risk_budget = float(intent.get("risk_budget", 0))
            intent_age = max(0, round(now - written_epoch, 1))
            candidate_ready = bool(
                intent.get("state") == "CANDIDATE"
                and intent.get("intent_id")
                and intent.get("candidate_id")
                and 0 <= now - written_epoch <= 10
                and expires_epoch >= now
                and intent.get("mode") == "DEMO"
                and intent.get("account_login") == str(config.get("account_login_expected", ""))
                and intent.get("account_server") == config.get("account_server_expected")
                and intent.get("symbol") in config.get("allowed_symbols", [])
                and volume > 0
                and entry_low > 0
                and entry_high >= entry_low
                and stop_price > 0
                and target_price > 0
                and risk_budget > 0
            )
        except (TypeError, ValueError):
            candidate_ready = False
    if not candidate_ready:
        blockers.append("Belum ada intent entry DEMO yang valid dan segar.")

    return {
        "state": "BLOCKED" if blockers else "READY_FOR_EXPLICIT_REVIEW",
        "profile": {
            "account_mode": config.get("account_mode_required"),
            "server": config.get("account_server_expected"),
            "currency": config.get("account_currency"),
            "risk_per_trade_pct": config.get("risk_per_trade_pct"),
            "daily_loss_limit_usd": config.get("daily_loss_limit_usd"),
            "max_orders_per_day": config.get("max_orders_per_day"),
            "max_concurrent_positions": config.get("max_concurrent_positions"),
            "commission_verified": config.get("commission_verified") is True,
            "pilot_enabled": config.get("pilot_enabled") is True,
            "order_submission_enabled": config.get("order_submission_enabled") is True,
        },
        "activation_enabled": bool(
            activation
            and activation.get("enabled") == "1"
            and activation.get("mode") == "DEMO"
            and activation.get("server") == config.get("account_server_expected")
            and activation.get("account_login") == str(config.get("account_login_expected", ""))
        ),
        "intent_state": intent.get("state", "UNAVAILABLE") if intent else "UNAVAILABLE",
        "intent_age_seconds": intent_age,
        "candidate_ready": candidate_ready,
        "broker_validation_passed": broker.get("final_broker_validation_passed") is True,
        "updated_at_utc": datetime.now(timezone.utc).isoformat(),
        "blockers": blockers,
    }
