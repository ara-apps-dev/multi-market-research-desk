"""Analisis reversal bertingkat (early warning → HTF confirmation).

Aturan utama (dokumen arsitektur §3.5 dan §8 area 4):
- satu CHoCH M1 **bukan** reversal H1;
- reversal H1 hanya diklaim bila ada bukti di H1 (sweep + CHoCH, atau
  CHoCH + BOS berlawanan, atau close menembus level invalidasi H1);
- peringatan LTF saja dilabeli ``EARLY WARNING (LTF only)``.

Heuristic berbasis price structure OHLCV. Bukan prediksi tervalidasi.
"""

from __future__ import annotations

from analysis.structure import StructureReport, confirmed_event_as_of, recent_events_as_of
from analysis.state import (
    StateReport,
    TREND_DOWN,
    TREND_UP,
    TREND_STATES,
)

EARLY_WARNING = "EARLY WARNING"
POTENTIAL_REVERSAL_LABEL = "POTENTIAL REVERSAL"
STRUCTURAL_REVERSAL_LABEL = "STRUCTURAL REVERSAL"
HTF_REVERSAL_LABEL = "HTF REVERSAL CONFIRMED"
NO_REVERSAL = "NO REVERSAL"

TIER_NONE = 0
TIER_EARLY = 1
TIER_POTENTIAL = 2
TIER_STRUCTURAL = 3
TIER_HTF = 4

WEIGHTS = {
    "htf_aoi": 15,
    "trend_weakening": 15,
    "failed_breakout": 15,
    "liquidity_sweep": 15,
    "choch": 15,
    "opposite_bos": 15,
    "momentum_shift": 5,
    "rejection": 5,
}

HTF_BARS = {"1h": 12, "15m": 12, "5m": 12, "1m": 12}


def _recent_available_events(
    report: StructureReport | None, timeframe: str, types: tuple[str, ...]
) -> list[dict[str, object]]:
    if report is None:
        return []
    return recent_events_as_of(report, timeframe, types, bars=HTF_BARS[timeframe])


