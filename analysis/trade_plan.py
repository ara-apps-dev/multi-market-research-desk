"""Stage 10 hypothetical plans for linear instruments with explicit costs."""

from dataclasses import dataclass
from decimal import Decimal, ROUND_CEILING, ROUND_FLOOR, localcontext

ZERO = Decimal(0)
ONE = Decimal(1)


def _decimal(value):
    if isinstance(value, bool):
        raise ValueError("Gunakan angka, bukan boolean.")
    try:
        number = Decimal(str(value))
    except ArithmeticError as exc:
        raise ValueError("Nilai numerik tidak valid.") from exc
    if not number.is_finite() or number < 0:
        raise ValueError("Nilai numerik harus terbatas dan nonnegatif.")
    return number


@dataclass(frozen=True)
class PlanningInputs:
    equity: Decimal
    risk_pct: Decimal
    free_margin: Decimal
    margin_per_lot: Decimal
    min_lots: Decimal
    max_lots: Decimal
    lot_step: Decimal
    tick_size: Decimal
    tick_value_per_lot: Decimal
    spread_price: Decimal
    round_trip_slippage_price: Decimal
    round_trip_commission_per_lot: Decimal
    min_stop_distance_price: Decimal
    account_currency: str
    account_mode: str

    @classmethod
    def from_mapping(cls, values):
        fields = set(cls.__dataclass_fields__)
        if values.keys() != fields:
            raise ValueError(f"Input perencanaan kurang: {sorted(fields - values.keys())}; "
                             f"kolom asing: {sorted(values.keys() - fields)}.")
        labels = {"account_currency", "account_mode"}
        result = cls(**{key: value if key in labels else _decimal(value)
                        for key, value in values.items()})
        if (not isinstance(result.account_currency, str)
                or not result.account_currency.isascii()
                or not result.account_currency.isalpha()
                or not 3 <= len(result.account_currency) <= 5
                or result.account_mode not in ("HEDGING", "NETTING")):
            raise ValueError("Mata uang akun atau mode akun tidak valid.")
        if not (ZERO < result.risk_pct <= 100
                and result.equity > ZERO and result.free_margin <= result.equity
                and result.margin_per_lot > ZERO
                and ZERO < result.lot_step <= result.min_lots <= result.max_lots
                and result.min_lots % result.lot_step == ZERO
                and result.tick_size > ZERO and result.tick_value_per_lot > ZERO):
            raise ValueError("Batas risiko, margin, tick atau volume tidak valid.")
        return result


def structural_targets(result, zone, direction):
    """Use opposing AOIs as targets, avoiding price projections without a zone."""
    bias = "BEARISH" if direction == "UP" else "BULLISH"
    key = "lower" if direction == "UP" else "upper"
    edge = zone["upper"] if direction == "UP" else zone["lower"]
    prices = {
        z[key] for tf, report in result.aois.items() if tf in ("1h", "15m", "5m")
        for z in report.active() if z["bias"] == bias
        and (z[key] > edge if direction == "UP" else 0 < z[key] < edge)
    }
    return sorted(prices, reverse=direction == "DOWN")


def _grid(value, step, rounding):
    return (value / step).to_integral_value(rounding=rounding) * step


def build_trade_plan(review, inputs, targets):
    """Allocate lots against a single capped risk budget and margin limit."""
    with localcontext() as ctx:
        ctx.prec = 42
        return _plan(review, inputs, targets)


