"""Opportunity engine — bias, setup, AOI, R:R, kualitas, peringatan.

Status keluaran (tanpa perintah beli/jual):
``WAIT, POTENTIAL_LONG, POTENTIAL_SHORT, CONTINUATION, REVERSAL_WATCH,
TRANSITION, NO_TRADE, INVALIDATED``.

Skor 0–100 = bobot tetap (dokumen arsitektur §3.6): HTF alignment 25,
struktur LTF 20, AOI 15, momentum 10, R:R 15, freshness 10, volatilitas 5.
Ambang: <40 NO_TRADE, 40–59 WAIT, 60–79 REVERSAL_WATCH/TRANSITION,
>=80 CONTINUATION/POTENTIAL_*. Bila tidak ada setup jelas → NO_TRADE/WAIT.

Heuristic, bukan prediksi tervalidasi. Tidak mengeksekusi order.
"""

from __future__ import annotations

from analysis.mtf import iso_utc, timeframe_ms
from analysis.state import (
    BREAKOUT,
    DIRECTION,
    PULLBACK,
    RANGE,
    TRANSITION,
    StateReport,
    TREND_DOWN,
    TREND_UP,
)
from analysis.structure import StructureReport, estimate_rr, recent_events_as_of
from analysis.transition import confirmed_transition_direction

WEIGHTS = {
    "htf_alignment": 25,
    "ltf_structure": 20,
    "aoi_quality": 15,
    "momentum": 10,
    "rr": 15,
    "freshness": 10,
    "volatility": 5,
}

WAIT = "WAIT"
POTENTIAL_LONG = "POTENTIAL_LONG"
POTENTIAL_SHORT = "POTENTIAL_SHORT"
CONTINUATION = "CONTINUATION"
REVERSAL_WATCH = "REVERSAL_WATCH"
TRANSITION_STATUS = "TRANSITION"
NO_TRADE = "NO_TRADE"
INVALIDATED = "INVALIDATED"

ALL_STATUSES = (
    WAIT,
    POTENTIAL_LONG,
    POTENTIAL_SHORT,
    CONTINUATION,
    REVERSAL_WATCH,
    TRANSITION_STATUS,
    NO_TRADE,
    INVALIDATED,
)

SETUP_TREND_CONTINUATION = "TREND_CONTINUATION"
SETUP_PULLBACK_CONTINUATION = "PULLBACK_CONTINUATION"
SETUP_BREAKOUT_RETEST = "BREAKOUT_RETEST"
SETUP_REVERSAL = "REVERSAL"
SETUP_SWEEP_REVERSAL = "LIQUIDITY_SWEEP_REVERSAL"
SETUP_RANGE = "RANGE"
SETUP_NONE = "NONE"

MAX_AOI_DISTANCE_ATR = 2.5
FRESHNESS_SCORE = {"FRESH": 10, "TESTED": 6, "USED": 3, "INVALIDATED": 0}
VOL_BAND = (0.002, 0.03)
EXPIRY_BARS_M15 = 3


