"""Deteksi transisi state (segue) antar fase pasar.

Transisi yang dikenali:
trend → weakening, weakening → range, range → breakout,
breakout → continuation, breakout → failure, trend → potential reversal,
reversal → new trend.

Konfirmasi transisi (dokumen arsitektur §3.5):
- minimal H1 liquidity sweep + H1 CHoCH, **atau**
- H1 close menembus level invalidasi struktur H1 terakhir.

Tanpa bukti di atas transisi berstatus ``PENDING`` dan state ditahan.
Heuristic, bukan prediksi tervalidasi.
"""

from __future__ import annotations

from analysis.mtf import iso_utc
from analysis.structure import StructureReport, confirmed_event_as_of, recent_events_as_of
from analysis.state import (
    StateReport,
    BREAKOUT,
    BREAKOUT_FAILURE,
    PULLBACK,
    RANGE,
    STRUCTURAL_REVERSAL,
    POTENTIAL_REVERSAL,
    TRANSITION,
    TREND_DOWN,
    TREND_UP,
    WEAKENING,
)

TRANSITION_BARS_H1 = 20
TREND_STATES = {TREND_UP, TREND_DOWN}

TRANSITION_NAMES: dict[tuple[str, str], str] = {
    (TREND_UP, WEAKENING): "trend_to_weakening",
    (TREND_DOWN, WEAKENING): "trend_to_weakening",
    (WEAKENING, RANGE): "weakening_to_range",
    (WEAKENING, PULLBACK): "weakening_to_pullback",
    (RANGE, BREAKOUT): "range_to_breakout",
    (RANGE, TREND_UP): "range_to_trend",
    (RANGE, TREND_DOWN): "range_to_trend",
    (BREAKOUT, TREND_UP): "breakout_to_continuation",
    (BREAKOUT, TREND_DOWN): "breakout_to_continuation",
    (BREAKOUT, BREAKOUT_FAILURE): "breakout_to_failure",
    (TREND_UP, POTENTIAL_REVERSAL): "trend_to_possible_reversal",
    (TREND_DOWN, POTENTIAL_REVERSAL): "trend_to_possible_reversal",
    (POTENTIAL_REVERSAL, STRUCTURAL_REVERSAL): "possible_to_structural_reversal",
    (POTENTIAL_REVERSAL, TREND_UP): "reversal_invalidated_trend_resumes",
    (POTENTIAL_REVERSAL, TREND_DOWN): "reversal_invalidated_trend_resumes",
    (STRUCTURAL_REVERSAL, TREND_UP): "reversal_to_new_trend",
    (STRUCTURAL_REVERSAL, TREND_DOWN): "reversal_to_new_trend",
    (STRUCTURAL_REVERSAL, RANGE): "reversal_to_range",
    (PULLBACK, TREND_UP): "pullback_to_continuation",
    (PULLBACK, TREND_DOWN): "pullback_to_continuation",
    (PULLBACK, STRUCTURAL_REVERSAL): "pullback_to_reversal",
    (TREND_UP, STRUCTURAL_REVERSAL): "trend_to_structural_reversal",
    (TREND_DOWN, STRUCTURAL_REVERSAL): "trend_to_structural_reversal",
}


def analyze_transition(
    structures: dict[str, StructureReport],
    aois: dict,
    state: StateReport,
) -> dict[str, object]:
    """Evaluasi transisi dari ``state.prev_state`` ke ``state.state``."""
    h1 = structures.get("1h")
    from_state = state.prev_state
    to_state = state.state

    if from_state == to_state and state.transition is None:
        return {
            "available": False,
            "detected": False,
            "from_state": from_state,
            "to_state": to_state,
            "event": None,
            "confirmation_state": "NONE",
            "confirmation_level": None,
            "invalidation_price": None,
            "reasons": ["tidak ada perubahan state terdeteksi"],
            "evidence": [],
            "since_ts": state.since_ts,
            "since_utc": iso_utc(state.since_ts),
        }

    if state.transition is not None:
        event_name = str(state.transition.get("event", "state_transition"))
        note = str(state.transition.get("note", ""))
    else:
        event_name = TRANSITION_NAMES.get(
            (from_state, to_state), f"{str(from_state).lower()}_to_{str(to_state).lower()}"
        )
        note = ""

    proposed_state = _proposed_state(state, to_state)
    sweep, choch, close_beyond, level = _h1_evidence(h1, from_state, proposed_state)
    confirmed = bool((sweep and choch) or close_beyond)
    reasons: list[str] = []
    evidence: list[dict[str, object]] = []

    if sweep is not None:
        reasons.append(f"H1 liquidity sweep {sweep['direction']} @ {sweep['ts_utc']}")
        evidence.append(_evidence(sweep))
    if choch is not None:
        reasons.append(f"H1 CHoCH {choch['direction']} @ {choch['ts_utc']}")
        evidence.append(_evidence(choch))
    if close_beyond:
        reasons.append(f"H1 close menembus level invalidasi {level}")
    if not reasons:
        reasons.append("belum ada bukti H1 (sweep + CHoCH atau close menembus invalidasi)")

    invalidation_price = _invalidation_price(h1, proposed_state)
    return {
        "available": True,
        "detected": True,
        "from_state": from_state,
        "to_state": to_state,
        "event": event_name,
        "confirmation_state": "CONFIRMED" if confirmed else "PENDING",
        "confirmation_level": level,
        "invalidation_price": invalidation_price,
        "reasons": reasons,
        "evidence": evidence,
        "note": note,
        "since_ts": state.since_ts,
        "since_utc": iso_utc(state.since_ts),
    }


