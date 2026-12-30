"""Separate, read-only BTCUSD continuation and S/R candle scalping research."""

from bisect import bisect_right
from datetime import datetime, timezone
import json
import math
from pathlib import Path

from dashboard.mt5_account_profile import MAX_PROFILE_AGE_SECONDS, read_broker_profiles
from dashboard.multi_source import read_mt5_history
from dashboard.scalp_replay import BE_AT_NET_R, MAX_HOLD_BARS, replay

SYMBOL = "BTCUSD"
PERIODS = {"M1": 60, "M5": 300, "M15": 900, "H1": 3600}
WINDOWS = {"M1": 6, "M5": 6, "M15": 8}
H1_WINDOW = 8
HISTORY_WINDOW = 60
DAILY_WINDOW = 24 * 60
NET_RR_MIN = 1.25
SNR_ZONE_LOOKBACK = 48
SNR_ZONE_HALF_ATR = 0.10
SNR_M1_ATR_BARS = 14
PROFILE = Path(__file__).resolve().parent.parent / "config" / "mt5_demo_profile.json"


def _utc(epoch):
    return datetime.fromtimestamp(epoch, timezone.utc).isoformat()


def _prepare(history, now):
    frames = {}
    closes = {}
    for label, seconds in PERIODS.items():
        rows = history.get(label, [])
        if any(row["symbol"] != SYMBOL or row["source"] != "MT5_BROKER" for row in rows):
            if label != "H1":
                raise ValueError("Simbol atau sumber candle tidak cocok.")
            rows = []
        frames[label] = [row for row in rows if row["open_epoch"] + seconds <= now]
        closes[label] = [row["open_epoch"] + seconds for row in frames[label]]
    return frames, closes


def _strong_close(bar, direction):
    size = bar["high"] - bar["low"]
    if size <= 0:
        return False
    if direction == "LONG":
        return bar["close"] - bar["open"] >= size / 3 and bar["high"] - bar["close"] <= size / 3
    return bar["open"] - bar["close"] >= size / 3 and bar["close"] - bar["low"] <= size / 3


def _trend(rows):
    values = [row["close"] for row in rows]
    old, recent = sum(values[:4]) / 4, sum(values[4:]) / 4
    return "LONG" if values[-1] > recent > old else "SHORT" if values[-1] < recent < old else "NETRAL"


def _h1_context(frames, closes, cutoff, m15, direction):
    period = PERIODS["H1"]
    times = closes["H1"]
    end = bisect_right(times, cutoff)
    expected = cutoff // period * period
    window = times[max(0, end - H1_WINDOW):end]
    if window != list(range(expected - (H1_WINDOW - 1) * period, expected + 1, period)):
        return {"h1_bias": None, "market_context": "UNAVAILABLE"}

    bias = _trend(frames["H1"][end - H1_WINDOW:end])
    context = "TRANSITION"
    if direction != "NETRAL" and direction == bias:
        context = "CONTINUATION"
    elif direction != "NETRAL" and bias != "NETRAL":
        last = m15[-1]["close"]
        breaks_structure = (
            last > max(row["high"] for row in m15[:-1]) if direction == "LONG"
            else last < min(row["low"] for row in m15[:-1])
        )
        if breaks_structure:
            context = "REVERSAL"
    return {"h1_bias": bias, "market_context": context}


