"""Peringatan risiko setup (countertrend, konflik timeframe, kualitas konfirmasi).

Sembilan kode peringatan sesuai dokumen arsitektur §3.7. Setiap peringatan
memiliki severity dan dampak skor. Modul ini **tidak** mengubah risk manager
produksi dan tidak menghasilkan perintah order.

Heuristic, bukan prediksi tervalidasi.
"""

from __future__ import annotations

from analysis.structure import StructureReport, recent_events_as_of
from analysis.state import StateReport

LOW = "LOW"
MEDIUM = "MEDIUM"
HIGH = "HIGH"

SEVERITY_RANK = {LOW: 1, MEDIUM: 2, HIGH: 3}

COUNTER_TREND = "COUNTER_TREND"
INTO_HTF_LEVEL = "INTO_HTF_LEVEL"
TOO_FAR_FROM_AOI = "TOO_FAR_FROM_AOI"
WEAK_CONFIRMATION = "WEAK_CONFIRMATION"
POOR_RR = "POOR_RR"
UNCONFIRMED_BREAKOUT = "UNCONFIRMED_BREAKOUT"
HIGH_VOLATILITY = "HIGH_VOLATILITY"
TF_CONFLICT = "TF_CONFLICT"
LATE_ENTRY = "LATE_ENTRY"

WARNING_CODES = (
    COUNTER_TREND,
    INTO_HTF_LEVEL,
    TOO_FAR_FROM_AOI,
    WEAK_CONFIRMATION,
    POOR_RR,
    UNCONFIRMED_BREAKOUT,
    HIGH_VOLATILITY,
    TF_CONFLICT,
    LATE_ENTRY,
)

HIGH_VOL_ATR_PCT = 0.03
MAX_AOI_DISTANCE_ATR = 2.5
CONFIRM_BARS = 8


