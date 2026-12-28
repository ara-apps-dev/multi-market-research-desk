"""Deterministic Stage 9 entry evidence for analysis and local AI consumers."""

from hashlib import sha256
import json
from math import isfinite

from analysis.mtf import iso_utc, timeframe_ms
from analysis.structure import confirmed_event_as_of

SETUP_EVENTS = {"BOS", "CHoCH", "BREAKOUT", "RETEST"}
TRIGGER_EVENTS = {"BOS", "CHoCH", "BREAKOUT"}
SETUP_LIFETIME_MS = 3 * timeframe_ms("5m")
TRIGGER_LIFETIME_MS = 3 * timeframe_ms("1m")
HIGHER_FRAMES = {"1h", "15m"}


def _evidence(report, kinds, bias, cutoff, earliest):
    return sorted(
        (
            e for e in report.events
            if e.get("event") in kinds
            and e.get("direction") == bias
            and e.get("confirmation_state") == "CONFIRMED"
            and e.get("confirmed_at_ts") is not None
            and earliest <= e["ts"] <= e["confirmed_at_ts"] <= cutoff
            and confirmed_event_as_of(report, e)
        ),
        key=lambda e: (e["confirmed_at_ts"], e["ts"], e["event_id"]),
        reverse=True,
    )


def _reference(event):
    return {
        "event_id": event["event_id"],
        "type": event["event"],
        "timeframe": event["timeframe"],
        "level": event.get("level"),
        "confirmed_at_utc": iso_utc(event["confirmed_at_ts"]),
    }


def _distance(price, zone):
    return max(zone["lower"] - price, price - zone["upper"], 0)