def _pattern(frames, closes, cutoff):
    tails = {}
    for label, size in WINDOWS.items():
        times = closes[label]
        end = bisect_right(times, cutoff)
        if end < size or times[end - 1] != cutoff // PERIODS[label] * PERIODS[label]:
            return {"state": "DATA_WAIT", "reason": f"Candle {label} belum lengkap atau kedaluwarsa."}
        if times[end - 1] - times[end - size] != (size - 1) * PERIODS[label] or any(
            b - a != PERIODS[label] for a, b in zip(times[end - size:end - 1], times[end - size + 1:end])
        ):
            return {"state": "DATA_WAIT", "reason": f"Ada gap di candle {label} yang dipakai."}
        tails[label] = frames[label][end - size:end]

    m15 = tails["M15"]
    direction = _trend(m15)
    result = {"state": "WAIT", "m15_bias": direction, "m5_setup": "WAIT", "m1_trigger": "WAIT"}
    result.update(_h1_context(frames, closes, cutoff, m15, direction))
    if direction == "NETRAL":
        return result | {"reason": "Arah M15 belum konsisten."}

    m5 = tails["M5"]
    m1 = tails["M1"]
    previous, last = m1[-2:]
    micro_high = max(row["high"] for row in m1[:-1])
    micro_low = min(row["low"] for row in m1[:-1])
    if direction == "LONG":
        pullback = any(row["close"] < row["open"] for row in m5[-3:])
        holds = min(row["low"] for row in m5[-3:]) >= min(row["low"] for row in m5[:3])
        stop, target = min(last["low"], micro_low), max(row["high"] for row in m5)
        breakout = last["close"] > micro_high
        reclaim = last["low"] < micro_low and last["close"] > max(micro_low, previous["close"])
        break_level, reclaim_level = micro_high, micro_low
    else:
        pullback = any(row["close"] > row["open"] for row in m5[-3:])
        holds = max(row["high"] for row in m5[-3:]) <= max(row["high"] for row in m5[:3])
        stop, target = max(last["high"], micro_high), min(row["low"] for row in m5)
        breakout = last["close"] < micro_low
        reclaim = last["high"] > micro_high and last["close"] < min(micro_high, previous["close"])
        break_level, reclaim_level = micro_low, micro_high
    if not (pullback and holds):
        return result | {"reason": "Pullback M5 yang menjaga struktur belum terbentuk."}
    result["m5_setup"] = "PULLBACK"
    if not (breakout or reclaim):
        return result | {"reason": "Tunggu breakout atau sweep-reclaim searah M15 dari candle M1 tertutup."}
    return result | {
        "state": "PATTERN", "m1_trigger": "BREAKOUT" if breakout else "SWEEP_RECLAIM",
        "direction": direction, "trigger_level": break_level if breakout else reclaim_level,
        "trigger_close": last["close"], "strong_close": _strong_close(last, direction),
        "reference_stop": stop, "reference_target": target,
        "candle_closed_utc": _utc(cutoff),
    }


def _evaluate_cost(pattern, quote, profile, *, reference_bid=None):
    failed = {"state": "COST_WAIT", "reason": "Kutipan DEMO atau asumsi biaya belum dapat diverifikasi."}
    if (quote.get("state") != "OBSERVED_REVIEW_REQUIRED" or quote.get("account_mode") != "DEMO"
            or not 0 <= quote.get("age_seconds", -1) <= MAX_PROFILE_AGE_SECONDS
            or profile.get("commission_verified") is not True):
        return failed
    try:
        commission = float(profile["commission_per_lot_round_trip"])
        slippage = float(profile["round_trip_slippage_spreads_assumed"])
        if not all(math.isfinite(value) and value >= 0 for value in (commission, slippage)):
            return failed
        d = 1 if pattern["direction"] == "LONG" else -1
        bid, ask = quote["bid"], quote["ask"]
        spread = ask - bid
        reference_price = max(bid, pattern["trigger_close"]) if d == 1 else min(bid, pattern["trigger_close"])
        if reference_bid is not None:
            reference_price = reference_bid
        stop = pattern["reference_stop"]
        target = pattern["reference_target"]
        gross_risk = d * (reference_price - stop)
        gross_reward = d * (target - reference_price)
        min_stop = quote["stops_level"] * quote["point"]
        if gross_risk <= 0 or gross_reward <= 0 or min(d * (bid - stop), d * (target - bid)) < min_stop:
            return {"state": "FILTERED", "reason": "Harga sudah melewati target atau jarak stop/target terlalu sempit."}
        price_value = quote["tick_value"] / quote["tick_size"]
        cost = spread * (1 + slippage) + commission / price_value
        risk = gross_risk + cost
        rr = (gross_reward - cost) / risk
        min_lot_risk = risk * price_value * quote["volume_min"]
        metrics = {"net_rr": round(rr, 2), "spread_price": round(spread, 4),
                   "min_lot_estimated_risk_usd": round(min_lot_risk, 3)}
        if rr < NET_RR_MIN:
            return metrics | {"state": "FILTERED", "reason": "R:R setelah estimasi biaya di bawah 1,25."}
        if min_lot_risk > quote["risk_budget"] or quote["estimated_min_lot_margin"] > quote["free_margin"]:
            return metrics | {"state": "FILTERED", "reason": "Lot minimum melewati anggaran risiko atau perkiraan margin."}
    except (KeyError, ArithmeticError, TypeError, ValueError):
        return failed
    plan = {
        "sign": d, "entry": reference_price, "sl": stop,
        "tp": reference_price + d * (cost + NET_RR_MIN * risk),
        "be": reference_price + d * cost,
        "be_trigger": reference_price + d * (cost + BE_AT_NET_R * risk),
        "cost": cost, "value_at_min_lot": price_value * quote["volume_min"],
        "max_hold_bars": MAX_HOLD_BARS,
    }
    return metrics | {"state": "CANDIDATE", "plan": plan,
                      "reason": "Pola dan estimasi biaya lolos untuk simulasi scalping."}


