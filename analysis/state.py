"""Market state engine — 11 state dengan hysteresis dan konfirmasi.

State: TRENDING_UP, TRENDING_DOWN, TREND_WEAKENING, PULLBACK, RANGE,
BREAKOUT, BREAKOUT_FAILURE, POTENTIAL_REVERSAL, STRUCTURAL_REVERSAL,
TRANSITION, UNCERTAIN.

Aturan (dokumen arsitektur §3.4):
- perpindahan state butuh N candle closed (H1 N=2, LTF N=3) atau event
  struktural terkonfirmasi (BOS/CHoCH);
- TRANSITION wajib sebelum flip arah tren H1;
- flip dua kali dalam <= 5 candle tanpa event baru diblokir (cooldown).

Heuristic, bukan prediksi tervalidasi.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from analysis.aoi import AOIReport
from analysis.mtf import DISPLAY, iso_utc, timeframe_ms
from analysis.structure import StructureReport, analyze_structure, confirmed_event_as_of

TREND_UP = "TRENDING_UP"
TREND_DOWN = "TRENDING_DOWN"
WEAKENING = "TREND_WEAKENING"
PULLBACK = "PULLBACK"
RANGE = "RANGE"
BREAKOUT = "BREAKOUT"
BREAKOUT_FAILURE = "BREAKOUT_FAILURE"
POTENTIAL_REVERSAL = "POTENTIAL_REVERSAL"
STRUCTURAL_REVERSAL = "STRUCTURAL_REVERSAL"
TRANSITION = "TRANSITION"
UNCERTAIN = "UNCERTAIN"

ALL_STATES = (
    TREND_UP,
    TREND_DOWN,
    WEAKENING,
    PULLBACK,
    RANGE,
    BREAKOUT,
    BREAKOUT_FAILURE,
    POTENTIAL_REVERSAL,
    STRUCTURAL_REVERSAL,
    TRANSITION,
    UNCERTAIN,
)

CONFIRM_BARS = {"1h": 2, "15m": 3, "5m": 3, "1m": 3}
RECENT_BARS = {"1h": 3, "15m": 5, "5m": 5, "1m": 6}
COOLDOWN_BARS_H1 = 5
STRUCTURAL_EVENTS = ("BOS", "CHoCH", "BREAKOUT", "FAILED_BREAKOUT")

TREND_STATES = {TREND_UP, TREND_DOWN}
DIRECTION = {
    TREND_UP: "UP",
    TREND_DOWN: "DOWN",
    WEAKENING: "NEUTRAL",
    PULLBACK: "NEUTRAL",
    RANGE: "NEUTRAL",
    BREAKOUT: "NEUTRAL",
    BREAKOUT_FAILURE: "NEUTRAL",
    POTENTIAL_REVERSAL: "NEUTRAL",
    STRUCTURAL_REVERSAL: "NEUTRAL",
    TRANSITION: "NEUTRAL",
    UNCERTAIN: "NEUTRAL",
}


@dataclass
class StateReport:
    timeframe: str
    state: str
    prev_state: str
    direction: str
    reason: list[str] = field(default_factory=list)
    supporting_event_ids: list[str] = field(default_factory=list)
    since_ts: int | None = None
    cooldown_applied: bool = False
    transition: dict[str, object] | None = None
    bias: dict[str, str] = field(default_factory=dict)

    def summary(self) -> dict[str, object]:
        return {
            "timeframe": self.timeframe,
            "display_timeframe": DISPLAY.get(self.timeframe, self.timeframe),
            "state": self.state,
            "prev_state": self.prev_state,
            "direction": self.direction,
            "reason": list(self.reason),
            "supporting_event_ids": list(self.supporting_event_ids),
            "since_ts": self.since_ts,
            "since_utc": iso_utc(self.since_ts),
            "cooldown_applied": self.cooldown_applied,
            "transition": self.transition,
            "bias": dict(self.bias),
        }


def _window_bars(timeframe: str) -> int:
    return RECENT_BARS.get(timeframe, 3)


def _recent_events(
    structure: StructureReport,
    timeframe: str,
    types: tuple[str, ...],
    *,
    bars: int | None = None,
    confirmed_only: bool = True,
) -> list[dict[str, object]]:
    if structure.last_ts is None:
        return []
    last_ts = int(structure.last_ts)
    window = bars if bars is not None else _window_bars(timeframe)
    start_ts = last_ts - window * timeframe_ms(timeframe)
    return [
        e
        for e in structure.events
        if e["event"] in types
        and start_ts <= int(e["ts"]) <= last_ts
        and (not confirmed_only or confirmed_event_as_of(structure, e))
    ]


def _latest(events: list[dict[str, object]]) -> dict[str, object] | None:
    if not events:
        return None
    return max(events, key=lambda e: int(e["ts"]))


def candidate_state(
    structure: StructureReport, timeframe: str
) -> dict[str, object]:
    """Kandidat state dari struktur satu timeframe (tanpa hysteresis)."""
    if structure.bars == 0 or structure.last_ts is None:
        return {
            "state": UNCERTAIN,
            "direction": "NEUTRAL",
            "reason": ["data tidak cukup"],
            "event_ids": [],
            "since_ts": None,
        }

    trend = structure.trend or {}
    trend_dir = trend.get("trend")
    weakening = bool(trend.get("weakening"))
    last_ts = int(structure.last_ts)
    weakening_dir = "NEUTRAL"
    if weakening:
        if trend.get("last_high") == "LH" and trend.get("last_low") == "HL":
            weakening_dir = "UP"
        elif trend.get("last_high") == "HH" and trend.get("last_low") == "LL":
            weakening_dir = "DOWN"

    choch = _latest(_recent_events(structure, timeframe, ("CHoCH",)))
    sweeps = _recent_events(structure, timeframe, ("LIQUIDITY_SWEEP",))
    if choch is not None:
        sweep_match = any(
            s["direction"] == choch["direction"] for s in sweeps
        )
        if sweep_match:
            return {
                "state": STRUCTURAL_REVERSAL,
                "direction": "UP" if choch["direction"] == "BULLISH" else "DOWN",
                "reason": [
                    f"CHoCH {choch['direction']} + liquidity sweep pada {choch['display_timeframe']}",
                ],
                "event_ids": [str(choch["event_id"])]
                + [str(s["event_id"]) for s in sweeps],
                "since_ts": int(choch["ts"]),
            }

    failed = _latest(_recent_events(structure, timeframe, ("FAILED_BREAKOUT",)))
    if failed is not None:
        return {
            "state": BREAKOUT_FAILURE,
            "direction": "UP" if failed["direction"] == "BULLISH" else "DOWN",
            "reason": ["failed breakout terkonfirmasi"],
            "event_ids": [str(failed["event_id"])],
            "since_ts": int(failed["ts"]),
        }

    window_breakouts = [
        e
        for e in _recent_events(
            structure, timeframe, ("BREAKOUT",), confirmed_only=False
        )
        if e.get("confirmation_state") != "INVALIDATED"
    ]
    breakout = _latest(
        [
            e
            for e in window_breakouts
            if confirmed_event_as_of(structure, e)
        ]
    )
    if breakout is None:
        # PENDING hanya direpresentasikan sebagai bukti pending (bukan
        # BREAKOUT terkonfirmasi / tidak melewati hysteresis).
        breakout = _latest(
            [
                e
                for e in window_breakouts
                if e.get("confirmation_state") == "PENDING"
            ]
        )
    if breakout is not None:
        return {
            "state": BREAKOUT,
            "direction": "UP" if breakout["direction"] == "BULLISH" else "DOWN",
            "reason": [
                f"breakout {breakout['direction']} ({breakout['confirmation_state']})"
            ],
            "event_ids": [str(breakout["event_id"])],
            "since_ts": int(breakout["ts"]),
        }

    trend_context = (
        trend_dir if trend_dir in ("UP", "DOWN") else weakening_dir
    )
    if weakening and sweeps and trend_context in ("UP", "DOWN"):
        opposite = "BEARISH" if trend_context == "UP" else "BULLISH"
        sweep = _latest([s for s in sweeps if s["direction"] == opposite])
        if sweep is not None:
            return {
                "state": POTENTIAL_REVERSAL,
                "direction": "DOWN" if opposite == "BEARISH" else "UP",
                "reason": [
                    "tren melemah",
                    f"liquidity sweep {opposite} melawan tren",
                ],
                "event_ids": [str(sweep["event_id"])],
                "since_ts": int(sweep["ts"]),
            }

    if weakening and trend_dir == "MIXED":
        return _trend_result(
            WEAKENING,
            weakening_dir,
            [
                "struktur campuran "
                f"({trend.get('last_high')}/{trend.get('last_low')}): tren melemah"
            ],
            structure,
            last_ts,
        )

    if trend_dir == "UP":
        if structure.pullback:
            return {
                "state": PULLBACK,
                "direction": "UP",
                "reason": [
                    f"pullback {structure.pullback['retracement_pct']}% dalam tren naik"
                ],
                "event_ids": [],
                "since_ts": int(structure.pullback["ts"]),
            }
        return _trend_result(TREND_UP, "UP", ["struktur HH + HL"], structure, last_ts)

    if trend_dir == "DOWN":
        if structure.pullback:
            return {
                "state": PULLBACK,
                "direction": "DOWN",
                "reason": [
                    f"pullback {structure.pullback['retracement_pct']}% dalam tren turun"
                ],
                "event_ids": [],
                "since_ts": int(structure.pullback["ts"]),
            }
        return _trend_result(TREND_DOWN, "DOWN", ["struktur LH + LL"], structure, last_ts)

    if structure.range is not None:
        return {
            "state": RANGE,
            "direction": "NEUTRAL",
            "reason": [
                f"range {structure.range['width_atr']}x ATR tanpa tren jelas"
            ],
            "event_ids": [],
            "since_ts": int(structure.range["ts"]),
        }

    return {
        "state": UNCERTAIN,
        "direction": "NEUTRAL",
        "reason": ["struktur tidak menentukan (mixed/undefined)"],
        "event_ids": [],
        "since_ts": last_ts,
    }


def _trend_result(
    state: str,
    direction: str,
    reasons: list[str],
    structure: StructureReport,
    last_ts: int,
) -> dict[str, object]:
    structural = _latest(
        [
            e
            for e in structure.events
            if e["event"] in ("BOS", "CHoCH")
            and confirmed_event_as_of(structure, e)
        ]
    )
    return {
        "state": state,
        "direction": direction,
        "reason": reasons,
        "event_ids": [str(structural["event_id"])] if structural else [],
        "since_ts": int(structural["ts"]) if structural else last_ts,
    }


def evaluate_state(
    context,
    structures: dict[str, StructureReport],
    aois: dict[str, AOIReport],
    primary: str = "1h",
) -> StateReport:
    """State utama (default H1) dengan hysteresis, cooldown, dan transisi."""
    if primary not in structures or structures[primary].bars == 0:
        return StateReport(
            timeframe=primary,
            state=UNCERTAIN,
            prev_state=UNCERTAIN,
            direction="NEUTRAL",
            reason=["data utama tidak tersedia"],
        )

    structure = structures[primary]
    current = candidate_state(structure, primary)
    prev = _prev_candidate(context, primary)
    confirm_bars = CONFIRM_BARS[primary]

    state = str(current["state"])
    prev_state = str(prev["state"])
    cooldown = False
    transition = None
    reasons = list(current["reason"])
    event_ids = list(current["event_ids"])

    changed = state != prev_state
    structural_recent = _recent_events(
        structure,
        primary,
        STRUCTURAL_EVENTS,
        bars=COOLDOWN_BARS_H1 if primary == "1h" else None,
    )
    # BREAKOUT yang hanya bertumpu pada event PENDING belum terkonfirmasi:
    # tidak boleh melewati hysteresis walau ada event struktural lain.
    pending_breakout = state == BREAKOUT and not _recent_events(
        structure, primary, ("BREAKOUT",)
    )

    rolling_hold = (
        _h1_cooldown_hold(context, structure, state, structural_recent)
        if primary == "1h" else None
    )
    if rolling_hold is not None:
        state, held_direction = rolling_hold
        prev_state = state
        cooldown = True
        reasons.append("perubahan berulang dalam 5 candle H1 tanpa event struktural baru → tahan state sebelumnya")
    elif changed and (not structural_recent or pending_breakout):
        cur_dir = DIRECTION.get(state, "NEUTRAL")
        prev_dir = DIRECTION.get(prev_state, "NEUTRAL")
        flip = (
            state in TREND_STATES
            and prev_state in TREND_STATES
            and cur_dir != prev_dir
        )
        if flip:
            state = TRANSITION
            transition = {
                "detected": True,
                "from": prev_state,
                "to": str(current["state"]),
                "event": "trend_flip_without_structural_event",
                "confirmation_level": None,
                "invalidation": None,
                "note": "flip arah tren tanpa event struktural → TRANSITION sementara",
            }
            reasons.append("flip arah tanpa event struktural → TRANSITION")
        elif pending_breakout or not _has_consecutive_candidates(
            context, structure, current, primary, confirm_bars
        ):
            state = prev_state if prev_state != UNCERTAIN else UNCERTAIN
            cooldown = True
            reasons.append(
                f"perubahan belum terkonfirmasi {confirm_bars} candle → tahan state sebelumnya"
            )

    if (
        prev_state in TREND_STATES
        and state in TREND_STATES
        and DIRECTION[state] != DIRECTION[prev_state]
        and transition is None
    ):
        state = TRANSITION
        transition = {
            "detected": True,
            "from": prev_state,
            "to": str(current["state"]),
            "event": "direct_trend_flip_blocked",
            "confirmation_level": None,
            "invalidation": None,
            "note": "flip langsung antar tren diblokir; wajib TRANSITION",
        }
        reasons.append("flip langsung antar tren diblokir → TRANSITION")

    bias = {}
    for tf in structures:
        cand = candidate_state(structures[tf], tf)
        bias[tf] = str(cand["direction"])

    since_ts = current.get("since_ts")
    direction = (
        str(current.get("direction", "NEUTRAL"))
        if state == str(current["state"])
        else DIRECTION.get(state, "NEUTRAL")
    )
    if rolling_hold is not None:
        direction = held_direction
    return StateReport(
        timeframe=primary,
        state=state,
        prev_state=prev_state,
        direction=direction,
        reason=reasons,
        supporting_event_ids=event_ids,
        since_ts=int(since_ts) if since_ts is not None else structure.last_ts,
        cooldown_applied=cooldown,
        transition=transition,
        bias=bias,
    )


def _prev_candidate(context, timeframe: str) -> dict[str, object]:
    """Kandidat state pada N candle sebelumnya (untuk hysteresis deterministik)."""
    bars = CONFIRM_BARS[timeframe]
    df = context.frames.get(timeframe)
    if df is None or len(df) <= bars + 1:
        return {"state": UNCERTAIN, "direction": "NEUTRAL"}
    truncated = df.iloc[:-bars].reset_index(drop=True)
    structure = analyze_structure(
        truncated, timeframe, asof_ms=getattr(context, "cutoff_ms", None)
    )
    return candidate_state(structure, timeframe)


def _has_consecutive_candidates(
    context,
    report: StructureReport,
    current: dict[str, object],
    timeframe: str,
    bars: int,
) -> bool:
    """Replay each preceding closed candle and require an unbroken match."""
    frame = context.frames.get(timeframe)
    cutoff = report.closed_through_ms
    if cutoff is None or frame is None or len(frame) < bars:
        return False
    tail = frame["timestamp"].iloc[-bars:]
    step = timeframe_ms(timeframe)
    if int(tail.iloc[-1]) != report.last_ts or not tail.diff().iloc[1:].eq(step).all():
        return False
    expected = current["state"], current["direction"]
    for offset in range(1, bars):
        prefix = analyze_structure(
            frame.iloc[:-offset], timeframe, asof_ms=cutoff - offset * step
        )
        candidate = candidate_state(prefix, timeframe)
        if (candidate["state"], candidate["direction"]) != expected:
            return False
    return True


def _event_available_at(event: dict[str, object]) -> int:
    confirmed_at = event.get("confirmed_at_ts")
    return int(event["ts"] if confirmed_at is None else confirmed_at)


def _h1_cooldown_hold(
    context,
    report: StructureReport,
    target: str,
    structural_recent: list[dict[str, object]],
) -> tuple[str, str] | None:
    """Reconstruct recent qualified H1 changes from closed prefixes, without session state."""
    frame = context.frames.get("1h")
    cutoff = report.closed_through_ms
    if frame is None or frame.empty or cutoff is None:
        return None
    if int(frame["timestamp"].iloc[-1]) != report.last_ts:
        return None

    step = timeframe_ms("1h")
    bars = CONFIRM_BARS["1h"]
    history_size = min(len(frame) - 1, COOLDOWN_BARS_H1 + 2 * bars - 1)
    eligible_since = cutoff - COOLDOWN_BARS_H1 * step
    stable = previous = None
    last_close = last_change = None
    streak = 0
    for offset in range(history_size, 0, -1):
        prefix = frame.iloc[:-offset]
        bar_open = int(prefix["timestamp"].iloc[-1])
        bar_close = bar_open + step
        if last_close is not None and bar_open != last_close:
            stable = previous = last_change = None
            streak = 0
        last_close = bar_close
        historical = analyze_structure(prefix, "1h", asof_ms=bar_close)
        candidate = candidate_state(historical, "1h")
        key = str(candidate["state"]), str(candidate["direction"])
        streak = streak + 1 if key == previous else 1
        previous = key
        if key[0] == UNCERTAIN or key == stable:
            continue
        if key[0] == BREAKOUT and not _recent_events(historical, "1h", ("BREAKOUT",)):
            continue
        evidence = _recent_events(historical, "1h", STRUCTURAL_EVENTS, bars=COOLDOWN_BARS_H1)
        if streak < bars and not any(
            _event_available_at(event) > bar_open
            or (event.get("confirmed_at_ts") is None and int(event["ts"]) == bar_open)
            for event in evidence
        ):
            continue
        if stable is not None and stable[0] != key[0]:
            if (
                last_change is not None
                and bar_close - last_change <= COOLDOWN_BARS_H1 * step
                and not any(_event_available_at(event) > last_change for event in evidence)
            ):
                continue
            if stable[0] in TREND_STATES and key[0] in TREND_STATES:
                key = TRANSITION, "NEUTRAL"
            last_change = bar_close
        stable = key

    if stable is None or stable[0] == target or last_change is None or last_change < eligible_since:
        return None
    if any(_event_available_at(event) > last_change for event in structural_recent):
        return None
    return stable