def analyze_reversal(
    structures: dict[str, StructureReport],
    aois: dict,
    state: StateReport,
) -> dict[str, object]:
    """Skor reversal berlawanan tren H1 dominan, dengan tier konfirmasi."""
    h1 = structures.get("1h")
    trend = _htf_trend(h1, state)
    if trend is None:
        return _empty("tidak ada tren H1 dominan yang bisa dibalik")

    reverse_dir = "DOWN" if trend == "UP" else "UP"
    trend_word = "BULLISH" if trend == "UP" else "BEARISH"
    reverse_word = "BEARISH" if reverse_dir == "DOWN" else "BULLISH"
    price = _price(structures)

    checklist: dict[str, bool] = {}
    evidence: list[dict[str, object]] = []
    reasons_for: list[str] = []
    reasons_against: list[str] = []

    # 1. Harga bereaksi di AOI HTF yang berlawanan arah tren.
    htf_zone = None
    if aois.get("1h") is not None and price > 0:
        htf_zone = aois["1h"].nearest(price, reverse_word, max_distance_atr=1.0)
    checklist["htf_aoi"] = htf_zone is not None
    if htf_zone is not None:
        reasons_for.append(
            f"harga dekat AOI H1 {htf_zone['type']} ({htf_zone['bias']})"
        )
        evidence.append(
            {"type": "HTF_AOI", "timeframe": "1h", "zone_id": htf_zone["id"]}
        )

    # 2. Tren H1 melemah.
    weakening = bool((h1.trend or {}).get("weakening")) if h1 is not None else False
    checklist["trend_weakening"] = weakening
    if weakening:
        reasons_for.append("struktur H1 melemah (swing tidak lagi progresif)")

    # 3. Failed breakout searah tren (bull trap / bear trap).
    failed = _recent_available_events(h1, "1h", ("FAILED_BREAKOUT",))
    failed_match = [e for e in failed if e["direction"] == trend_word]
    checklist["failed_breakout"] = bool(failed_match)
    if failed_match:
        last = failed_match[-1]
        reasons_for.append(f"failed breakout H1 {trend_word} pada {last['ts_utc']}")
        evidence.append(_evidence(last))

    # 4. Liquidity sweep berlawanan tren di H1.
    sweeps = _recent_available_events(h1, "1h", ("LIQUIDITY_SWEEP",))
    sweep_match = [e for e in sweeps if e["direction"] == reverse_word]
    checklist["liquidity_sweep"] = bool(sweep_match)
    if sweep_match:
        last = sweep_match[-1]
        reasons_for.append(
            f"liquidity sweep H1 {reverse_word} pada level {last['level']}"
        )
        evidence.append(_evidence(last))

    # 5. CHoCH H1 berlawanan tren.
    chochs = _recent_available_events(h1, "1h", ("CHoCH",))
    choch_match = [e for e in chochs if e["direction"] == reverse_word]
    checklist["choch"] = bool(choch_match)
    if choch_match:
        last = choch_match[-1]
        reasons_for.append(f"CHoCH H1 {reverse_word} pada {last['ts_utc']}")
        evidence.append(_evidence(last))
    else:
        reasons_against.append("belum ada CHoCH H1 berlawanan tren")

    # 6. BOS H1 berlawanan tren (konfirmasi struktur penuh).
    bos = _recent_available_events(h1, "1h", ("BOS",))
    bos_match = [e for e in bos if e["direction"] == reverse_word]
    checklist["opposite_bos"] = bool(bos_match)
    if bos_match:
        last = bos_match[-1]
        reasons_for.append(f"BOS H1 {reverse_word} mengonfirmasi perubahan struktur")
        evidence.append(_evidence(last))

    # 7. Pergeseran momentum di M15/M5.
    momentum = False
    for tf in ("15m", "5m"):
        opp = [
            e
            for e in _recent_available_events(structures.get(tf), tf, ("BOS", "CHoCH"))
            if e["direction"] == reverse_word
        ]
        if opp:
            momentum = True
            evidence.append(_evidence(opp[-1]))
            break
    checklist["momentum_shift"] = momentum
    if momentum:
        reasons_for.append("LTF menampilkan pergeseran momentum berlawanan")

    # 8. Rejection lokal (M5/M1) berlawanan tren.
    rejection = False
    for tf in ("5m", "1m"):
        opp = [
            e
            for e in _recent_available_events(
                structures.get(tf), tf, ("LIQUIDITY_SWEEP", "CHoCH", "FAILED_BREAKOUT")
            )
            if e["direction"] == reverse_word
        ]
        if opp:
            rejection = True
            evidence.append(_evidence(opp[-1]))
            break
    checklist["rejection"] = rejection

    score = int(
        round(sum(WEIGHTS[k] for k, hit in checklist.items() if hit))
    )
    htf_evidence = any(
        checklist[k]
        for k in ("trend_weakening", "failed_breakout", "liquidity_sweep", "choch", "opposite_bos")
    )
    ltf_only = (not htf_evidence) and (momentum or rejection)

    tier, label = _tier(score, checklist, htf_evidence=htf_evidence, ltf_only=ltf_only)
    if ltf_only:
        label = f"{EARLY_WARNING} (LTF only)"
        reasons_against.append(
            "bukti hanya di M5/M1 — CHoCH M1 tunggal bukan reversal H1"
        )

    confirmation_level = _confirmation_level(h1, reverse_dir, price)
    invalidation_price = _invalidation_price(h1, reverse_dir)

    if label == NO_REVERSAL:
        reasons_against.append("bukti reversal belum memenuhi ambang minimum")

    return {
        "available": tier >= TIER_EARLY,
        "direction": reverse_dir,
        "label": label,
        "tier": tier,
        "score": score,
        "against_trend": trend,
        "checklist": checklist,
        "evidence": evidence,
        "reasons_for": reasons_for,
        "reasons_against": reasons_against,
        "htf_confirmed": tier == TIER_HTF,
        "ltf_only": ltf_only,
        "confirmation_level": confirmation_level,
        "invalidation_price": invalidation_price,
        "transition_required": tier >= TIER_STRUCTURAL,
        "note": (
            "reversal hanya diklaim bila bukti H1 cukup; "
            "signal LTF tunggal diperlakukan sebagai peringatan dini"
        ),
    }