def _evaluate_selective(pattern, quote, profile, *, reference_bid=None):
    if pattern.get("market_context") == "UNAVAILABLE":
        return {"state": "FILTERED", "reason": "Jalur selektif menunggu data H1 yang cukup."}
    if pattern.get("market_context") != "CONTINUATION":
        return {"state": "FILTERED", "reason": "Jalur selektif hanya menerima continuation searah H1 dan M15."}
    if not pattern.get("strong_close"):
        return {"state": "FILTERED", "reason": "Pemicu M1 muncul, tetapi penutupannya belum cukup kuat searah setup."}
    return _evaluate_cost(pattern, quote, profile, reference_bid=reference_bid)


def _snr_candle(previous, last):
    """Closed M1 rejection candles used only by the separate S/R research path."""
    body = abs(last["close"] - last["open"])
    span = last["high"] - last["low"]
    if span <= 0 or body <= 0:
        return None
    upper_wick = last["high"] - max(last["open"], last["close"])
    lower_wick = min(last["open"], last["close"]) - last["low"]
    bullish_engulf = (previous["close"] < previous["open"] and last["close"] > last["open"]
                      and last["open"] <= previous["close"] and last["close"] >= previous["open"])
    bearish_engulf = (previous["close"] > previous["open"] and last["close"] < last["open"]
                      and last["open"] >= previous["close"] and last["close"] <= previous["open"])
    hammer = (last["close"] > last["open"] and lower_wick >= 2 * body
              and upper_wick <= body and last["close"] >= last["low"] + 0.65 * span)
    shooting_star = (last["close"] < last["open"] and upper_wick >= 2 * body
                     and lower_wick <= body and last["close"] <= last["low"] + 0.35 * span)
    if bullish_engulf:
        return "BULLISH_ENGULFING"
    if hammer:
        return "HAMMER_REJECTION"
    if bearish_engulf:
        return "BEARISH_ENGULFING"
    if shooting_star:
        return "SHOOTING_STAR_REJECTION"
    return None


def _snr_levels(m15):
    """Confirmed M15 swing levels, clustered into simple support/resistance bands."""
    if len(m15) < 9:
        return [], None
    tail = m15[-SNR_ZONE_LOOKBACK:]
    ranges = [bar["high"] - bar["low"] for bar in tail[-SNR_M1_ATR_BARS:]]
    atr = sum(ranges) / len(ranges) if ranges else 0.0
    if atr <= 0:
        return [], None
    lows, highs = [], []
    for i in range(2, len(tail) - 2):
        row = tail[i]
        before, after = tail[i - 2:i], tail[i + 1:i + 3]
        if row["low"] <= min(x["low"] for x in before + after):
            lows.append((row["low"], i))
        if row["high"] >= max(x["high"] for x in before + after):
            highs.append((row["high"], i))

    levels = []
    half = max(atr * SNR_ZONE_HALF_ATR, atr * 0.05)
    for side, pivots in (("SUPPORT", lows), ("RESISTANCE", highs)):
        groups = []
        for price, index in sorted(pivots):
            group = next((g for g in groups if abs(price - g["price"]) <= atr * 0.25), None)
            if group is None:
                groups.append({"side": side, "prices": [price], "indices": [index], "price": price})
            else:
                group["prices"].append(price)
                group["indices"].append(index)
                group["price"] = sum(group["prices"]) / len(group["prices"])
        for group in groups:
            center = group["price"]
            later = tail[group["indices"][-1] + 1:]
            broken = any((bar["close"] < center - 0.2 * atr if side == "SUPPORT"
                          else bar["close"] > center + 0.2 * atr) for bar in later)
            if not broken:
                levels.append({"side": side, "price": center, "lower": center - half,
                               "upper": center + half, "touches": len(group["prices"])})
    return levels, atr