def review_entry(context, structures, aois, opportunity, intersections):
    """Evaluate one reproducible research candidate at the context cutoff."""
    cutoff = context.cutoff_ms
    direction = opportunity.get("direction")
    result = {
        "schema_version": "stage9-entry-review-1.0",
        "symbol": context.symbol,
        "asof_utc": context.asof_utc,
        "direction": direction,
        "decision": "SKIP",
        "reason_codes": [],
        "entry_zone": None,
        "setup": None,
        "trigger": None,
        "invalidation": None,
        "expires_utc": None,
        "candidate_id": None,
        "confluence": None,
        "stage8_quality_score": opportunity.get("score"),
        "stage8_reference_rr": (opportunity.get("rr") or {}).get("rr"),
        "quality": None,
        "trigger_required": {
            "timeframe": "1m",
            "types": sorted(TRIGGER_EVENTS),
            "after_confirmed_m5_zone_touch": True,
            "confirmed_closed_candle_only": True,
        },
        "open_trade_command": False,
    }

    def decide(decision, *reasons):
        result.update(decision=decision, reason_codes=list(reasons))
        return result

    if context.is_partial() or any(tf not in structures for tf in ("1m", "5m")):
        return decide("SKIP", "MISSING_OR_STALE_DATA")
    if direction not in ("UP", "DOWN"):
        return decide("SKIP", "NO_DIRECTION")
    price = context.last_close("1m")
    if price is None or not isfinite(price) or price <= 0:
        return decide("SKIP", "INVALID_REFERENCE_PRICE")

    bias = "BULLISH" if direction == "UP" else "BEARISH"
    m5_zones = aois.get("5m")
    zones = [] if m5_zones is None else m5_zones.by_bias(bias)
    zones = [z for z in zones if z["created_at"] <= cutoff]
    if not zones:
        return decide("SKIP", "NO_M5_ZONE")
    active = [z for z in zones if z["status"] != "INVALIDATED"]
    if not active:
        return decide("SKIP", "ZONE_INVALIDATED")
    zone = min(active, key=lambda z: (
        _distance(price, z), -z["strength_score"], z["id"]
    ))
    result["entry_zone"] = {k: zone[k] for k in ("id", "timeframe", "lower", "upper", "bias", "type")}
    result["invalidation"] = zone.get("invalidation")
    level = (result["invalidation"] or {}).get("price")
    lower, upper = zone["lower"], zone["upper"]
    if (level is None or not all(isfinite(v) and v > 0 for v in (lower, upper, level))
            or lower >= upper or (direction == "UP" and level >= lower)
            or (direction == "DOWN" and level <= upper)):
        return decide("SKIP", "INVALID_ZONE_GEOMETRY")

    related = [
        pair for pair in intersections
        if zone["id"] in pair["zone_ids"] and HIGHER_FRAMES.intersection(pair["timeframes"])
    ]
    aligned = sorted({
        tf for pair in related if pair["relationship"] == "ALIGNED"
        for tf in pair["timeframes"] if tf in HIGHER_FRAMES
    })
    conflicts = sorted({
        tf for pair in related if pair["relationship"] == "CONFLICT"
        for tf in pair["timeframes"] if tf in HIGHER_FRAMES
    })
    result["confluence"] = {
        "aligned_timeframes": aligned,
        "conflicting_timeframes": conflicts,
        "net_frame_score": len(aligned) - len(conflicts),
    }

    if conflicts:
        return decide("SKIP", "M5_ZONE_CONFLICTS_WITH_HIGHER_TIMEFRAME")
    if opportunity.get("status") == "NO_TRADE":
        return decide("SKIP", "STAGE8_NO_TRADE")

    # Use the least favorable edge of the proposed zone and a directional
    # Stage 8 reference target. This is geometric R:R before fees or slippage.
    edge = upper if direction == "UP" else lower
    targets = [
        target for target in opportunity.get("targets", [])
        if isfinite(target) and target > 0
        and (target > edge if direction == "UP" else target < edge)
    ]
    if not targets:
        return decide("SKIP", "NO_DIRECTIONAL_TARGET")
    target = min(targets) if direction == "UP" else max(targets)
    ratio = abs(target - edge) / abs(edge - level)
    result["quality"] = {
        "reference_target": target,
        "worst_edge_rr_before_costs": round(ratio, 4),
        "minimum_rr": 1.0,
    }
    if ratio < 1.0:
        return decide("SKIP", "ENTRY_ZONE_RR_BELOW_MINIMUM")

    setup_report = structures["5m"]
    m5_bars = context.frames["5m"].set_index("timestamp")
    setup = next((
        event for event in _evidence(setup_report, SETUP_EVENTS, bias, cutoff, zone["created_at"])
        if event["ts"] in m5_bars.index
        and m5_bars.at[event["ts"], "low"] <= upper
        and m5_bars.at[event["ts"], "high"] >= lower
    ), None)
    if setup is None:
        return decide("WAIT", "M5_CONFIRMATION_REQUIRED")
    setup_at = setup["confirmed_at_ts"]
    expiry = setup_at + SETUP_LIFETIME_MS
    result["setup"] = _reference(setup)
    result["expires_utc"] = iso_utc(expiry)
    identity = [context.symbol, direction, zone["type"], lower, upper, zone["created_at"],
                setup["event"], setup["ts"], setup_at]
    result["candidate_id"] = sha256(json.dumps(identity).encode()).hexdigest()
    if cutoff >= expiry:
        return decide("SKIP", "SETUP_EXPIRED")

    m1 = context.frames["1m"]
    minute = timeframe_ms("1m")
    closed = m1[(m1["timestamp"] >= setup_at) & (m1["timestamp"] + minute <= cutoff)]
    expected = list(range(setup_at, cutoff - minute + 1, minute))
    if closed["timestamp"].tolist() != expected:
        return decide("SKIP", "M1_EVIDENCE_GAP")
    breached = closed["close"] <= level if direction == "UP" else closed["close"] >= level
    if breached.any() or (price <= level if direction == "UP" else price >= level):
        return decide("SKIP", "INVALIDATION_BREACHED")

    trigger_report = structures["1m"]
    triggers = _evidence(trigger_report, TRIGGER_EVENTS, bias, cutoff, setup_at)
    if not triggers:
        return decide("WAIT", "M1_CONFIRMATION_REQUIRED")
    trigger = triggers[0]
    result["trigger"] = _reference(trigger)
    if cutoff >= trigger["confirmed_at_ts"] + TRIGGER_LIFETIME_MS:
        return decide("WAIT", "M1_TRIGGER_STALE")
    if not lower <= price <= upper:
        return decide("WAIT", "PRICE_OUTSIDE_ENTRY_ZONE")
    return decide("CANDIDATE", "M5_SETUP_AND_M1_TRIGGER_CONFIRMED")