def _plan(review, inputs, targets):
    plan = {
        "schema_version": "stage10-trade-plan-1.0",
        "symbol": review["symbol"], "asof_utc": review["asof_utc"],
        "candidate_id": review["candidate_id"], "decision": "NO_PLAN",
        "reason_codes": [], "open_trade_command": False,
        "allocations": [], "break_even": None,
    }

    def no_plan(reason):
        plan["reason_codes"] = [reason]
        return plan

    if review["decision"] != "CANDIDATE" or not review["candidate_id"]:
        return no_plan("STAGE9_CANDIDATE_REQUIRED")
    if inputs is None:
        return no_plan("ACCOUNT_AND_INSTRUMENT_INPUTS_REQUIRED")

    higher = review["direction"] == "UP"
    zone = review["entry_zone"]
    if review["direction"] not in ("UP", "DOWN") or not zone or not review["invalidation"]:
        return no_plan("INVALID_GEOMETRY")
    low, high = _decimal(zone["lower"]), _decimal(zone["upper"])
    invalidation = _decimal(review["invalidation"]["price"])
    tick = inputs.tick_size
    away = ROUND_CEILING if higher else ROUND_FLOOR
    toward = ROUND_FLOOR if higher else ROUND_CEILING
    # Size using the worst fill within the zone; reject a zone with no tradable tick.
    entry = _grid(high if higher else low, tick, toward)
    stop = _grid(invalidation, tick, toward)
    if not ZERO < low < high or not low <= entry <= high or stop <= ZERO:
        return no_plan("INVALID_GEOMETRY")
    if (higher and stop >= low) or (not higher and stop <= high):
        return no_plan("INVALID_GEOMETRY")
    closest_entry = _grid(low if higher else high, tick, away)
    if abs(closest_entry - stop) < inputs.min_stop_distance_price:
        return no_plan("BROKER_STOP_DISTANCE")

    value_per_price = inputs.tick_value_per_lot / tick
    cost = ((inputs.spread_price + inputs.round_trip_slippage_price) * value_per_price
            + inputs.round_trip_commission_per_lot)
    risk_per_lot = abs(entry - stop) * value_per_price + cost
    budget = inputs.equity * inputs.risk_pct / 100
    unit = inputs.lot_step
    max_lots = min(inputs.max_lots, budget / risk_per_lot,
                   inputs.free_margin / inputs.margin_per_lot)
    total_steps = int(_grid(max_lots, unit, ROUND_FLOOR) / unit)
    min_steps = int(inputs.min_lots / unit)
    if total_steps < min_steps:
        return no_plan("MIN_VOLUME_EXCEEDS_RISK_OR_MARGIN")

    rounded = {_grid(_decimal(p), tick, toward) for p in targets}
    levels = sorted(
        (p for p in rounded if (p > high if higher else ZERO < p < low)),
        reverse=not higher,
    )
    if not levels:
        return no_plan("NO_STRUCTURAL_TARGET")
    if abs(levels[0] - closest_entry) < inputs.min_stop_distance_price or (
        abs(levels[0] - entry) < inputs.min_stop_distance_price
    ):
        return no_plan("BROKER_TARGET_DISTANCE")
    net_rewards = [(abs(p - entry) * value_per_price - cost) for p in levels]
    if net_rewards[0] < risk_per_lot:
        return no_plan("NET_RR_BELOW_ONE_AT_FIRST_TARGET")

    count = min(3, len(levels), total_steps // min_steps)
    steps_each, remainder = divmod(total_steps, count)
    for i, target in enumerate(levels[:count]):
        lots = (steps_each + (1 if i < remainder else 0)) * unit
        plan["allocations"].append({
            "label": f"TP{i + 1}", "lots": str(lots), "target": str(target),
            "net_rr": str(net_rewards[i] / risk_per_lot),
            "estimated_loss_at_stop": str(lots * risk_per_lot),
        })
    signed_buffer = cost / value_per_price * (ONE if higher else -ONE)
    be_price = _grid(entry + signed_buffer, tick, away)
    room = levels[0] - be_price if higher else be_price - levels[0]
    if count > 1 and be_price > ZERO and room > ZERO and room >= inputs.min_stop_distance_price:
        plan["break_even"] = {"after": "TP1", "price": str(be_price),
                              "basis": "estimated_round_trip_costs"}
    total_lots = total_steps * unit
    plan.update(
        decision="HYPOTHETICAL_PLAN",
        account_currency=inputs.account_currency.upper(),
        account_mode=inputs.account_mode,
        allocation_mode="PARTIAL_EXITS" if inputs.account_mode == "NETTING" else "SEPARATE_ALLOCATIONS",
        reference_entry=str(entry),
        entry_zone={"lower": str(low), "upper": str(high)},
        structural_invalidation=str(invalidation),
        stop_price=str(stop),
        risk_budget=str(budget),
        estimated_total_loss_at_stop=str(total_lots * risk_per_lot),
        estimated_margin=str(total_lots * inputs.margin_per_lot),
        total_lots=str(total_lots),
    )
    return plan
