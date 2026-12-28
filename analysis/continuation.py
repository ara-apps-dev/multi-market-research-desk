"""Analisis kontinuasi multi-timeframe (HTF context → LTF konfirmasi).

Contoh yang didukung: H1 bullish + M15 pullback ke demand + M5 CHoCH bullish
+ konfirmasi M1 → label ``POTENTIAL BULLISH CONTINUATION`` (bukan jaminan entry).

Heuristic scoring, bukan prediksi tervalidasi. Tanpa perintah BUY/SELL.
"""

from __future__ import annotations

from analysis.structure import StructureReport, estimate_rr, recent_events_as_of
from analysis.state import StateReport, TREND_DOWN, TREND_UP, PULLBACK

WEIGHTS = {
    "htf_alignment": 30,
    "pullback_quality": 15,
    "aoi_reaction": 15,
    "momentum": 15,
    "structure_confirmation": 15,
    "breakout_retest": 10,
}
RR_PENALTY_THRESHOLD = 1.5


def _recent_confirmed(
    structure: StructureReport,
    types: tuple[str, ...],
    *,
    bars: int = 8,
) -> list[dict[str, object]]:
    """Confirmed M5 evidence within the existing lookback window."""
    return recent_events_as_of(structure, "5m", types, bars=bars)


def analyze_continuation(
    structures: dict[str, StructureReport],
    aois: dict,
    state: StateReport,
) -> dict[str, object]:
    direction = _direction(state, structures)
    if direction is None:
        return {
            "available": False,
            "direction": None,
            "label": "NO CONTINUATION",
            "score": 0,
            "components": {},
            "reasons_for": [],
            "reasons_against": ["tidak ada bias HTF yang jelas"],
            "rr": None,
            "entry_area": None,
            "invalidation_price": None,
            "targets": [],
        }

    h1 = structures.get("1h")
    m15 = structures.get("15m")
    m5 = structures.get("5m")
    price = _price(structures)
    bias_word = "BULLISH" if direction == "UP" else "BEARISH"
    aoi_bias = bias_word
    reasons_for: list[str] = []
    reasons_against: list[str] = []
    components: dict[str, float] = {}

    # 1. HTF alignment
    htf_score = 0.0
    if h1 is not None:
        if direction == "UP" and state.state in (TREND_UP, PULLBACK):
            htf_score = 30.0
            reasons_for.append("H1 struktur naik selaras")
        elif direction == "DOWN" and state.state in (TREND_DOWN, PULLBACK):
            htf_score = 30.0
            reasons_for.append("H1 struktur turun selaras")
        elif state.direction == direction:
            htf_score = 18.0
            reasons_for.append("H1 bias selaras (belum tren penuh)")
        else:
            reasons_against.append("H1 tidak selaras dengan arah kontinuasi")
        if m15 is not None:
            opposite = "DOWN" if direction == "UP" else "UP"
            if state.bias.get("15m") == opposite:
                htf_score = max(0.0, htf_score - 15.0)
                reasons_against.append("M15 berlawanan arah dengan H1")
    components["htf_alignment"] = htf_score

    # 2. Pullback quality
    pullback_score = 0.0
    for tf, report in (("15m", m15), ("5m", m5)):
        if report is None or not report.pullback:
            continue
        pb_dir = report.pullback["direction"]
        if pb_dir == bias_word:
            pullback_score = 15.0 if tf == "15m" else 10.0
            reasons_for.append(
                f"{report.pullback['display_timeframe']} pullback "
                f"{report.pullback['retracement_pct']}% searah"
            )
            break
        reasons_against.append(f"pullback {report.pullback['display_timeframe']} berlawanan")
    components["pullback_quality"] = pullback_score

    # 3. AOI reaction
    aoi_score = 0.0
    zone = _nearest_zone(aois.get("15m"), price, aoi_bias)
    if zone is None:
        zone = _nearest_zone(aois.get("5m"), price, aoi_bias)
    if zone is not None:
        distance = _distance(price, zone)
        atr = _atr(structures.get("15m"))
        if distance == 0:
            aoi_score = 15.0
            reasons_for.append(f"harga berada di dalam AOI {zone['type']} ({zone['display_timeframe']})")
        elif atr > 0 and distance <= 0.75 * atr:
            aoi_score = 8.0
            reasons_for.append(f"harga dekat AOI {zone['type']} ({zone['display_timeframe']})")
    components["aoi_reaction"] = aoi_score

    # 4. Momentum preservation
    momentum_score = 0.0
    if m5 is not None:
        bos = _recent_confirmed(m5, ("BOS",))
        if any(e["direction"] == bias_word for e in bos):
            momentum_score = 15.0
            reasons_for.append("M5 BOS searah (momentum bertahan)")
        elif m5.bias == bias_word:
            momentum_score = 7.0
    components["momentum"] = momentum_score

    # 5. Structure confirmation
    confirm_score = 0.0
    if m5 is not None:
        choch = _recent_confirmed(m5, ("CHoCH",))
        if any(e["direction"] == bias_word for e in choch):
            confirm_score = 15.0
            reasons_for.append("M5 CHoCH searah (konfirmasi struktur lokal)")
        else:
            bos = _recent_confirmed(m5, ("BOS",))
            if any(e["direction"] == bias_word for e in bos):
                confirm_score = 8.0
    components["structure_confirmation"] = confirm_score

    # 6. Breakout / retest
    breakout_score = 0.0
    if m5 is not None:
        br = _recent_confirmed(m5, ("BREAKOUT", "RETEST"))
        if any(e["direction"] == bias_word for e in br):
            breakout_score = 10.0
            reasons_for.append("M5 breakout/retest searah")
        failed = _recent_confirmed(m5, ("FAILED_BREAKOUT",))
        if any(e["direction"] == bias_word for e in failed):
            breakout_score = 0.0
            reasons_against.append("M5 failed breakout searah")
    components["breakout_retest"] = breakout_score

    score = int(round(sum(components.values())))

    rr = _rr_plan(structures, aois, direction, price)
    if rr.get("rr") is not None and rr["rr"] < RR_PENALTY_THRESHOLD:
        score = max(0, score - 10)
        reasons_against.append(f"R:R {rr['rr']:.2f} < {RR_PENALTY_THRESHOLD}")
    elif rr.get("rr") is not None:
        reasons_for.append(f"R:R {rr['rr']:.2f}")

    if score >= 80:
        label = f"POTENTIAL {bias_word} CONTINUATION"
    elif score >= 60:
        label = "CONTINUATION WATCH"
    else:
        label = "NO CONTINUATION"
        reasons_against.append("skor di bawah ambang kontinuasi")

    return {
        "available": score >= 60,
        "direction": bias_word,
        "label": label,
        "score": score,
        "components": {k: round(v, 1) for k, v in components.items()},
        "reasons_for": reasons_for,
        "reasons_against": reasons_against,
        "rr": rr,
        "entry_area": rr.get("entry_area"),
        "invalidation_price": rr.get("invalidation_price"),
        "targets": rr.get("targets", []),
    }


