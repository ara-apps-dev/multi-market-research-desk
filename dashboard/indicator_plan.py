"""Read-only MT5 chart levels from the existing research planners."""

from datetime import datetime, timezone
import json
from math import isfinite
from pathlib import Path

from analysis.trade_plan import PlanningInputs, build_trade_plan, structural_targets
from dashboard.mt5_account_profile import read_broker_profiles
from dashboard.scalp_research import read_scalp_status

PROFILE_PATH = Path(__file__).resolve().parents[1] / "config" / "mt5_demo_profile.json"


def _line(method, status, expires=0, entry=0, stop=0, targets=()):
    levels = [float(entry), float(stop), *(float(target) for target in targets)]
    levels.extend([0] * (5 - len(levels)))
    if status == "READY" and not all(isfinite(value) and value > 0 for value in levels[:2 + len(targets)]):
        return _line(method, "NO_PLAN")
    return "|".join(map(str, ("plan_levels", method, status, expires, *levels))) + "\n"


def _mtf_levels(analysis, review, files):
    if review.get("decision") != "CANDIDATE":
        return _line("MTF", "NO_CANDIDATE")
    symbol = review["symbol"].replace("/", "")
    try:
        config = json.loads(PROFILE_PATH.read_text(encoding="utf-8"))
        profiles = read_broker_profiles(files)["profiles"]
        broker = next((row for row in profiles if row["symbol"] == symbol), {})
        if broker.get("state") != "OBSERVED_REVIEW_REQUIRED" or broker.get("account_currency") != "USD":
            return _line("MTF", "PROFILE")
        if config.get("commission_verified") is not True:
            return _line("MTF", "COST")
        spread = broker["ask"] - broker["bid"]
        inputs = PlanningInputs.from_mapping({
            "equity": broker["equity"], "free_margin": broker["free_margin"],
            "risk_pct": min(config["risk_per_trade_pct"], config["daily_loss_limit_pct"]),
            "margin_per_lot": broker["estimated_min_lot_margin"] / broker["volume_min"],
            "min_lots": broker["volume_min"], "max_lots": broker["volume_max"],
            "lot_step": broker["volume_step"], "tick_size": broker["tick_size"],
            "tick_value_per_lot": broker["tick_value"], "spread_price": spread,
            "round_trip_slippage_price": spread * config["round_trip_slippage_spreads_assumed"],
            "round_trip_commission_per_lot": config["commission_per_lot_round_trip"],
            "min_stop_distance_price": max(broker["stops_level"] * broker["point"], broker["tick_size"]),
            "account_currency": broker["account_currency"], "account_mode": broker["account_margin_mode"],
        })
        targets = structural_targets(analysis, review["entry_zone"], review["direction"])
        plan = build_trade_plan(review, inputs, targets)
        if plan["decision"] != "HYPOTHETICAL_PLAN":
            return _line("MTF", plan["reason_codes"][0])
        expires = int(datetime.fromisoformat(review["expires_utc"]).timestamp())
        return _line("MTF", "READY", expires, plan["reference_entry"], plan["stop_price"],
                     tuple(leg["target"] for leg in plan["allocations"]))
    except (OSError, ValueError, KeyError, ArithmeticError, TypeError):
        return _line("MTF", "PROFILE")


def _scalp_levels(files):
    """Expose the separately evaluated BTCUSD S/R plan for one M1 decision window."""
    scalp = read_scalp_status(files)
    candidate = scalp.get("snr_scalp") or {}
    if candidate.get("state") != "CANDIDATE":
        return _line("SNR", candidate.get("state") or scalp.get("state") or "DATA_WAIT")
    try:
        closed = datetime.fromisoformat(candidate["candle_closed_utc"])
        expires = int(closed.timestamp()) + 60
        if datetime.now(timezone.utc).timestamp() >= expires:
            return _line("SNR", "EXPIRED")
        plan = candidate["plan"]
        return _line("SNR", "READY", expires, plan["entry"], plan["sl"], (plan["tp"],))
    except (ValueError, KeyError, ArithmeticError, TypeError):
        return _line("SNR", "NO_PLAN")


def indicator_plan_lines(analysis, review, files):
    lines = _mtf_levels(analysis, review, files)
    if review.get("symbol") == "BTC/USD":
        lines += _scalp_levels(files)
    return lines