def evaluate_opportunity(
    structures: dict[str, StructureReport],
    aois: dict,
    state: StateReport,
    continuation: dict[str, object],
    reversal: dict[str, object],
    transition: dict[str, object],
    warnings: dict[str, object],
) -> dict[str, object]:
    """Gabungkan bias, setup, AOI, R:R, dan peringatan menjadi satu evaluasi."""
    price = _price(structures)
    h1 = structures.get("1h")
    base_direction = _h1_direction(state, h1, continuation)
    reversal_direction = reversal.get("direction")
    reversal_signal = (
        int(reversal.get("tier", 0)) >= 3
        and reversal.get("available")
        and not reversal.get("ltf_only")
        and reversal_direction in ("UP", "DOWN")
    )
    accepted_reversal = reversal_signal and (
        reversal_direction == base_direction
        or (h1 is not None and reversal_direction == confirmed_transition_direction(state, transition))
    )
    blocked_reversal = reversal_signal and not accepted_reversal
    direction = str(reversal_direction) if accepted_reversal else base_direction
    aligned_continuation = continuation if direction == continuation.get("direction") else {}
    setup_type = _setup_type(state, aligned_continuation, reversal if accepted_reversal else {})
    reasons_against: list[str] = []
    if blocked_reversal:
        reasons_against.append("reversal berlawanan belum didukung transisi H1 terkonfirmasi")
    conflict = bool(warnings.get("htf_ltf_conflict"))
    if conflict:
        reasons_against.append("konflik H1/M15/M5 membatasi status opportunity")
    zone = _select_zone(aois, price, direction)
    rr = _rr_plan(aois, structures, direction, price, zone)

    if direction is None:
        return _result(
            direction=None,
            bias="NEUTRAL",
            status=NO_TRADE,
            setup_type=SETUP_NONE,
            score=0,
            components={},
            zone=None,
            rr=rr,
            warnings=warnings,
            reasons_for=[],
            reasons_against=[*reasons_against, "tidak ada bias arah yang jelas"],
            confirmation_required=[],
            invalidation=None,
            state=state,
        )

    bias_word = "BULLISH" if direction == "UP" else "BEARISH"
    reasons_for: list[str] = []
    components: dict[str, float] = {}

    # 1. HTF alignment
    if state.direction == direction and state.state in (TREND_UP, TREND_DOWN, PULLBACK):
        components["htf_alignment"] = 25.0
        reasons_for.append(f"H1 {state.state} selaras {bias_word}")
    elif state.bias.get("1h") == direction:
        components["htf_alignment"] = 15.0
        reasons_for.append("bias H1 selaras")
    elif state.direction not in ("NEUTRAL", None) and state.direction != direction:
        components["htf_alignment"] = 0.0
        reasons_against.append("bias H1 berlawanan dengan arah setup")
    else:
        components["htf_alignment"] = 8.0

    # 2. Struktur LTF
    ltf = 0.0
    want = "BULLISH" if direction == "UP" else "BEARISH"
    for tf in ("5m", "15m"):
        report = structures.get(tf)
        if report is None:
            continue
        events = recent_events_as_of(report, tf, ("BOS", "CHoCH"), bars=8)
        if any(e["direction"] == want for e in events):
            ltf += 10.0
            reasons_for.append(f"{report.timeframe} BOS/CHoCH searah")
    components["ltf_structure"] = min(20.0, ltf)

    # 3. Kualitas AOI
    if zone is not None:
        components["aoi_quality"] = round(int(zone["strength_score"]) / 100.0 * 15.0, 1)
        reasons_for.append(
            f"AOI {zone['type']} {zone['display_timeframe']} skor {zone['strength_score']}"
        )
    else:
        components["aoi_quality"] = 0.0
        reasons_against.append("tidak ada AOI searah dalam jangkauan")

    # 4. Momentum
    m5 = structures.get("5m")
    momentum = 0.0
    if m5 is not None:
        if any(
            e["direction"] == want
            for e in recent_events_as_of(m5, "5m", ("BOS",), bars=8)
        ):
            momentum = 10.0
            reasons_for.append("M5 BOS searah (momentum)")
        elif m5.bias == bias_word:
            momentum = 5.0
    components["momentum"] = momentum

    # 5. Risk/reward
    rr_value = rr.get("rr")
    if rr_value is not None:
        if rr_value >= 2.0:
            components["rr"] = 15.0
        elif rr_value >= 1.5:
            components["rr"] = 10.0
            reasons_against.append(f"R:R sedang ({rr_value:.2f})")
        else:
            components["rr"] = 0.0
            reasons_against.append(f"R:R buruk ({rr_value:.2f})")
    else:
        components["rr"] = 0.0
        reasons_against.append("R:R tidak dapat dihitung")

    # 6. Freshness zona
    if zone is not None:
        components["freshness"] = float(FRESHNESS_SCORE.get(str(zone["status"]), 0))
        if zone["status"] == "FRESH":
            reasons_for.append("zona fresh (belum banyak disentuh)")
    else:
        components["freshness"] = 0.0

    # 7. Volatilitas
    components["volatility"] = _volatility_score(structures.get("1h"))

    raw = sum(components.values())
    score = int(round(max(0.0, raw + float(warnings.get("score_penalty", 0)))))
    score = min(100, score)

    status, setup_type = _status_and_setup(
        score, state, reversal, transition, setup_type, direction
    )
    if (conflict or blocked_reversal) and status in (
        CONTINUATION, POTENTIAL_LONG, POTENTIAL_SHORT, TRANSITION_STATUS
    ):
        status = REVERSAL_WATCH if int(reversal.get("tier", 0)) >= 2 else WAIT
    invalidation = rr.get("invalidation_price") or _zone_invalidation(zone)

    if _is_invalidated(price, direction, zone, state):
        status = INVALIDATED
        reasons_against.append("setup berada di luar level invalidasi")

    confirmation_required = _confirmation_required(direction, state)
    expiry_ts = _expiry_ts(structures)

    return _result(
        direction=direction,
        bias=bias_word,
        status=status,
        setup_type=setup_type,
        score=score,
        components={k: round(v, 1) for k, v in components.items()},
        zone=zone,
        rr=rr,
        warnings=warnings,
        reasons_for=reasons_for,
        reasons_against=reasons_against,
        confirmation_required=confirmation_required,
        invalidation=invalidation,
        state=state,
        expiry_ts=expiry_ts,
    )


