"""Stage 11: replay a position plan on closed M1 candles, with no broker."""

from dataclasses import dataclass
from decimal import Decimal
from math import isfinite

MINUTE = 60_000


@dataclass(frozen=True)
class Candle:
    opened_ms: int
    open: float
    high: float
    low: float
    close: float


def _price(value):
    number = Decimal(str(value))
    if not number.is_finite() or number <= 0:
        raise ValueError("Simulation requires finite, positive prices and lots.")
    return number


def simulate_position(plan, direction, earliest_ms, deadline_ms, bars, through_ms, inputs,
                      *, hold_minutes=60):
    """Reserve one candidate; enter on a later eligible open, never on its signal candle."""
    if (plan.get("decision") != "HYPOTHETICAL_PLAN" or plan.get("open_trade_command") is not False
            or direction not in ("UP", "DOWN") or hold_minutes <= 0
            or earliest_ms % MINUTE or deadline_ms % MINUTE or through_ms % MINUTE):
        raise ValueError("Invalid research plan or candle cutoff.")
    long = direction == "UP"
    sign = Decimal(1 if long else -1)
    zone_low = _price(plan["entry_zone"]["lower"])
    zone_high = _price(plan["entry_zone"]["upper"])
    reference = _price(plan["reference_entry"])
    stop = _price(plan["stop_price"])
    allocations = [(leg["label"], _price(leg["target"]), _price(leg["lots"]))
                   for leg in plan["allocations"]]
    levels = [target for _, target, _ in allocations]
    if (not 1 <= len(allocations) <= 3 or not zone_low <= reference <= zone_high
            or not (stop < zone_low if long else stop > zone_high)
            or any(not (target > zone_high if long else target < zone_low) for target in levels)
            or levels != sorted(set(levels), reverse=not long)):
        raise ValueError("Research plan has invalid stop, entry or target geometry.")
    be = _price(plan["break_even"]["price"]) if plan.get("break_even") else None
    if be is not None and not (stop < be < levels[0] if long else stop > be > levels[0]):
        raise ValueError("Invalid break-even level.")
    initial_risk = _price(plan["estimated_total_loss_at_stop"])
    price_value = inputs.tick_value_per_lot / inputs.tick_size
    per_lot_cost = (
        (inputs.spread_price + inputs.round_trip_slippage_price) * price_value
        + inputs.round_trip_commission_per_lot
    )

    entry = None
    entry_at = None
    fills = []
    gross = Decimal(0)
    costs = Decimal(0)
    expected = earliest_ms

    def finish(state, end=None):
        return {
            "status": state,
            "entry_ms": entry_at,
            "entry_price": str(entry) if entry is not None else None,
            "resolved_ms": end,
            "fills": fills,
            "gross_pnl": str(gross),
            "costs": str(costs),
            "net_pnl": str(gross - costs),
            "net_r": float((gross - costs) / initial_risk),
            "stress_r": float((gross - 2 * costs) / initial_risk),
            "orders_emitted": False,
        }

    def exit_at(label, level, quantity, close_ms):
        nonlocal gross, costs
        gross += sign * (level - entry) * quantity * price_value
        costs += quantity * per_lot_cost
        fills.append({"kind": label, "price": str(level), "lots": str(quantity), "bar_close_ms": close_ms})

    if earliest_ms >= deadline_ms:
        return finish("EXPIRED_UNFILLED", earliest_ms)
    for bar in bars:
        if bar.opened_ms < earliest_ms:
            continue
        closed = bar.opened_ms + MINUTE
        if closed > through_ms:
            break
        if entry is None and expected >= deadline_ms:
            return finish("EXPIRED_UNFILLED", deadline_ms)
        if bar.opened_ms != expected:
            return finish("EVIDENCE_GAP", expected)
        expected = closed
        values = (bar.open, bar.high, bar.low, bar.close)
        if (not all(isfinite(x) and x > 0 for x in values)
                or not bar.low <= min(bar.open, bar.close) <= max(bar.open, bar.close) <= bar.high):
            raise ValueError("Malformed OHLC candle.")
        opening, high, low, closing = map(_price, values)
        if entry is None:
            if not zone_low <= opening <= zone_high or sign * (opening - reference) > 0:
                continue
            entry, entry_at = opening, bar.opened_ms

        hit_stop = low <= stop if long else high >= stop
        if hit_stop:
            level = min(opening, stop) if long else max(opening, stop)
            quantity = sum(lots for _, _, lots in allocations)
            exit_at("BREAK_EVEN_STOP" if be is not None and stop == be else "STOP",
                    level, quantity, closed)
            return finish("CLOSED", closed)

        move_to_be = False
        while allocations and (high >= allocations[0][1] if long else low <= allocations[0][1]):
            label, target, lots = allocations.pop(0)
            exit_at(label, target, lots, closed)
            move_to_be |= label == "TP1" and be is not None
        if not allocations:
            return finish("CLOSED", closed)
        if closed - entry_at >= hold_minutes * MINUTE:
            exit_at("TIME_EXIT", closing, sum(lots for _, _, lots in allocations), closed)
            return finish("CLOSED", closed)
        if move_to_be:
            stop = be  # effective only from the next candle

    if entry is None and expected >= deadline_ms:
        return finish("EXPIRED_UNFILLED", deadline_ms)
    if expected < through_ms:
        return finish("EVIDENCE_GAP", expected)
    return finish("OPEN" if entry is not None else "PENDING")