def _empty(reason: str) -> dict[str, object]:
    return {
        "available": False,
        "direction": None,
        "label": NO_REVERSAL,
        "tier": TIER_NONE,
        "score": 0,
        "against_trend": None,
        "checklist": {},
        "evidence": [],
        "reasons_for": [],
        "reasons_against": [reason],
        "htf_confirmed": False,
        "ltf_only": False,
        "confirmation_level": None,
        "invalidation_price": None,
        "transition_required": False,
        "note": reason,
    }


def _tier(
    score: int,
    checklist: dict[str, bool],
    *,
    htf_evidence: bool,
    ltf_only: bool,
) -> tuple[int, str]:
    if not htf_evidence or ltf_only:
        return (TIER_EARLY, EARLY_WARNING) if score > 0 else (TIER_NONE, NO_REVERSAL)
    if checklist.get("choch") and checklist.get("opposite_bos"):
        return TIER_HTF, HTF_REVERSAL_LABEL
    if checklist.get("choch") and (
        checklist.get("liquidity_sweep") or checklist.get("failed_breakout")
    ):
        return TIER_STRUCTURAL, STRUCTURAL_REVERSAL_LABEL
    if score >= 35 and (
        checklist.get("trend_weakening") or checklist.get("failed_breakout")
    ):
        return TIER_POTENTIAL, POTENTIAL_REVERSAL_LABEL
    return TIER_EARLY, EARLY_WARNING


def _htf_trend(h1: StructureReport | None, state: StateReport) -> str | None:
    if state.state == TREND_UP:
        return "UP"
    if state.state == TREND_DOWN:
        return "DOWN"
    if h1 is not None:
        trend = (h1.trend or {}).get("trend")
        if trend == "UP":
            return "UP"
        if trend == "DOWN":
            return "DOWN"
    if state.prev_state in TREND_STATES:
        return "UP" if state.prev_state == TREND_UP else "DOWN"
    return None


def _price(structures: dict[str, StructureReport]) -> float:
    for tf in ("1m", "5m", "15m", "1h"):
        report = structures.get(tf)
        if report is not None and report.last_price is not None:
            return float(report.last_price)
    return 0.0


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


def _confirmation_level(
    h1: StructureReport | None, reverse_dir: str, price: float
) -> float | None:
    """Level H1 yang harus ditembus close untuk mengonfirmasi reversal."""
    if h1 is None or h1.last_price is None:
        return None
    structural = [
        e
        for e in h1.events
        if e["event"] in ("BOS", "CHoCH", "LIQUIDITY_SWEEP")
        and e["direction"] == ("BEARISH" if reverse_dir == "DOWN" else "BULLISH")
        and confirmed_event_as_of(h1, e)
    ]
    if structural:
        last = structural[-1]
        level = last.get("level")
        if level is not None:
            return round(float(level), 8)
    # fallback: swing H1 terakhir di sisi berlawanan
    if h1.swings:
        want = "HIGH" if reverse_dir == "DOWN" else "LOW"
        candidates = [s for s in h1.swings if s.kind == want]
        if candidates:
            return round(float(candidates[-1].price), 8)
    return None


def _invalidation_price(
    h1: StructureReport | None, reverse_dir: str
) -> float | None:
    """Harga yang bila ditembus membatalkan tesis reversal."""
    if h1 is None or not h1.swings:
        return None
    want = "LOW" if reverse_dir == "DOWN" else "HIGH"
    candidates = [s for s in h1.swings if s.kind == want]
    if not candidates:
        return None
    return round(float(candidates[-1].price), 8)
