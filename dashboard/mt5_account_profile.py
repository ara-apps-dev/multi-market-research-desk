"""Read-only account and broker-symbol profile exported by ResearchFeedExporter."""

import csv
import json
from datetime import datetime, timezone
import math
from pathlib import Path

EXPECTED_FIELDS = {
    "schema", "collected_utc_epoch", "account_mode", "account_server",
    "account_currency", "account_login", "balance", "equity", "free_margin", "leverage", "account_margin_mode",
    "account_trade_allowed", "terminal_trade_allowed", "symbol", "symbol_trade_mode", "digits", "point",
    "contract_size", "tick_size", "tick_value", "volume_min", "volume_max",
    "volume_step", "stops_level", "order_mode", "execution_mode", "filling_mode",
    "bid", "ask", "spread_points",
}
EXPECTED_SYMBOLS = ("BTCUSD", "XAUUSD")
MAX_PROFILE_AGE_SECONDS = 20


def _read_one(mt5_files, expected_symbol, now=None):
    path = Path(mt5_files) / f"broker_profile_{expected_symbol}.csv"
    if not path.is_file():
        return {"symbol": expected_symbol, "state": "MISSING", "reasons": ["Profil belum diekspor MT5."]}
    try:
        with path.open("r", encoding="utf-8", newline="") as stream:
            reader = csv.DictReader(stream)
            if set(reader.fieldnames or ()) != EXPECTED_FIELDS:
                raise ValueError("Kolom profil broker tidak cocok.")
            rows = list(reader)
        if len(rows) != 1:
            raise ValueError("Profil harus berisi tepat satu baris terbaru.")
        row = rows[0]
        if row["schema"] != "mt5-broker-profile-v1" or row["symbol"] != expected_symbol:
            raise ValueError("Versi profil atau simbol tidak cocok.")
        numeric = ("balance", "equity", "free_margin", "point", "contract_size", "tick_size", "tick_value",
                   "volume_min", "volume_max", "volume_step", "bid", "ask")
        values = {key: float(row[key]) for key in numeric}
        if not all(math.isfinite(value) for value in values.values()):
            raise ValueError("Profil berisi nilai angka yang tidak valid.")
        collected_epoch = int(row["collected_utc_epoch"])
        current = now or datetime.now(timezone.utc)
        age = current.timestamp() - collected_epoch
        if age < -5:
            raise ValueError("Waktu profil dari masa depan.")
        reasons = []
        if age > MAX_PROFILE_AGE_SECONDS:
            reasons.append("Profil akun/simbol sudah kedaluwarsa.")
        if row["account_mode"] != "DEMO":
            reasons.append("Akun bukan DEMO atau mode tidak diketahui.")
        try:
            account_login = int(row["account_login"])
        except (ValueError, TypeError) as exc:
            raise ValueError("ID akun MT5 tidak valid.") from exc
        if account_login <= 0:
            reasons.append("ID akun MT5 tidak valid.")
        if row["account_margin_mode"] not in ("HEDGING", "NETTING"):
            reasons.append("Mode margin akun belum didukung/terverifikasi.")
        if row["account_trade_allowed"] != "1":
            reasons.append("Izin trading akun MT5 tidak aktif.")
        if row["terminal_trade_allowed"] != "1":
            reasons.append("Izin Algo Trading terminal MT5 nonaktif; order manual mungkin tetap bisa.")
        if values["balance"] <= 0 or values["equity"] <= 0:
            reasons.append("Balance atau equity tidak valid.")
        if values["point"] <= 0 or values["contract_size"] <= 0 or values["tick_size"] <= 0 or values["tick_value"] <= 0:
            reasons.append("Spesifikasi point/contract/tick tidak lengkap.")
        if values["volume_min"] <= 0 or values["volume_step"] <= 0 or values["volume_max"] < values["volume_min"]:
            reasons.append("Batas volume broker tidak valid.")
        if values["bid"] <= 0 or values["ask"] < values["bid"]:
            reasons.append("Bid/ask tidak valid.")
        spread = int(row["spread_points"])
        if spread < 0:
            reasons.append("Spread tidak tersedia.")
        settings_path = Path(__file__).resolve().parent.parent / "config" / "mt5_demo_profile.json"
        settings = json.loads(settings_path.read_text(encoding="utf-8"))
        if settings.get("schema") != "mt5-demo-risk-profile-v1":
            raise ValueError("Profil risiko demo tidak cocok.")
        if account_login != int(settings.get("account_login_expected", 0)):
            reasons.append("ID akun berbeda dari allowlist DEMO lokal.")
        if row["account_server"] != settings.get("account_server_expected"):
            reasons.append("Server akun berbeda dari allowlist DEMO lokal.")
        if expected_symbol not in settings.get("allowed_symbols", []):
            reasons.append("Simbol belum diizinkan oleh profil risiko demo.")
        risk_pct = float(settings["risk_per_trade_pct"])
        spread_price = values["ask"] - values["bid"]
        value_per_price_per_lot = values["tick_value"] / values["tick_size"]
        min_lot_spread_cost = spread_price * value_per_price_per_lot * values["volume_min"]
        risk_budget = values["equity"] * risk_pct / 100
        mid_price = (values["ask"] + values["bid"]) / 2
        estimated_min_lot_margin = (values["contract_size"] * mid_price * values["volume_min"]
                                    / max(int(row["leverage"]), 1))
        return {
            "symbol": expected_symbol,
            "state": "BLOCKED" if reasons else "OBSERVED_REVIEW_REQUIRED",
            "collected_at_utc": datetime.fromtimestamp(collected_epoch, timezone.utc).isoformat(),
            "age_seconds": round(age, 1),
            "account_mode": row["account_mode"],
            "account_server": row["account_server"],
            "account_currency": row["account_currency"],
            "account_login": account_login,
            "balance": values["balance"], "equity": values["equity"],
            "free_margin": values["free_margin"],
            "leverage": int(row["leverage"]),
            "account_margin_mode": row["account_margin_mode"],
            "account_trade_allowed": row["account_trade_allowed"] == "1",
            "terminal_trade_allowed": row["terminal_trade_allowed"] == "1",
            "symbol_trade_mode": int(row["symbol_trade_mode"]),
            "digits": int(row["digits"]), "point": values["point"],
            "contract_size": values["contract_size"],
            "tick_size": values["tick_size"], "tick_value": values["tick_value"],
            "volume_min": values["volume_min"], "volume_max": values["volume_max"],
            "volume_step": values["volume_step"], "stops_level": int(row["stops_level"]),
            "order_mode": int(row["order_mode"]), "execution_mode": int(row["execution_mode"]),
            "filling_mode": int(row["filling_mode"]), "bid": values["bid"],
            "ask": values["ask"], "spread_points": spread,
            "risk_cap_pct": risk_pct,
            "risk_budget": round(risk_budget, 8),
            "min_lot_spread_cost": round(min_lot_spread_cost, 8),
            "min_lot_spread_vs_risk_budget_pct": (round(100 * min_lot_spread_cost / risk_budget, 2)
                                                   if risk_budget > 0 else None),
            "estimated_min_lot_margin": round(estimated_min_lot_margin, 8),
            "min_lot_exceeds_risk_budget": min_lot_spread_cost > risk_budget,
            "reasons": reasons,
        }
    except (OSError, ValueError, KeyError, TypeError, OverflowError) as exc:
        return {"symbol": expected_symbol, "state": "BLOCKED", "reasons": [str(exc)]}


