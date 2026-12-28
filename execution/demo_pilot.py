"""Deterministic FBS DEMO pilot intent publisher; never submits broker orders."""
from __future__ import annotations

import argparse
import csv
from datetime import datetime, timezone
import hashlib
import json
import math
import os
from pathlib import Path
import tempfile
import time

import pandas as pd

from analysis.entry_review import review_entry
from analysis.mtf import MTFContext, MTF_TIMEFRAMES, TF_MS, empty_frame
from analysis.stage8 import analyze_context, build_diagnostic
from analysis.trade_plan import PlanningInputs, build_trade_plan, structural_targets
from dashboard.mt5_account_profile import read_broker_profiles
from dashboard.multi_source import read_mt5_history
from execution.demo_journal import record_intent
from market_data.storage import OHLCV_COLUMNS, normalize_ohlcv

ROOT = Path(__file__).resolve().parents[1]
SCHEMA = "demo-pilot-intent-v1"
INTENT_NAME = "demo_pilot_intent.csv"
FRAMES = {"1h": "H1", "15m": "M15", "5m": "M5", "1m": "M1"}


def _epoch(iso: str) -> int:
    stamp = datetime.fromisoformat(iso)
    if stamp.tzinfo is None:
        raise ValueError("Intent harus memakai waktu dengan zona.")
    return int(stamp.timestamp())


def _write_intent(files_dir: Path, row: dict) -> None:
    files_dir = files_dir.resolve(strict=True)
    if files_dir.name != "Files" or files_dir.parent.name != "MQL5":
        raise ValueError("Intent hanya boleh ditulis ke folder terminal MQL5/Files.")
    dest = files_dir / INTENT_NAME
    if dest.is_symlink():
        raise ValueError("File intent tidak boleh berupa symlink.")
    fields = ["schema", "state", "intent_id", "account_login", "account_server",
              "mode", "symbol", "direction", "written_epoch", "asof_epoch",
              "expires_epoch", "volume", "entry_low", "entry_high", "reference_entry",
              "stop_price", "target_price", "risk_budget", "candidate_id"]
    with tempfile.NamedTemporaryFile("w", encoding="ascii", newline="", dir=files_dir,
                                     prefix=".demo-intent-", delete=False) as stream:
        temp = Path(stream.name)
        writer = csv.DictWriter(stream, fieldnames=fields, lineterminator="\n")
        writer.writeheader()
        writer.writerow({key: row.get(key, "") for key in fields})
        stream.flush()
        os.fsync(stream.fileno())
    if dest.is_symlink():
        temp.unlink(missing_ok=True)
        raise ValueError("File intent berubah menjadi symlink.")
    os.replace(temp, dest)


def _context(symbol: str, files_dir: Path):
    path = files_dir / f"research_feed_{symbol}.csv"
    history = read_mt5_history(path)
    now_ms = int(datetime.now(timezone.utc).timestamp() * 1000)
    frames = {}
    for tf in MTF_TIMEFRAMES:
        rows = history.get(FRAMES[tf], [])
        frame = pd.DataFrame([
            {"timestamp": row["open_epoch"] * 1000, "open": row["open"],
             "high": row["high"], "low": row["low"], "close": row["close"],
             "volume": row["tick_volume"]}
            for row in rows
            if row["open_epoch"] * 1000 + TF_MS[tf] <= now_ms
        ], columns=OHLCV_COLUMNS)
        frames[tf] = normalize_ohlcv(frame) if not frame.empty else empty_frame()
    return MTFContext(symbol, now_ms, f"MT5:{symbol}", frames)