def _proposed_state(state: StateReport, emitted: str) -> str:
    if emitted == TRANSITION and state.transition is not None:
        target = state.transition.get("to")
        if isinstance(target, str):
            return target
    return emitted


def confirmed_transition_direction(
    state: StateReport, transition: dict[str, object]
) -> str | None:
    """Direction supported by the confirmed H1 transition's proposed target."""
    if not transition.get("detected") or transition.get("confirmation_state") != "CONFIRMED":
        return None
    from_state = str(transition.get("from_state", state.prev_state))
    to_state = _proposed_state(state, str(transition.get("to_state", state.state)))
    return {"BULLISH": "UP", "BEARISH": "DOWN"}.get(_target_direction(from_state, to_state))


def _h1_evidence(
    h1: StructureReport | None,
    from_state: str,
    to_state: str,
) -> tuple[dict | None, dict | None, bool, float | None]:
    if h1 is None or h1.last_ts is None:
        return None, None, False, None
    want = _target_direction(from_state, to_state)
    sweep = choch = None
    if want is not None:
        sweeps = [
            e
            for e in recent_events_as_of(h1, "1h", ("LIQUIDITY_SWEEP",), bars=TRANSITION_BARS_H1)
            if e["direction"] == want
        ]
        chochs = [
            e
            for e in recent_events_as_of(h1, "1h", ("CHoCH",), bars=TRANSITION_BARS_H1)
            if e["direction"] == want
        ]
        sweep = sweeps[-1] if sweeps else None
        choch = chochs[-1] if chochs else None

    level = _structure_invalidation(h1)
    price = h1.last_price
    close_beyond = False
    if level is not None and price is not None and price > 0:
        direction = _close_direction(from_state, to_state)
        if direction == "DOWN":
            close_beyond = price < level
        elif direction == "UP":
            close_beyond = price > level
    return sweep, choch, close_beyond, level


def _target_direction(from_state: str, to_state: str) -> str | None:
    if to_state == STRUCTURAL_REVERSAL:
        return "BEARISH" if from_state == TREND_UP else "BULLISH"
    if to_state == POTENTIAL_REVERSAL:
        return "BEARISH" if from_state == TREND_UP else "BULLISH"
    if to_state in (TREND_UP, BREAKOUT):
        return "BULLISH"
    if to_state in (TREND_DOWN, BREAKOUT_FAILURE):
        return "BEARISH"
    return None


def _close_direction(from_state: str, to_state: str) -> str | None:
    if to_state in (TREND_DOWN, BREAKOUT_FAILURE):
        return "DOWN"
    if to_state in (TREND_UP,):
        return "UP"
    if to_state == STRUCTURAL_REVERSAL:
        return "DOWN" if from_state == TREND_UP else "UP"
    if to_state == POTENTIAL_REVERSAL:
        return "DOWN" if from_state == TREND_UP else "UP"
    return None


def _structure_invalidation(h1: StructureReport) -> float | None:
    structural = [
        e
        for e in h1.events
        if e["event"] in ("BOS", "CHoCH")
        and e.get("invalidation_price") is not None
        and confirmed_event_as_of(h1, e)
    ]
    if not structural:
        return None
    return round(float(structural[-1]["invalidation_price"]), 8)


def _invalidation_price(h1: StructureReport | None, to_state: str) -> float | None:
    if h1 is None or not h1.swings:
        return None
    if to_state in (TREND_DOWN, BREAKOUT_FAILURE):
        candidates = [s for s in h1.swings if s.kind == "HIGH"]
    elif to_state == TREND_UP:
        candidates = [s for s in h1.swings if s.kind == "LOW"]
    else:
        return None
    if not candidates:
        return None
    return round(float(candidates[-1].price), 8)


def _evidence(event: dict[str, object]) -> dict[str, object]:
    return {
        "type": str(event["event"]),
        "timeframe": str(event["timeframe"]),
        "direction": str(event["direction"]),
        "ts": int(event["ts"]),
        "ts_utc": event["ts_utc"],
        "price": event["price"],
        "event_id": event["event_id"],
    }