def _result(
    *,
    direction: str | None,
    bias: str,
    status: str,
    setup_type: str,
    score: int,
    components: dict[str, float],
    zone: dict[str, object] | None,
    rr: dict[str, object],
    warnings: dict[str, object],
    reasons_for: list[str],
    reasons_against: list[str],
    confirmation_required: list[str],
    invalidation: object,
    state: StateReport,
    expiry_ts: int | None = None,
) -> dict[str, object]:
    return {
        "direction": direction,
        "bias": bias,
        "status": status,
        "setup_type": setup_type,
        "score": score,
        "components": components,
        "aoi": zone,
        "entry_area": rr.get("entry_area"),
        "invalidation_price": invalidation,
        "stop_location": rr.get("invalidation_price"),
        "targets": rr.get("targets", []),
        "rr": rr,
        "setup_quality": score,
        "countertrend_risk": warnings.get("countertrend_risk", "LOW"),
        "htf_ltf_conflict": warnings.get("htf_ltf_conflict", False),
        "reasons_for": reasons_for,
        "reasons_against": reasons_against,
        "confirmation_required": confirmation_required,
        "warnings": warnings.get("warnings", []),
        "expires_ts": expiry_ts,
        "expires_utc": iso_utc(expiry_ts),
        "state": state.state,
        "open_trade_command": False,
    }


def _h1_direction(
    state: StateReport,
    h1: StructureReport | None,
    continuation: dict[str, object],
) -> str | None:
    if state.timeframe == "1h":
        if state.direction in ("UP", "DOWN"):
            return state.direction
        if state.state == TRANSITION and DIRECTION.get(state.prev_state) in ("UP", "DOWN"):
            return DIRECTION[state.prev_state]
    if h1 is not None and continuation.get("available"):
        bias = {"BULLISH": "UP", "BEARISH": "DOWN"}.get(h1.bias)
        if bias is not None and continuation.get("direction") == bias:
            return bias
    return None


def _setup_type(
    state: StateReport,
    continuation: dict[str, object],
    reversal: dict[str, object],
) -> str:
    if int(reversal.get("tier", 0)) >= 3:
        checklist = reversal.get("checklist") or {}
        if isinstance(checklist, dict) and checklist.get("liquidity_sweep"):
            return SETUP_SWEEP_REVERSAL
        return SETUP_REVERSAL
    if continuation.get("available"):
        if state.state == PULLBACK:
            return SETUP_PULLBACK_CONTINUATION
        return SETUP_TREND_CONTINUATION
    if state.state == BREAKOUT:
        return SETUP_BREAKOUT_RETEST
    if state.state == RANGE:
        return SETUP_RANGE
    if state.state == PULLBACK:
        return SETUP_PULLBACK_CONTINUATION
    return SETUP_NONE


def _status_and_setup(
    score: int,
    state: StateReport,
    reversal: dict[str, object],
    transition: dict[str, object],
    setup_type: str,
    direction: str,
) -> tuple[str, str]:
    reversal_tier = int(reversal.get("tier", 0))
    if score < 40:
        return NO_TRADE, setup_type
    if score < 60:
        return WAIT, setup_type
    if score < 80:
        if reversal_tier >= 2:
            return REVERSAL_WATCH, setup_type
        if state.state == TRANSITION or transition.get("detected"):
            return TRANSITION_STATUS, setup_type
        return WAIT, setup_type
    if setup_type in (
        SETUP_TREND_CONTINUATION,
        SETUP_PULLBACK_CONTINUATION,
        SETUP_BREAKOUT_RETEST,
    ):
        return CONTINUATION, setup_type
    if setup_type in (SETUP_REVERSAL, SETUP_SWEEP_REVERSAL):
        return REVERSAL_WATCH, setup_type
    return (POTENTIAL_LONG if direction == "UP" else POTENTIAL_SHORT), setup_type


