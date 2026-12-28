"""Read-only BTC/USD and XAU/USD public-versus-MT5 price comparison."""

import argparse
import csv
from datetime import datetime, timedelta, timezone
import hashlib
import json
import math
from pathlib import Path
import ssl
from urllib.request import Request, urlopen

import certifi

from analysis.fresh_market import FreshMarket

TIMEFRAMES = {"M1": 60, "M5": 300, "M15": 900, "H1": 3600}
MAX_PUBLIC_PRICE_AGE_SECONDS = 90
MAX_RESPONSE_BYTES = 32_768


def read_mt5_feed(path):
    """Read exported history and return each timeframe's latest closed bar."""
    history = read_mt5_history(path)
    if not history:
        raise ValueError(f"Feed MT5 kosong: {path}")
    return {tf: bars[-1] for tf, bars in history.items() if bars}


def read_mt5_history(path, max_bars=600):
    """Read bounded closed-candle history per timeframe without writing data."""
    expected = {
        "source", "symbol", "timeframe", "bar_open_server_time",
        "collected_utc_epoch", "server_utc_offset_seconds", "open", "high",
        "low", "close", "tick_volume", "spread_points",
    }
    with Path(path).open("r", encoding="utf-8", newline="") as stream:
        reader = csv.DictReader(stream)
        if set(reader.fieldnames or ()) != expected:
            raise ValueError(f"Kolom feed MT5 tidak cocok: {path}")
        rows = list(reader)
    if not rows:
        raise ValueError(f"Feed MT5 kosong: {path}")

    normalized = {}
    for row in rows:
        symbol = row["symbol"]
        tf = row["timeframe"]
        if tf not in TIMEFRAMES:
            raise ValueError(f"Timeframe tidak dikenal: {tf}")
        collected = datetime.fromtimestamp(int(row["collected_utc_epoch"]), timezone.utc)
        server_open = datetime.strptime(row["bar_open_server_time"], "%Y.%m.%d %H:%M:%S")
        open_utc = (server_open - timedelta(seconds=int(row["server_utc_offset_seconds"])))
        open_utc = open_utc.replace(tzinfo=timezone.utc)
        values = {key: float(row[key]) for key in ("open", "high", "low", "close")}
        if not all(math.isfinite(value) and value > 0 for value in values.values()):
            raise ValueError(f"OHLC tidak valid untuk {symbol} {tf}")
        period = TIMEFRAMES[tf]
        latest_expected = int(collected.timestamp() // period) * period - period
        state = "OK" if int(open_utc.timestamp()) == latest_expected else (
            "STALE" if int(open_utc.timestamp()) < latest_expected else "FUTURE"
        )
        normalized.setdefault(tf, []).append({
            "source": row["source"], "symbol": symbol, "timeframe": tf,
            "open_utc": open_utc.isoformat(), "open_epoch": int(open_utc.timestamp()),
            "bar_close_utc": (open_utc + timedelta(seconds=period)).isoformat(),
            "collected_utc": collected.isoformat(), "state": state,
            **values, "tick_volume": int(row["tick_volume"]),
            "spread_points": int(row["spread_points"]),
        })
    for tf, bars in normalized.items():
        # MT5 exports oldest-to-newest. Keep the latest record for any repeated bar.
        by_open = {bar["open_epoch"]: bar for bar in bars}
        bars = [by_open[key] for key in sorted(by_open)][-max_bars:]
        latest = bars[-1]
        collected = datetime.fromisoformat(latest["collected_utc"])
        latest_expected = int(collected.timestamp() // TIMEFRAMES[tf]) * TIMEFRAMES[tf] - TIMEFRAMES[tf]
        latest["state"] = "OK" if latest["open_epoch"] == latest_expected else (
            "STALE" if latest["open_epoch"] < latest_expected else "FUTURE"
        )
        normalized[tf] = bars
    return normalized


def fetch_gold_spot():
    """Fetch no-key public XAU spot reference and preserve provider timestamp."""
    request = Request("https://api.gold-api.com/price/XAU", headers={"Accept": "application/json"})
    context = ssl.create_default_context(cafile=certifi.where())
    with urlopen(request, timeout=8, context=context) as response:
        if response.status != 200:
            raise RuntimeError(f"Gold API HTTP {response.status}")
        payload = response.read(MAX_RESPONSE_BYTES + 1)
    if len(payload) > MAX_RESPONSE_BYTES:
        raise RuntimeError("Gold API response too large")
    data = json.loads(payload)
    if data.get("symbol") != "XAU" or data.get("currency") != "USD":
        raise ValueError("Gold API returned a different instrument")
    price = float(data["price"])
    updated = datetime.fromisoformat(data["updatedAt"].replace("Z", "+00:00"))
    if not math.isfinite(price) or price <= 0 or updated.tzinfo is None:
        raise ValueError("Gold API price/timestamp invalid")
    age = (datetime.now(timezone.utc) - updated.astimezone(timezone.utc)).total_seconds()
    return {
        "source": "Gold API public spot", "symbol": "XAU/USD", "price": price,
        "updated_at_utc": updated.astimezone(timezone.utc).isoformat(),
        "age_seconds": round(age, 1),
        "state": "OK" if 0 <= age <= MAX_PUBLIC_PRICE_AGE_SECONDS else "STALE",
    }


def compare_btc(mt5_rows, public_context):
    comparisons = []
    public_map = {"M1": "1m", "M5": "5m", "M15": "15m", "H1": "1h"}
    for tf, key in public_map.items():
        broker = mt5_rows.get(tf)
        frame = public_context.frames[key]
        if broker is None or frame.empty:
            comparisons.append({"timeframe": tf, "state": "MISSING"})
            continue
        public = frame.iloc[-1]
        public_open = int(public["timestamp"]) // 1000
        aligned = broker["open_epoch"] == public_open
        public_close = float(public["close"])
        delta_bps = (broker["close"] / public_close - 1) * 10_000
        if broker["state"] != "OK":
            state = broker["state"]
        else:
            state = "ALIGNED" if aligned else "BAR_MISMATCH"
        comparisons.append({
            "timeframe": tf, "state": state, "bar_aligned": aligned,
            "broker_open_utc": broker["open_utc"],
            "public_open_utc": datetime.fromtimestamp(public_open, timezone.utc).isoformat(),
            "broker_close": broker["close"], "public_close": public_close,
            "close_delta_bps": round(delta_bps, 2),
        })
    return comparisons


def compare_gold(mt5_rows, public_spot):
    broker = mt5_rows.get("M1")
    broker_timeframes = [
        {"timeframe": tf, "state": row["state"], "bar_open_utc": row["open_utc"]}
        for tf, row in mt5_rows.items()
    ]
    timeframe_state = "OK" if all(row["state"] == "OK" for row in mt5_rows.values()) else "PARTIAL"
    if broker is None:
        return {"state": "MISSING_BROKER_M1", "broker_timeframes": broker_timeframes,
                "public": public_spot}
    broker_close = datetime.fromisoformat(broker["bar_close_utc"])
    public_updated = datetime.fromisoformat(public_spot["updated_at_utc"])
    time_delta = abs((broker_close - public_updated).total_seconds())
    price_delta = (broker["close"] / public_spot["price"] - 1) * 10_000
    if broker["state"] != "OK":
        state = broker["state"]
    elif public_spot["state"] != "OK":
        state = "PUBLIC_" + public_spot["state"]
    elif time_delta > MAX_PUBLIC_PRICE_AGE_SECONDS:
        state = "TIME_MISMATCH"
    else:
        state = "PRICE_CHECK"
    return {
        "state": state, "broker_source": broker["source"],
        "multi_timeframe_state": timeframe_state, "broker_timeframes": broker_timeframes,
        "broker_symbol": broker["symbol"], "broker_bar_open_utc": broker["open_utc"],
        "broker_bar_close_utc": broker["bar_close_utc"], "broker_close": broker["close"],
        "public": public_spot, "close_to_spot_delta_bps": round(price_delta, 2),
        "timestamp_difference_seconds": round(time_delta, 1),
    }


def build_comparison(mt5_files, public_btc_context=None):
    """Build a current read-only comparison for BTCUSD and XAUUSD."""
    mt5_files = Path(mt5_files)
    btc_rows = read_mt5_feed(mt5_files / "research_feed_BTCUSD.csv")
    xau_rows = read_mt5_feed(mt5_files / "research_feed_XAUUSD.csv")
    public_btc = public_btc_context or FreshMarket().context("BTC/USD")
    public_gold = fetch_gold_spot()
    exporter_path = Path(__file__).resolve().parent.parent / "mt5" / "ResearchFeedExporter.mq5"
    return {
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "scope": "read-only source comparison; no trade decision or order",
        "source_manifest": {
            "comparator_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
            "exporter_sha256": hashlib.sha256(exporter_path.read_bytes()).hexdigest(),
        },
        "btc_usd": {
            "broker_source": btc_rows["M1"]["source"],
            "public_source": "Kraken BTC/USD spot OHLC",
            "timeframes": compare_btc(btc_rows, public_btc),
        },
        "xau_usd": compare_gold(xau_rows, public_gold),
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mt5-files", type=Path, required=True,
                        help="Folder MQL5/Files containing research_feed_BTCUSD.csv and research_feed_XAUUSD.csv")
    args = parser.parse_args(argv)
    print(json.dumps(build_comparison(args.mt5_files), indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