def _snr_pattern(frames, closes, cutoff):
    """S/R touch + closed M1 rejection candle; never uses the forming candle."""
    m1_times, m15_times = closes["M1"], closes["M15"]
    end = bisect_right(m1_times, cutoff)
    m15_end = bisect_right(m15_times, cutoff)
    if end < 20 or m1_times[end - 1] != cutoff // 60 * 60:
        return {"state": "DATA_WAIT", "reason": "Menunggu 20 candle M1 tertutup dan berurutan."}
    bars = frames["M1"][end - 20:end]
    if any(b["open_epoch"] != a["open_epoch"] + 60 for a, b in zip(bars, bars[1:])):
        return {"state": "DATA_WAIT", "reason": "Ada gap pada candle M1 untuk pola S/R."}
    if m15_end < 9:
        return {"state": "DATA_WAIT", "reason": "Data M15 belum cukup untuk membentuk zona S/R."}
    m15 = frames["M15"][max(0, m15_end - SNR_ZONE_LOOKBACK):m15_end]
    levels, atr15 = _snr_levels(m15)
    if not levels:
        return {"state": "WAIT", "reason": "Belum ada swing M15 yang membentuk zona support/resistance aktif."}
    previous, last = bars[-2:]
    candle = _snr_candle(previous, last)
    previous_span = previous["high"] - previous["low"]
    previous_body = abs(previous["close"] - previous["open"])
    is_doji = previous_span > 0 and previous_body <= 0.12 * previous_span
    if is_doji and last["close"] > previous["high"] and last["close"] > last["open"]:
        candle = "DOJI_BULLISH_FOLLOW_THROUGH"
    elif is_doji and last["close"] < previous["low"] and last["close"] < last["open"]:
        candle = "DOJI_BEARISH_FOLLOW_THROUGH"
    if candle is None:
        return {"state": "WAIT", "reason": "Tunggu rejection / engulfing, atau candle M1 setelah doji menutup melewati high/low doji di zona S/R."}
    atr1 = sum(bar["high"] - bar["low"] for bar in bars[-SNR_M1_ATR_BARS:]) / SNR_M1_ATR_BARS
    touch_bar = previous if candle.startswith("DOJI_") else last
    candidates = []
    for zone in levels:
        if zone["side"] == "SUPPORT" and candle in (
            "BULLISH_ENGULFING", "HAMMER_REJECTION", "DOJI_BULLISH_FOLLOW_THROUGH"
        ):
            touched = touch_bar["low"] <= zone["upper"] and touch_bar["low"] >= zone["lower"] - 0.15 * atr15
            reclaimed = last["close"] > zone["upper"]
            if touched and reclaimed:
                targets = [z["lower"] for z in levels if z["side"] == "RESISTANCE" and z["lower"] > last["close"]]
                if targets:
                    candidates.append((abs(last["close"] - zone["price"]), zone, min(targets), "LONG"))
        elif zone["side"] == "RESISTANCE" and candle in (
            "BEARISH_ENGULFING", "SHOOTING_STAR_REJECTION", "DOJI_BEARISH_FOLLOW_THROUGH"
        ):
            touched = touch_bar["high"] >= zone["lower"] and touch_bar["high"] <= zone["upper"] + 0.15 * atr15
            rejected = last["close"] < zone["lower"]
            if touched and rejected:
                targets = [z["upper"] for z in levels if z["side"] == "SUPPORT" and z["upper"] < last["close"]]
                if targets:
                    candidates.append((abs(last["close"] - zone["price"]), zone, max(targets), "SHORT"))
    if not candidates:
        return {"state": "WAIT", "candle_pattern": candle,
                "reason": "Pola candle ada, tetapi belum menolak zona S/R M15 dengan penutupan M1."}
    _, zone, target, direction = min(candidates, key=lambda item: item[0])
    buffer = max(0.10 * atr1, 0.02 * atr15)
    stop = zone["lower"] - buffer if direction == "LONG" else zone["upper"] + buffer
    return {"state": "PATTERN", "direction": direction, "candle_pattern": candle,
            "zone_type": zone["side"], "zone_lower": zone["lower"], "zone_upper": zone["upper"],
            "zone_touches": zone["touches"], "reference_stop": stop,
            "reference_target": target, "trigger_close": last["close"],
            "market_context": "SNR_REJECTION", "candle_closed_utc": _utc(cutoff)}