def _select_zone(aois: dict, price: float, direction: str | None) -> dict[str, object] | None:
    if direction is None or price <= 0:
        return None
    bias = "BULLISH" if direction == "UP" else "BEARISH"
    best = None
    for tf in ("15m", "5m", "1h"):
        report = aois.get(tf)
        if report is None:
            continue
        zone = report.nearest(price, bias, max_distance_atr=MAX_AOI_DISTANCE_ATR)
        if zone is None:
            continue
        if best is None or _distance(price, zone) < _distance(price, best):
            best = zone
    return best


def _rr_plan(
    aois: dict,
    structures: dict[str, StructureReport],
    direction: str | None,
    price: float,
    zone: dict[str, object] | None,
) -> dict[str, object]:
    if direction is None or price <= 0:
        return {
            "entry_area": None,
            "invalidation_price": None,
            "targets": [],
            "risk": None,
            "reward": None,
            "rr": None,
            "valid": False,
        }
    invalidation = _zone_invalidation(zone)
    if invalidation is None:
        m15 = structures.get("15m")
        if m15 is not None and m15.swings:
            want = "LOW" if direction == "UP" else "HIGH"
            candidates = [s for s in m15.swings if s.kind == want]
            if candidates:
                invalidation = round(float(candidates[-1].price), 8)
    targets = _target_zones(aois, price, direction)
    if invalidation is None:
        return {
            "entry_area": round(price, 8),
            "invalidation_price": None,
            "targets": targets,
            "risk": None,
            "reward": None,
            "rr": None,
            "valid": False,
        }
    risk = abs(price - invalidation)
    if not targets:
        targets.append(round(price + 2.0 * risk if direction == "UP" else price - 2.0 * risk, 8))
    rr = estimate_rr(price, invalidation, targets[0])
    return {
        "entry_area": round(price, 8),
        "invalidation_price": round(float(invalidation), 8),
        "targets": targets,
        "risk": rr["risk"],
        "reward": rr["reward"],
        "rr": rr["rr"],
        "valid": rr["valid"],
    }


def _target_zones(aois: dict, price: float, direction: str) -> list[float]:
    opposite = "BEARISH" if direction == "UP" else "BULLISH"
    out: list[float] = []
    for tf in ("15m", "5m", "1h"):
        report = aois.get(tf)
        if report is None:
            continue
        zone = report.nearest(price, opposite)
        if zone is None:
            continue
        edge = float(zone["lower"] if direction == "UP" else zone["upper"])
        rounded = round(edge, 8)
        if rounded not in out:
            out.append(rounded)
        if len(out) >= 2:
            break
    return out


def _zone_invalidation(zone: dict[str, object] | None) -> float | None:
    if zone is None:
        return None
    invalidation = zone.get("invalidation")
    if isinstance(invalidation, dict) and invalidation.get("price") is not None:
        return round(float(invalidation["price"]), 8)
    return None


def _is_invalidated(
    price: float,
    direction: str,
    zone: dict[str, object] | None,
    state: StateReport,
) -> bool:
    _ = state
    if zone is not None and zone.get("status") == "INVALIDATED":
        return True
    invalidation = _zone_invalidation(zone)
    if invalidation is None or price <= 0:
        return False
    if direction == "UP":
        return price < invalidation
    return price > invalidation


def _confirmation_required(direction: str, state: StateReport) -> list[str]:
    want = "BULLISH" if direction == "UP" else "BEARISH"
    required = [
        f"M15/M5 CHoCH {want} terkonfirmasi",
        "retest AOI dengan close menahan",
        "close M1 searah trigger",
    ]
    if state.cooldown_applied:
        required.append("tunggu cooldown state selesai")
    return required


def _volatility_score(h1: StructureReport | None) -> float:
    if h1 is None or h1.atr <= 0 or not h1.last_price:
        return 0.0
    atr_pct = h1.atr / float(h1.last_price)
    low, high = VOL_BAND
    return 5.0 if low <= atr_pct <= high else 0.0


def _expiry_ts(structures: dict[str, StructureReport]) -> int | None:
    m15 = structures.get("15m")
    if m15 is None or m15.last_ts is None:
        return None
    return int(m15.last_ts) + EXPIRY_BARS_M15 * timeframe_ms("15m")


def _price(structures: dict[str, StructureReport]) -> float:
    for tf in ("1m", "5m", "15m", "1h"):
        report = structures.get(tf)
        if report is not None and report.last_price is not None:
            return float(report.last_price)
    return 0.0


def _distance(price: float, zone: dict[str, object]) -> float:
    lower = float(zone["lower"])
    upper = float(zone["upper"])
    if lower <= price <= upper:
        return 0.0
    return price - upper if price > upper else lower - price