def build_intent(symbol: str, files_dir: Path, settings_path: Path | None = None) -> dict:
    settings_path = settings_path or ROOT / "config" / "mt5_demo_profile.json"
    settings = json.loads(settings_path.read_text(encoding="utf-8"))
    if settings.get("schema") != "mt5-demo-risk-profile-v1":
        raise ValueError("Profil DEMO tidak valid.")
    if symbol not in settings.get("allowed_symbols", []):
        raise ValueError("Simbol tidak ada di allowlist DEMO.")
    profiles = {item["symbol"]: item for item in read_broker_profiles(files_dir, include_private=True).get("profiles", [])}
    profile = profiles.get(symbol)
    if not profile or "account_login" not in profile:
        raise ValueError("Profil broker v1.30 belum terbaca; segarkan ResearchFeedExporter.")
    if profile["account_login"] != int(settings["account_login_expected"]):
        raise ValueError("ID akun tidak cocok dengan allowlist DEMO.")
    if profile["account_server"] != settings["account_server_expected"] or profile["account_mode"] != "DEMO":
        raise ValueError("Mode atau server akun tidak cocok dengan profil DEMO.")
    if profile.get("age_seconds", 1e9) > 20:
        raise ValueError("Profil broker basi.")
    context = _context(symbol, files_dir)
    if context.is_partial() or any(len(context.frames[tf]) < 100 for tf in MTF_TIMEFRAMES):
        raise ValueError("Candle broker basi atau riwayat MTF kurang dari 100 candle.")
    m1 = context.frames["1m"].iloc[-1]
    if (now_ms := int(datetime.now(timezone.utc).timestamp() * 1000)) - (int(m1.timestamp) + 60_000) > 120_000:
        raise ValueError("Candle broker M1 basi.")

    analysis = analyze_context(context)
    review = build_diagnostic(analysis)["entry_review"]
    now_epoch = int(time.time())
    result = {"schema": SCHEMA, "state": "WAIT", "symbol": symbol,
              "account_login": profile["account_login"], "account_server": profile["account_server"],
              "mode": "DEMO", "direction": review.get("direction") or "NONE",
              "written_epoch": now_epoch, "asof_epoch": _epoch(review["asof_utc"]),
              "expires_epoch": now_epoch + 10, "volume": 0, "entry_low": 0,
              "entry_high": 0, "reference_entry": 0, "stop_price": 0,
              "target_price": 0, "risk_budget": 0, "candidate_id": "", "review": review}
    if review.get("decision") != "CANDIDATE":
        result["reason"] = ",".join(review.get("reason_codes", [])) or "NO_CANDIDATE"
        return result

    commission = settings.get("commission_per_lot_round_trip")
    if (settings.get("commission_verified") is not True
            or isinstance(commission, bool)
            or not isinstance(commission, (int, float))
            or not math.isfinite(commission)
            or commission < 0):
        result["reason"] = "COMMISSION_NOT_VERIFIED"
        return result

    risk_pct = min(float(settings["risk_per_trade_pct"]), float(settings["daily_loss_limit_pct"]))
    spread = max(0.0, float(profile["ask"]) - float(profile["bid"]))
    inputs = PlanningInputs.from_mapping({
        "equity": profile["equity"], "risk_pct": risk_pct,
        "free_margin": profile["free_margin"],
        "margin_per_lot": profile["estimated_min_lot_margin"] / profile["volume_min"],
        "min_lots": profile["volume_min"], "max_lots": profile["volume_max"],
        "lot_step": profile["volume_step"], "tick_size": profile["tick_size"],
        "tick_value_per_lot": profile["tick_value"], "spread_price": spread,
        "round_trip_slippage_price": spread,
        "round_trip_commission_per_lot": float(commission),
        "min_stop_distance_price": max(profile["stops_level"] * profile["point"], profile["tick_size"]),
        "account_currency": profile["account_currency"], "account_mode": profile["account_margin_mode"],
    })
    targets = structural_targets(analysis, review["entry_zone"], review["direction"])
    plan = build_trade_plan(review, inputs, targets)
    result["plan"] = plan
    if plan.get("decision") != "HYPOTHETICAL_PLAN":
        result["reason"] = ",".join(plan.get("reason_codes", [])) or "NO_VALID_PLAN"
        return result
    leg = plan["allocations"][0]
    expires = min(now_epoch + 10, _epoch(review["expires_utc"]))
    intent_id = hashlib.sha256(f'{symbol}|{review["candidate_id"]}'.encode()).hexdigest()[:24]
    result.update(state="PLAN", intent_id=intent_id, expires_epoch=expires,
                  volume=float(leg["lots"]), entry_low=float(plan["entry_zone"]["lower"]),
                  entry_high=float(plan["entry_zone"]["upper"]),
                  reference_entry=float(plan["reference_entry"]),
                  stop_price=float(plan["stop_price"]), target_price=float(leg["target"]),
                  risk_budget=float(inputs.equity * inputs.risk_pct / 100),
                  candidate_id=review["candidate_id"])
    return result


def publish_once(symbol: str, files_dir: Path) -> dict:
    if symbol == "BOTH":
        available, errors = [], []
        for item in ("BTCUSD", "XAUUSD"):
            try:
                available.append(build_intent(item, files_dir))
            except (OSError, ValueError, KeyError, TypeError, ArithmeticError, RuntimeError) as exc:
                errors.append(f"{item}:{exc}")
        plans = [item for item in available if item.get("state") == "PLAN"]
        if plans:
            intent = max(plans, key=lambda item: (
                float(item.get("review", {}).get("stage8_quality_score") or 0),
                int(item.get("asof_epoch", 0))))
        elif available:
            intent = available[0]
        else:
            now = int(time.time())
            intent = {"schema": SCHEMA, "state": "WAIT", "intent_id": "",
                      "account_login": 0, "account_server": "", "mode": "DEMO",
                      "symbol": "BTCUSD", "direction": "NONE", "written_epoch": now,
                      "asof_epoch": now, "expires_epoch": now + 5, "volume": 0,
                      "entry_low": 0, "entry_high": 0, "reference_entry": 0,
                      "stop_price": 0, "target_price": 0, "risk_budget": 0,
                      "candidate_id": "", "reason": "; ".join(errors)}
    else:
        intent = build_intent(symbol, files_dir)
    _write_intent(files_dir, intent)
    record_intent(intent)
    return {key: value for key, value in intent.items() if key not in ("review", "plan")}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("symbol", choices=("BTCUSD", "XAUUSD", "BOTH"))
    parser.add_argument("--mt5-files", type=Path, required=True)
    parser.add_argument("--watch", action="store_true")
    parser.add_argument("--interval", type=int, default=5)
    args = parser.parse_args(argv)
    if args.interval < 2 or args.interval > 60:
        parser.error("--interval harus antara 2 dan 60 detik")
    while True:
        try:
            print(json.dumps(publish_once(args.symbol, args.mt5_files)), flush=True)
        except (OSError, ValueError, KeyError, TypeError, ArithmeticError, RuntimeError) as exc:
            print(json.dumps({"state": "BLOCKED", "symbol": args.symbol,
                              "reason": str(exc), "orders_emitted": False}), flush=True)
        if not args.watch:
            return 0
        time.sleep(args.interval)


if __name__ == "__main__":
    raise SystemExit(main())
