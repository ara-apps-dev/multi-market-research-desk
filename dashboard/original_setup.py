"""Read-only details from the existing broker entry review and trade planner."""

from pathlib import Path

from analysis.local_qwen import REASONS
from execution.demo_pilot import build_intent

SYMBOLS = ("BTCUSD", "XAUUSD")


def _details(row):
    review = row.get("review") or {}
    plan = row.get("plan") or {}
    legs = plan.get("allocations") or []
    codes = plan.get("reason_codes") or review.get("reason_codes") or []
    messages = [REASONS.get(code, code.replace("_", " ").capitalize()) for code in codes]
    if not messages and row.get("reason"):
        messages = [row["reason"].replace("_", " ").capitalize()]
    return {
        "symbol": row["symbol"],
        "state": row["state"],
        "direction": review.get("direction"),
        "setup": review.get("setup"),
        "trigger": review.get("trigger"),
        "asof_utc": review.get("asof_utc"),
        "entry_zone": review.get("entry_zone"),
        "invalidation": review.get("invalidation"),
        "stop": plan.get("stop_price"),
        "break_even": plan.get("break_even"),
        "allocation_mode": plan.get("allocation_mode"),
        "targets": [{key: leg[key] for key in ("label", "target", "lots", "net_rr")} for leg in legs],
        "demo_order": {"target": row["target_price"], "lots": row["volume"]} if row["state"] == "PLAN" else None,
        "reasons": messages,
    }


def read_original_setups(mt5_files):
    plans = []
    for symbol in SYMBOLS:
        if mt5_files is not None:
            try:
                plans.append(_details(build_intent(symbol, Path(mt5_files))))
                continue
            except (OSError, ValueError, KeyError, TypeError, ArithmeticError, RuntimeError):
                reason = "Feed tertutup atau profil broker belum dapat diverifikasi."
        else:
            reason = "Feed MT5 belum terhubung."
        plans.append({"symbol": symbol, "state": "UNAVAILABLE", "reasons": [reason]})
    return {"method": "MTF_STAGE9_STAGE10", "read_only": True, "setups": plans}
