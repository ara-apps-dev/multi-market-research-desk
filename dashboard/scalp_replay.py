"""OHLC replay for research. Prices are bid proxies and fills are simulated."""

MAX_HOLD_BARS = 10
BE_AT_NET_R = 1.0
DAY_SECONDS = 86400
CONTEXTS = ("CONTINUATION", "REVERSAL", "TRANSITION", "UNAVAILABLE")


def _exit_on_bar(plan, bar, held, be_active):
    direction = plan["sign"]
    stop = plan["be"] if be_active else plan["sl"]
    adverse = bar["low"] if direction == 1 else bar["high"]
    favorable = bar["high"] if direction == 1 else bar["low"]
    if direction * (adverse - stop) <= 0:
        price = bar["open"] if direction * (bar["open"] - stop) < 0 else stop
        return ("BE" if be_active else "SL", price), be_active
    if direction * (favorable - plan["tp"]) >= 0:
        return ("TP", plan["tp"]), be_active
    if held >= MAX_HOLD_BARS:
        return ("TIME", bar["close"]), be_active
    return None, be_active or direction * (favorable - plan["be_trigger"]) >= 0


def replay(history, patterns, quote, profile, build_plan, *, spread_multiplier=1):
    stats = {"entries": 0, "TP": 0, "SL": 0, "BE": 0, "TIME": 0, "gap": 0, "net_usd": 0.0,
             "closed": 0, "wins": 0, "max_drawdown_usd": 0.0, "profit_factor": None,
             "by_context": {label: {"entries": 0, "closed": 0, "net_usd": 0.0} for label in CONTEXTS}}
    if quote.get("state") != "OBSERVED_REVIEW_REQUIRED" or quote.get("account_mode") != "DEMO":
        return stats | {"state": "COST_WAIT", "open": False}
    try:
        daily_limit = float(profile["daily_loss_limit_usd"])
        point = quote["point"]
        if not 0 < daily_limit < float("inf") or not 0 < point < float("inf") or profile.get("commission_verified") is not True:
            return stats | {"state": "COST_WAIT", "open": False}
    except (KeyError, TypeError, ValueError):
        return stats | {"state": "COST_WAIT", "open": False}
    position = None
    previous = None
    used = set()
    day = None
    daily_net = 0.0
    locked = False
    peak, gains, losses = 0.0, 0.0, 0.0
    for bar in history:
        stamp = bar["open_epoch"]
        if stamp // DAY_SECONDS != day:
            day, daily_net, locked = stamp // DAY_SECONDS, 0.0, False
        contiguous = previous is not None and previous["open_epoch"] + 60 == stamp
        if position and not contiguous:
            stats["gap"] += 1
            position = None
            locked = True
        signal = patterns.get(stamp) if contiguous else None
        if position is None and not locked and signal and signal["state"] == "PATTERN":
            key = (stamp // 300, signal["direction"])
            spread_points = previous.get("spread_points")
            if key not in used and spread_points is not None and spread_points >= 0:
                bid = bar["open"]
                historical_quote = quote | {"bid": bid, "ask": bid + spread_points * point * spread_multiplier}
                evaluated = build_plan(signal, historical_quote, profile, reference_bid=bid)
                if evaluated["state"] == "CANDIDATE":
                    group = stats["by_context"].get(signal.get("market_context"), stats["by_context"]["UNAVAILABLE"])
                    group["entries"] += 1
                    position = {"plan": evaluated["plan"], "held": 0, "be_active": False, "context_stats": group}
                    used.add(key)
                    stats["entries"] += 1
        if position:
            position["held"] += 1
            plan = position["plan"]
            result, position["be_active"] = _exit_on_bar(plan, bar, position["held"], position["be_active"])
            if result:
                reason, price = result
                net = (plan["sign"] * (price - plan["entry"]) - plan["cost"]) * plan["value_at_min_lot"]
                stats[reason] += 1
                stats["closed"] += 1
                position["context_stats"]["closed"] += 1
                position["context_stats"]["net_usd"] += net
                stats["wins"] += net > 1e-9
                gains += max(0.0, net)
                losses += max(0.0, -net)
                stats["net_usd"] += net
                peak = max(peak, stats["net_usd"])
                stats["max_drawdown_usd"] = max(stats["max_drawdown_usd"], peak - stats["net_usd"])
                daily_net += net
                locked = daily_net <= -daily_limit
                position = None
        previous = bar
    stats["net_usd"] = round(stats["net_usd"], 4)
    stats["max_drawdown_usd"] = round(stats["max_drawdown_usd"], 4)
    if losses > 1e-9:
        stats["profit_factor"] = round(gains / losses, 3)
    for group in stats["by_context"].values():
        group["net_usd"] = round(group["net_usd"], 4)
    return stats | {"state": "SIMULATED", "open": position is not None}