def read_broker_profiles(mt5_files, now=None, *, include_private=False):
    profiles = [_read_one(mt5_files, symbol, now) for symbol in EXPECTED_SYMBOLS]
    reasons = [f"{p['symbol']}: {reason}" for p in profiles for reason in p.get("reasons", [])]
    good = [p for p in profiles if p.get("state") == "OBSERVED_REVIEW_REQUIRED"]
    if len(good) == len(EXPECTED_SYMBOLS):
        fingerprints = {(p["account_login"], p["account_server"], p["account_mode"], p["account_currency"], p["leverage"], p["account_margin_mode"]) for p in good}
        if len(fingerprints) != 1:
            reasons.append("Dua simbol tidak berasal dari profil akun/server yang sama.")
    reasons.extend([
        "Properti komisi, slippage, dan aturan fill tetap perlu diperiksa untuk pilot.",
        "Validasi ini bersifat observasi; status broker belum dapat dinyatakan PASSED.",
    ])
    report_state = "OBSERVED_REVIEW_REQUIRED" if len(good) == len(EXPECTED_SYMBOLS) and len({(p.get("account_login"), p.get("account_server"), p.get("account_mode"), p.get("account_currency"), p.get("leverage"), p.get("account_margin_mode")) for p in good}) == 1 else "BLOCKED"
    if not include_private:
        for profile in profiles:
            profile.pop("account_login", None)
    return {
        "state": report_state,
        "final_broker_validation_passed": False,
        "orders_enabled": False,
        "profiles": profiles,
        "reasons": reasons,
    }
