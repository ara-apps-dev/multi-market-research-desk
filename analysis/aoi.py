"""AOI engine — supply/demand, S/R, breakout retest, liquidity, pullback zone.

Zona diturunkan dari price structure OHLCV saja. Tidak ada klaim order
institusional, footprint, atau order book (data tidak memuatnya).

Aturan (dokumen arsitektur §3.3):
- lebar minimum 0.10 x ATR, maksimum 2.5 x ATR;
- merge bila overlap > 60% dan tipe sama (pertahankan skor tertinggi);
- invalid bila close menembus sisi berlawanan >= 0.20 x ATR.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from analysis.mtf import DISPLAY, iso_utc, timeframe_ms
from analysis.structure import StructureReport, _atr_at, atr_series, equal_level_events

MIN_WIDTH_ATR = 0.10
MAX_WIDTH_ATR = 2.5
MERGE_OVERLAP = 0.60
INVALIDATE_ATR = 0.20
IMPULSE_MIN_ATR = 1.2
SR_CLUSTER_ATR = 0.25
RETEST_BAND_ATR = 0.15
LIQUIDITY_BAND_ATR = 0.10
MAX_RECENT_SWINGS = 60
MAX_RECENT_LEGS = 8
MAX_BREAKOUT_RETEST_ZONES = 6

TF_WEIGHT = {"1h": 20, "15m": 15, "5m": 10, "1m": 5}

BULLISH_TYPES = {"DEMAND", "SUPPORT", "PULLBACK_CONTINUATION"}
BEARISH_TYPES = {"SUPPLY", "RESISTANCE"}


@dataclass
class AOIReport:
    timeframe: str
    atr: float
    zones: list[dict[str, object]] = field(default_factory=list)
    count_before_dedupe: int = 0

    def by_bias(self, bias: str) -> list[dict[str, object]]:
        return [z for z in self.zones if z.get("bias") == bias]

    def active(self) -> list[dict[str, object]]:
        return [z for z in self.zones if z.get("status") != "INVALIDATED"]

    def nearest(
        self, price: float, direction: str, *, max_distance_atr: float | None = None
    ) -> dict[str, object] | None:
        candidates = [
            z
            for z in self.active()
            if z.get("bias") == direction
            and (
                z["lower"] <= price
                if direction == "BULLISH"
                else z["upper"] >= price
            )
        ]
        if max_distance_atr is not None and self.atr > 0:
            limit = max_distance_atr * self.atr
            candidates = [
                z for z in candidates if _distance_to(price, z) <= limit
            ]
        if not candidates:
            return None
        return min(candidates, key=lambda z: _distance_to(price, z))

    def summary(self) -> dict[str, object]:
        counts: dict[str, int] = {}
        for zone in self.zones:
            counts[zone["type"]] = counts.get(zone["type"], 0) + 1
        return {
            "timeframe": self.timeframe,
            "display_timeframe": DISPLAY[self.timeframe],
            "atr": round(self.atr, 8),
            "zones": len(self.zones),
            "active": len(self.active()),
            "counts": counts,
        }


def _distance_to(price: float, zone: dict[str, object]) -> float:
    lower = float(zone["lower"])
    upper = float(zone["upper"])
    if lower <= price <= upper:
        return 0.0
    return price - upper if price > upper else lower - price


def generate_aois(
    df: pd.DataFrame, structure: StructureReport
) -> AOIReport:
    """Bangun AOI dari struktur + OHLCV, lalu dedupe dan hitung status."""
    timeframe = structure.timeframe
    atr = structure.atr
    if df is None or df.empty or atr <= 0:
        return AOIReport(timeframe=timeframe, atr=max(atr, 0.0))

    raw: list[dict[str, object]] = []
    raw.extend(_supply_demand(df, structure, atr))
    raw.extend(_support_resistance(structure, atr))
    raw.extend(_breakout_retest_zones(structure, atr))
    raw.extend(_liquidity_zones(df, structure, atr))
    raw.extend(_pullback_zone(structure, atr))
    raw.extend(_potential_reversal(structure, atr))

    count_before = len(raw)
    clamped = [z for z in (_clamp_width(z, atr) for z in raw) if z is not None]
    merged = _dedupe(clamped)
    _finalize(df, merged, structure, atr)
    merged.sort(key=lambda z: (-int(z["strength_score"]), -int(z["created_at"])))
    for idx, zone in enumerate(merged):
        zone["id"] = f"{timeframe}-{zone['type']}-{zone['created_at']}-{idx}"
    return AOIReport(
        timeframe=timeframe,
        atr=atr,
        zones=merged,
        count_before_dedupe=count_before,
    )


def _make_zone(
    timeframe: str,
    zone_type: str,
    upper: float,
    lower: float,
    created_at: int,
    source_event: str,
    reason: str,
    strength: int,
    atr: float,
    bias: str,
    extra: dict[str, object] | None = None,
) -> dict[str, object]:
    if upper < lower:
        upper, lower = lower, upper
    mid = (upper + lower) / 2.0
    zone = {
        "id": "",
        "timeframe": timeframe,
        "display_timeframe": DISPLAY[timeframe],
        "type": zone_type,
        "bias": bias,
        "upper": round(upper, 8),
        "lower": round(lower, 8),
        "mid": round(mid, 8),
        "created_at": int(created_at),
        "created_at_utc": iso_utc(int(created_at)),
        "source_event": source_event,
        "reason": reason,
        "strength_score": int(max(0, min(100, strength))),
        "freshness": 0,
        "touch_count": 0,
        "status": "FRESH",
        "width_atr": round((upper - lower) / atr, 4) if atr > 0 else None,
        "invalidation": _invalidation(bias, upper, lower, atr),
    }
    if extra:
        zone.update(extra)
    return zone


def _invalidation(
    bias: str, upper: float, lower: float, atr: float
) -> dict[str, object]:
    margin = INVALIDATE_ATR * atr
    if bias == "BULLISH":
        return {
            "type": "close_below",
            "price": round(lower - margin, 8),
            "note": f"close di bawah lower - {INVALIDATE_ATR}x ATR membatalkan zona",
        }
    if bias == "BEARISH":
        return {
            "type": "close_above",
            "price": round(upper + margin, 8),
            "note": f"close di atas upper + {INVALIDATE_ATR}x ATR membatalkan zona",
        }
    return {
        "type": "close_beyond",
        "price": round(upper + margin, 8),
        "price_down": round(lower - margin, 8),
        "note": "close melewati salah satu batas + margin membatalkan zona",
    }


def _supply_demand(
    df: pd.DataFrame, structure: StructureReport, atr: float
) -> list[dict[str, object]]:
    swings = structure.swings
    if len(swings) < 2:
        return []
    zones: list[dict[str, object]] = []
    ordered = sorted(swings, key=lambda s: s.index)
    legs: list[tuple[str, object, object]] = []
    for prev, curr in zip(ordered, ordered[1:]):
        if prev.kind == "LOW" and curr.kind == "HIGH" and prev.index < curr.index:
            legs.append(("UP", prev, curr))
        elif prev.kind == "HIGH" and curr.kind == "LOW" and prev.index < curr.index:
            legs.append(("DOWN", prev, curr))

    for direction, start, end in legs[-MAX_RECENT_LEGS:]:
        size = abs(end.price - start.price)
        if size < IMPULSE_MIN_ATR * atr:
            continue
        if not _body_dominant(df, start.index, end.index, direction):
            continue
        base_start = max(0, start.index - 3)
        base = df.iloc[base_start : start.index + 1]
        if base.empty:
            continue
        upper = float(base["high"].max())
        lower = float(base["low"].min())
        magnitude = size / atr
        strength = 45 + min(20, int(magnitude * 5)) + TF_WEIGHT[structure.timeframe]
        zone_type = "DEMAND" if direction == "UP" else "SUPPLY"
        bias = "BULLISH" if direction == "UP" else "BEARISH"
        zones.append(
            _make_zone(
                structure.timeframe,
                zone_type,
                upper,
                lower,
                int(df["timestamp"].iloc[start.index]),
                f"leg:{start.index}-{end.index}",
                f"base {len(base)} candle sebelum leg {magnitude:.2f}x ATR",
                strength,
                atr,
                bias,
                extra={"leg_atr": round(magnitude, 4)},
            )
        )
    return zones


def _body_dominant(
    df: pd.DataFrame, start: int, end: int, direction: str
) -> bool:
    if end <= start:
        return False
    seg = df.iloc[start : end + 1]
    if seg.empty:
        return False
    net = abs(float(seg["close"].iloc[-1]) - float(seg["open"].iloc[0]))
    total = float((seg["high"] - seg["low"]).sum())
    if total <= 0:
        return False
    return net / total >= 0.5


def _support_resistance(
    structure: StructureReport, atr: float
) -> list[dict[str, object]]:
    swings = structure.swings[-MAX_RECENT_SWINGS:]
    if len(swings) < 2:
        return []
    tol = SR_CLUSTER_ATR * atr
    ordered = sorted(swings, key=lambda s: s.price)
    clusters: list[list[object]] = []
    for swing in ordered:
        if clusters and abs(swing.price - clusters[-1][-1].price) <= tol:
            clusters[-1].append(swing)
        else:
            clusters.append([swing])
    zones: list[dict[str, object]] = []
    for cluster in clusters:
        if len(cluster) < 2:
            continue
        kinds = {s.kind for s in cluster}
        prices = [s.price for s in cluster]
        mid = sum(prices) / len(prices)
        if kinds == {"HIGH"}:
            zone_type, bias = "RESISTANCE", "BEARISH"
        elif kinds == {"LOW"}:
            zone_type, bias = "SUPPORT", "BULLISH"
        else:
            zone_type = "SUPPORT" if mid < structure.last_price else "RESISTANCE"
            bias = "BULLISH" if zone_type == "SUPPORT" else "BEARISH"
        upper = mid + 0.10 * atr
        lower = mid - 0.10 * atr
        created = min(int(s.confirmed_ts) for s in cluster)
        strength = 40 + len(cluster) * 8 + TF_WEIGHT[structure.timeframe]
        zones.append(
            _make_zone(
                structure.timeframe,
                zone_type,
                upper,
                lower,
                created,
                "pivot_cluster",
                f"{len(cluster)} pivot dalam {SR_CLUSTER_ATR}x ATR",
                strength,
                atr,
                bias,
                extra={"pivots": len(cluster)},
            )
        )
    return zones


def _breakout_retest_zones(
    structure: StructureReport, atr: float
) -> list[dict[str, object]]:
    zones: list[dict[str, object]] = []
    events = [
        event
        for event in structure.events_of("BREAKOUT")
        if event.get("confirmation_state") != "INVALIDATED"
    ]
    events.sort(key=lambda e: int(e["ts"]))
    for event in events[-MAX_BREAKOUT_RETEST_ZONES:]:
        level = float(event["level"])
        direction = str(event["direction"])
        bias = "BULLISH" if direction == "BULLISH" else "BEARISH"
        strength = 50 + TF_WEIGHT[structure.timeframe]
        if event.get("confirmation_state") == "CONFIRMED":
            strength += 10
        zones.append(
            _make_zone(
                structure.timeframe,
                "BREAKOUT_RETEST",
                level + RETEST_BAND_ATR * atr,
                level - RETEST_BAND_ATR * atr,
                int(event["ts"]),
                str(event["event_id"]),
                f"retest level breakout {level:.2f}",
                strength,
                atr,
                bias,
            )
        )
    return zones


def _liquidity_zones(
    df: pd.DataFrame, structure: StructureReport, atr: float
) -> list[dict[str, object]]:
    zones: list[dict[str, object]] = []
    for event in equal_level_events(df, structure.timeframe):
        level = float(event["price"])
        kind = str(event.get("kind", ""))
        bias = "BEARISH" if kind == "high" else "BULLISH"
        zone_type = "LIQUIDITY"
        strength = 45 + len(event.get("members", [])) * 6 + TF_WEIGHT[structure.timeframe]
        zones.append(
            _make_zone(
                structure.timeframe,
                zone_type,
                level + LIQUIDITY_BAND_ATR * atr,
                level - LIQUIDITY_BAND_ATR * atr,
                int(event["ts"]),
                f"equal:{kind}",
                f"equal {kind} dalam toleransi ATR (liquidity pool kandidat)",
                strength,
                atr,
                bias,
                extra={"equal_kind": kind},
            )
        )
    return zones


def _pullback_zone(
    structure: StructureReport, atr: float
) -> list[dict[str, object]]:
    pullback = structure.pullback
    if not pullback:
        return []
    leg_high = float(pullback["leg_high"])
    leg_low = float(pullback["leg_low"])
    direction = str(pullback["direction"])
    leg = leg_high - leg_low
    if direction == "BULLISH":
        upper = leg_high - 0.50 * leg
        lower = leg_high - 0.618 * leg
        bias = "BULLISH"
    else:
        upper = leg_low + 0.618 * leg
        lower = leg_low + 0.50 * leg
        bias = "BEARISH"
    return [
        _make_zone(
            structure.timeframe,
            "PULLBACK_CONTINUATION",
            upper,
            lower,
            int(pullback["ts"]),
            "pullback",
            "zona retracement 50-61.8% leg impulsif searah tren",
            55 + TF_WEIGHT[structure.timeframe],
            atr,
            bias,
        )
    ]


def _potential_reversal(
    structure: StructureReport, atr: float
) -> list[dict[str, object]]:
    trend = structure.trend or {}
    if not trend.get("weakening"):
        return []
    if not structure.swings:
        return []
    extreme = structure.swings[-1]
    margin = 0.15 * atr
    if extreme.kind == "HIGH":
        upper, lower, bias = extreme.price + margin, extreme.price - margin, "BEARISH"
        zone_type = "POTENTIAL_REVERSAL"
    else:
        upper, lower, bias = extreme.price + margin, extreme.price - margin, "BULLISH"
        zone_type = "POTENTIAL_REVERSAL"
    return [
        _make_zone(
            structure.timeframe,
            zone_type,
            upper,
            lower,
            int(extreme.confirmed_ts),
            "trend_weakening",
            "tren melemah + swing ekstrem terakhir (kandidat reversal, belum konfirmasi)",
            40 + TF_WEIGHT[structure.timeframe],
            atr,
            bias,
        )
    ]


def _clamp_width(
    zone: dict[str, object], atr: float
) -> dict[str, object] | None:
    upper = float(zone["upper"])
    lower = float(zone["lower"])
    width = upper - lower
    if width > MAX_WIDTH_ATR * atr:
        return None
    if width < MIN_WIDTH_ATR * atr:
        mid = (upper + lower) / 2.0
        half = 0.05 * atr
        upper, lower = mid + half, mid - half
    else:
        return zone
    updated = dict(zone)
    updated["upper"] = round(upper, 8)
    updated["lower"] = round(lower, 8)
    updated["mid"] = round((upper + lower) / 2.0, 8)
    updated["width_atr"] = round((upper - lower) / atr, 4) if atr > 0 else None
    updated["invalidation"] = _invalidation(
        str(zone.get("bias", "NEUTRAL")), upper, lower, atr
    )
    return updated


def _overlap_fraction(a: dict[str, object], b: dict[str, object]) -> float:
    a_lo, a_hi = float(a["lower"]), float(a["upper"])
    b_lo, b_hi = float(b["lower"]), float(b["upper"])
    inter = min(a_hi, b_hi) - max(a_lo, b_lo)
    if inter <= 0:
        return 0.0
    width = min(a_hi - a_lo, b_hi - b_lo)
    if width <= 0:
        return 0.0
    return inter / width


def _dedupe(zones: list[dict[str, object]]) -> list[dict[str, object]]:
    """Merge zona tipe sama dengan overlap > 60%, pertahankan skor tertinggi."""
    result: list[dict[str, object]] = []
    for zone in sorted(zones, key=lambda z: -int(z["strength_score"])):
        merged_into = None
        for existing in result:
            if (
                existing["type"] == zone["type"]
                and existing["bias"] == zone["bias"]
                and _overlap_fraction(existing, zone) > MERGE_OVERLAP
            ):
                merged_into = existing
                break
        if merged_into is None:
            result.append(dict(zone))
            continue
        merged_into["upper"] = round(
            max(float(merged_into["upper"]), float(zone["upper"])), 8
        )
        merged_into["lower"] = round(
            min(float(merged_into["lower"]), float(zone["lower"])), 8
        )
        merged_into["mid"] = round(
            (float(merged_into["upper"]) + float(merged_into["lower"])) / 2.0, 8
        )
        merged_into["strength_score"] = max(
            int(merged_into["strength_score"]), int(zone["strength_score"])
        )
        merged_into["created_at"] = min(
            int(merged_into["created_at"]), int(zone["created_at"])
        )
        merged_into["created_at_utc"] = iso_utc(int(merged_into["created_at"]))
    return result


def _finalize(
    df: pd.DataFrame,
    zones: list[dict[str, object]],
    structure: StructureReport,
    atr: float,
) -> None:
    """Hitung touch_count, freshness, status, dan refresh lebar/invalidasi."""
    close = float(df["close"].iloc[-1])
    last_index = len(df) - 1
    ts = df["timestamp"].to_numpy(dtype="int64")
    highs = df["high"].to_numpy(dtype="float64")
    lows = df["low"].to_numpy(dtype="float64")
    closes = df["close"].to_numpy(dtype="float64")
    margin = INVALIDATE_ATR * atr

    for zone in zones:
        upper = float(zone["upper"])
        lower = float(zone["lower"])
        created_at = int(zone["created_at"])
        created_index = int(np.searchsorted(ts, created_at, side="left"))
        created_index = min(max(created_index, 0), last_index)
        zone["freshness"] = max(0, last_index - created_index)
        touches = 0
        for i in range(created_index, len(df)):
            if lows[i] <= upper and highs[i] >= lower:
                touches += 1
        zone["touch_count"] = touches
        zone["width_atr"] = round((upper - lower) / atr, 4) if atr > 0 else None
        zone["invalidation"] = _invalidation(str(zone["bias"]), upper, lower, atr)
        bias = str(zone["bias"])
        invalidated = False
        if bias == "BULLISH":
            invalidated = closes[-1] < lower - margin
        elif bias == "BEARISH":
            invalidated = closes[-1] > upper + margin
        else:
            invalidated = closes[-1] > upper + margin or closes[-1] < lower - margin
        if invalidated:
            zone["status"] = "INVALIDATED"
        elif touches == 0:
            zone["status"] = "FRESH"
        elif touches <= 2:
            zone["status"] = "TESTED"
        else:
            zone["status"] = "USED"
    _ = close
    _ = structure