def _direction(state: StateReport, structures: dict[str, StructureReport]) -> str | None:
    if state.direction == "UP":
        return "UP"
    if state.direction == "DOWN":
        return "DOWN"
    h1 = structures.get("1h")
    if h1 is not None and h1.bias == "BULLISH":
        return "UP"
    if h1 is not None and h1.bias == "BEARISH":
        return "DOWN"
    return None


def _price(structures: dict[str, StructureReport]) -> float:
    for tf in ("1m", "5m", "15m", "1h"):
        report = structures.get(tf)
        if report is not None and report.last_price is not None:
            return float(report.last_price)
    return 0.0


def _atr(report: StructureReport | None) -> float:
    return float(report.atr) if report is not None else 0.0


def _nearest_zone(aoi, price: float, bias: str):
    if aoi is None:
        return None
    return aoi.nearest(price, bias, max_distance_atr=2.5)


def _distance(price: float, zone: dict[str, object]) -> float:
    lower = float(zone["lower"])
    upper = float(zone["upper"])
    if lower <= price <= upper:
        return 0.0
    return price - upper if price > upper else lower - price


def _rr_plan(
    structures: dict[str, StructureReport],
    aois: dict,
    direction: str,
    price: float,
) -> dict[str, object]:
    zone_bias = "BULLISH" if direction == "UP" else "BEARISH"
    opposite = "BEARISH" if direction == "UP" else "BULLISH"
    entry_zone = _nearest_zone(aois.get("15m"), price, zone_bias)
    target_zone = aois.get("15m").nearest(price, opposite) if aois.get("15m") else None

    invalidation: float | None = None
    if entry_zone is not None:
        invalidation = float(entry_zone["lower"] if direction == "UP" else entry_zone["upper"])
    if invalidation is None:
        m15 = structures.get("15m")
        if m15 is not None and m15.swings:
            last_low = max(
                (s for s in m15.swings if s.kind == "LOW"),
                key=lambda s: s.index,
                default=None,
            )
            last_high = max(
                (s for s in m15.swings if s.kind == "HIGH"),
                key=lambda s: s.index,
                default=None,
            )
            if direction == "UP" and last_low is not None:
                invalidation = float(last_low.price)
            elif direction == "DOWN" and last_high is not None:
                invalidation = float(last_high.price)

    targets: list[float] = []
    if target_zone is not None:
        targets.append(
            float(target_zone["lower"] if direction == "UP" else target_zone["upper"])
        )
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
        targets.append(price + 2.0 * risk if direction == "UP" else price - 2.0 * risk)
    rr = estimate_rr(price, invalidation, targets[0])
    return {
        "entry_area": round(price, 8),
        "invalidation_price": round(invalidation, 8),
        "targets": [round(t, 8) for t in targets],
        "risk": rr["risk"],
        "reward": rr["reward"],
        "rr": rr["rr"],
        "valid": rr["valid"],
    }