def evaluate_warnings(
    structures: dict[str, StructureReport],
    aois: dict,
    state: StateReport,
    *,
    direction: str | None,
    rr: float | None,
    zone: dict[str, object] | None,
) -> dict[str, object]:
    """Kumpulkan peringatan beserta severity dan penalti skor."""
    warnings: list[dict[str, object]] = []
    price = _price(structures)
    h1 = structures.get("1h")

    # 1. Sinyal LTF melawan tren HTF.
    if direction is not None:
        opposite = "DOWN" if direction == "UP" else "UP"
        against = [tf for tf in ("15m", "5m", "1m") if state.bias.get(tf) == opposite]
        if against:
            severity = HIGH if len(against) >= 2 else MEDIUM
            warnings.append(
                _warning(
                    COUNTER_TREND,
                    severity,
                    f"bias {', '.join(against)} melawan arah {direction}",
                    -10,
                )
            )

    # 2. Entry langsung ke level HTF besar (AOI H1 berlawanan).
    if direction is not None and price > 0 and aois.get("1h") is not None:
        opposite_bias = "BEARISH" if direction == "UP" else "BULLISH"
        htf_zone = aois["1h"].nearest(price, opposite_bias, max_distance_atr=0.75)
        if htf_zone is not None:
            warnings.append(
                _warning(
                    INTO_HTF_LEVEL,
                    HIGH,
                    f"harga menyentuh AOI H1 {htf_zone['type']} berlawanan arah",
                    -15,
                )
            )

    # 3. Jarak berlebihan dari AOI.
    if direction is not None and price > 0:
        if zone is None:
            warnings.append(
                _warning(
                    TOO_FAR_FROM_AOI,
                    MEDIUM,
                    "tidak ada AOI searah dalam jangkauan 2.5x ATR",
                    -8,
                )
            )
        else:
            atr = float(aois_timeframe_atr(aois, zone))
            distance = _distance(price, zone)
            if atr > 0 and distance > MAX_AOI_DISTANCE_ATR * atr:
                warnings.append(
                    _warning(
                        TOO_FAR_FROM_AOI,
                        MEDIUM,
                        f"jarak ke AOI {distance / atr:.2f}x ATR",
                        -8,
                    )
                )

    # 4. Konfirmasi lemah (tidak ada BOS/CHoCH searah di M5/M15).
    if direction is not None:
        want = "BULLISH" if direction == "UP" else "BEARISH"
        found = False
        for tf in ("15m", "5m"):
            report = structures.get(tf)
            if report is None:
                continue
            events = recent_events_as_of(report, tf, ("BOS", "CHoCH"), bars=CONFIRM_BARS)
            if any(e["direction"] == want for e in events):
                found = True
                break
        if not found:
            warnings.append(
                _warning(
                    WEAK_CONFIRMATION,
                    MEDIUM,
                    "belum ada BOS/CHoCH searah di M15/M5",
                    -10,
                )
            )

    # 5. Risk/reward buruk.
    if rr is not None:
        if rr < 1.5:
            warnings.append(
                _warning(POOR_RR, HIGH, f"R:R {rr:.2f} < 1.5", -15)
            )
        elif rr < 2.0:
            warnings.append(_warning(POOR_RR, MEDIUM, f"R:R {rr:.2f} < 2.0", -8))

    # 6. Breakout belum terkonfirmasi.
    if direction is not None:
        want = "BULLISH" if direction == "UP" else "BEARISH"
        pending = []
        for tf in ("15m", "5m", "1m"):
            report = structures.get(tf)
            if report is None:
                continue
            pending.extend(
                e
                for e in recent_events_as_of(
                    report, tf, ("BREAKOUT",), bars=CONFIRM_BARS, pending_only=True
                )
                if e["direction"] == want
            )
        if pending:
            warnings.append(
                _warning(
                    UNCONFIRMED_BREAKOUT,
                    MEDIUM,
                    "breakout searah belum terkonfirmasi (PENDING)",
                    -8,
                )
            )

    # 7. Volatilitas tinggi.
    if h1 is not None and h1.last_price and h1.atr > 0:
        atr_pct = h1.atr / float(h1.last_price)
        if atr_pct > HIGH_VOL_ATR_PCT:
            warnings.append(
                _warning(
                    HIGH_VOLATILITY,
                    HIGH,
                    f"ATR H1 {atr_pct * 100:.2f}% dari harga",
                    -10,
                )
            )

    # 8. Konflik timeframe.
    bias_1h = state.bias.get("1h")
    if state.timeframe == "1h" and state.direction in ("UP", "DOWN"):
        bias_1h = state.direction
    bias_15m = state.bias.get("15m")
    bias_5m = state.bias.get("5m")
    conflict = False
    severity = MEDIUM
    if bias_1h in ("UP", "DOWN") and any(
        ltf in ("UP", "DOWN") and ltf != bias_1h for ltf in (bias_15m, bias_5m)
    ):
        conflict = True
        severity = HIGH
    elif bias_15m in ("UP", "DOWN") and bias_5m in ("UP", "DOWN") and bias_15m != bias_5m:
        conflict = True
    if conflict:
        warnings.append(
            _warning(
                TF_CONFLICT,
                severity,
                f"bias tidak selaras (H1 {bias_1h}, M15 {bias_15m}, M5 {bias_5m})",
                -10,
            )
        )

    # 9. Late entry setelah pergerakan impulsif.
    if direction is not None and h1 is not None and h1.atr > 0 and price > 0:
        recent = recent_events_as_of(h1, "1h", ("BOS", "CHoCH"), bars=3)
        want = "BULLISH" if direction == "UP" else "BEARISH"
        impulsive = any(
            e["direction"] == want
            and e.get("magnitude_atr") is not None
            and float(e["magnitude_atr"]) > 3.0
            for e in recent
        )
        if impulsive and (h1.pullback is None or h1.pullback.get("direction") != want):
            warnings.append(
                _warning(
                    LATE_ENTRY,
                    MEDIUM,
                    "entry setelah impulsif > 3x ATR tanpa pullback",
                    -8,
                )
            )

    penalty = sum(int(w["score_impact"]) for w in warnings)
    highest = LOW
    for w in warnings:
        if SEVERITY_RANK[w["severity"]] > SEVERITY_RANK[highest]:
            highest = w["severity"]
    countertrend = _countertrend_risk(warnings)

    return {
        "warnings": warnings,
        "count": len(warnings),
        "codes": [w["code"] for w in warnings],
        "highest_severity": highest if warnings else None,
        "score_penalty": penalty,
        "countertrend_risk": countertrend,
        "htf_ltf_conflict": conflict,
    }


def _warning(
    code: str, severity: str, message: str, score_impact: int
) -> dict[str, object]:
    return {
        "code": code,
        "severity": severity,
        "message": message,
        "score_impact": int(score_impact),
    }


def _countertrend_risk(warnings: list[dict[str, object]]) -> str:
    codes = {w["code"] for w in warnings}
    if {COUNTER_TREND, INTO_HTF_LEVEL} & codes:
        return HIGH
    if {TF_CONFLICT, TOO_FAR_FROM_AOI, POOR_RR} & codes:
        return MEDIUM
    return LOW


def aois_timeframe_atr(aois: dict, zone: dict[str, object]) -> float:
    report = aois.get(str(zone.get("timeframe")))
    return float(report.atr) if report is not None else 0.0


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