def _evaluate_snr_cost(pattern, quote, profile, *, reference_bid=None):
    result = _evaluate_cost(pattern, quote, profile, reference_bid=reference_bid)
    if result["state"] == "CANDIDATE":
        result["reason"] = "Retest S/R dan pola candle M1 lolos estimasi biaya untuk riset simulasi; order OFF."
    return result


def evaluate_scalp(history, quote, profile, now):
    frames, closes = _prepare(history, now)
    cutoff = now // 60 * 60
    results = {
        stamp: _pattern(frames, closes, stamp)
        for stamp in closes["M1"] if cutoff - DAILY_WINDOW * 60 < stamp <= cutoff
    }
    result = results[cutoff] if cutoff in results else _pattern(frames, closes, cutoff)
    sample = [item for stamp, item in results.items() if stamp > cutoff - HISTORY_WINDOW * 60]
    setups = {
        (stamp // PERIODS["M5"], item["direction"])
        for stamp, item in results.items() if item["state"] == "PATTERN"
    }
    daily = {
        "observed_minutes": sum(item["state"] != "DATA_WAIT" for item in results.values()),
        "window_minutes": DAILY_WINDOW,
        "distinct_setups": len(setups),
    }
    replay_bars = [bar for bar in frames["M1"] if bar["open_epoch"] >= cutoff - DAILY_WINDOW * 60]
    daily["replay"] = replay(replay_bars, results, quote, profile, _evaluate_cost)
    daily["selective"] = replay(replay_bars, results, quote, profile, _evaluate_selective)
    confirmed = {stamp: item for stamp, item in results.items() if item.get("strong_close")}
    daily["comparison"] = {
        "strong_close": replay(replay_bars, confirmed, quote, profile, _evaluate_cost),
        "baseline_wide_spread": replay(replay_bars, results, quote, profile, _evaluate_cost, spread_multiplier=2),
        "strong_close_wide_spread": replay(replay_bars, confirmed, quote, profile, _evaluate_cost, spread_multiplier=2),
    }
    snr_results = {
        stamp: _snr_pattern(frames, closes, stamp)
        for stamp in closes["M1"] if cutoff - DAILY_WINDOW * 60 < stamp <= cutoff
    }
    snr_current = snr_results.get(cutoff) or _snr_pattern(frames, closes, cutoff)
    snr_replay_bars = [bar for bar in replay_bars if bar["open_epoch"] in snr_results]
    daily["snr_replay"] = replay(snr_replay_bars, snr_results, quote, profile, _evaluate_snr_cost)
    if snr_current.get("state") == "PATTERN":
        snr_current = snr_current | _evaluate_snr_cost(snr_current, quote, profile)
    else:
        snr_current = snr_current | {"net_rr": None, "plan": None}
    if result["state"] == "PATTERN":
        result = result | _evaluate_selective(result, quote, profile)
    return {"symbol": SYMBOL, "method": "M15_M5_M1_PULLBACK", "context_timeframe": "H1", "execution": "OFF",
            "asof_utc": _utc(cutoff), "sample_bars": len(sample),
            "patterns_60": sum(item["state"] == "PATTERN" for item in sample),
            "state": result.get("state", "WAIT"), "h1_bias": result.get("h1_bias"),
            "market_context": result.get("market_context"), "m15_bias": result.get("m15_bias"),
            "m5_setup": result.get("m5_setup"), "m1_trigger": result.get("m1_trigger"),
            "direction": result.get("direction"), "net_rr": result.get("net_rr"),
            "plan": result.get("plan"), "reason": result.get("reason", "Menunggu setup."),
            "daily": daily, "snr_scalp": snr_current}


def read_scalp_status(mt5_files):
    if mt5_files is None:
        return {"symbol": SYMBOL, "state": "DATA_WAIT", "execution": "OFF", "reason": "Feed broker MT5 belum terhubung."}
    now = datetime.now(timezone.utc)
    try:
        history = read_mt5_history(Path(mt5_files) / f"research_feed_{SYMBOL}.csv", max_bars=DAILY_WINDOW + WINDOWS["M1"])
        quote = read_broker_profiles(mt5_files, now=now)["profiles"][0]
        try:
            profile = json.loads(PROFILE.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            profile = {}
        return evaluate_scalp(history, quote, profile, int(now.timestamp()))
    except (OSError, ValueError, KeyError, TypeError, OverflowError):
        return {"symbol": SYMBOL, "state": "DATA_WAIT", "execution": "OFF", "reason": "Candle BTCUSD dari MT5 tidak tersedia atau tidak valid."}
