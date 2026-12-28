"""Deteksi swing deterministik: pivot, HH/HL/LH/LL, equal highs/lows."""

from __future__ import annotations

from dataclasses import dataclass

import pandas as pd

from analysis.mtf import DISPLAY, iso_utc, timeframe_ms

PIVOT_K = {"1h": 3, "15m": 4, "5m": 5, "1m": 6}


@dataclass(frozen=True)
class Swing:
    kind: str  # "HIGH" | "LOW"
    index: int
    ts: int
    price: float
    confirmed_index: int
    confirmed_ts: int


def detect_swings(df: pd.DataFrame, k: int) -> list[Swing]:
    """Pivot high/low dengan konfirmasi k bar setelah pivot (tanpa lookahead)."""
    if len(df) < 2 * k + 1:
        return []
    highs = df["high"].to_numpy(dtype="float64")
    lows = df["low"].to_numpy(dtype="float64")
    ts = df["timestamp"].to_numpy(dtype="int64")
    swings: list[Swing] = []
    for i in range(k, len(df) - k):
        window_high = highs[i - k : i + k + 1]
        if (
            highs[i] == window_high.max()
            and highs[i] > highs[i - 1]
            and highs[i] > highs[i + 1]
        ):
            swings.append(
                Swing(
                    kind="HIGH",
                    index=i,
                    ts=int(ts[i]),
                    price=float(highs[i]),
                    confirmed_index=i + k,
                    confirmed_ts=int(ts[i + k]),
                )
            )
        window_low = lows[i - k : i + k + 1]
        if (
            lows[i] == window_low.min()
            and lows[i] < lows[i - 1]
            and lows[i] < lows[i + 1]
        ):
            swings.append(
                Swing(
                    kind="LOW",
                    index=i,
                    ts=int(ts[i]),
                    price=float(lows[i]),
                    confirmed_index=i + k,
                    confirmed_ts=int(ts[i + k]),
                )
            )
    swings.sort(key=lambda s: (s.index, s.kind))
    return swings


def swing_labels(swings: list[Swing], timeframe: str) -> list[dict[str, object]]:
    """Label HH/HL/LH/LL pada swing yang sudah terkonfirmasi."""
    events: list[dict[str, object]] = []
    prev_high: Swing | None = None
    prev_low: Swing | None = None
    for swing in swings:
        if swing.kind == "HIGH":
            if prev_high is None:
                label = "HH"
            else:
                label = "HH" if swing.price > prev_high.price else "LH"
            invalidation = (
                {"type": "close_below", "price": round(prev_low.price, 8)}
                if prev_low is not None
                else {"type": "structure_break", "price": swing.price}
            )
            events.append(
                _event(label, timeframe, swing, invalidation, "swing_high")
            )
            prev_high = swing
        else:
            if prev_low is None:
                label = "HL"
            else:
                label = "HL" if swing.price > prev_low.price else "LL"
            invalidation = (
                {"type": "close_above", "price": round(prev_high.price, 8)}
                if prev_high is not None
                else {"type": "structure_break", "price": swing.price}
            )
            events.append(
                _event(label, timeframe, swing, invalidation, "swing_low")
            )
            prev_low = swing
    return events


def _event(
    label: str,
    timeframe: str,
    swing: Swing,
    invalidation: dict[str, object],
    source: str,
) -> dict[str, object]:
    return {
        "event": label,
        "timeframe": timeframe,
        "display_timeframe": DISPLAY[timeframe],
        "ts": swing.confirmed_ts,
        "ts_utc": iso_utc(swing.confirmed_ts),
        "bar_index": swing.confirmed_index,
        "price": round(swing.price, 8),
        "pivot_ts": swing.ts,
        "confirmation_state": "CONFIRMED",
        "confirmation_ts": swing.confirmed_ts + timeframe_ms(timeframe),
        "invalidation": invalidation,
        "source": source,
    }


def structural_trend(labels: list[dict[str, object]]) -> dict[str, object]:
    """Tren struktural dari dua label terakhir (high & low)."""
    last_high = next(
        (e["event"] for e in reversed(labels) if e["event"] in ("HH", "LH")), None
    )
    last_low = next(
        (e["event"] for e in reversed(labels) if e["event"] in ("HL", "LL")), None
    )
    if last_high is None or last_low is None:
        return {
            "trend": "UNDEFINED",
            "last_high": last_high,
            "last_low": last_low,
            "weakening": False,
        }
    if last_high == "HH" and last_low == "HL":
        trend = "UP"
    elif last_high == "LH" and last_low == "LL":
        trend = "DOWN"
    else:
        trend = "MIXED"
    # Sinyal campuran (LH+HL atau HH+LL) menunjukkan struktur tren melemah.
    weakening = trend == "MIXED"
    return {
        "trend": trend,
        "last_high": last_high,
        "last_low": last_low,
        "weakening": bool(weakening),
    }


def equal_levels(
    swings: list[Swing],
    atr_value: float,
    timeframe: str,
    tol_factor: float = 0.10,
    min_gap_bars: int = 2,
    max_gap_bars: int = 80,
) -> list[dict[str, object]]:
    """Equal highs/lows dalam toleransi ATR (liquidity pool kandidat)."""
    if atr_value <= 0:
        return []
    tol = tol_factor * atr_value
    events: list[dict[str, object]] = []
    for kind, event_name in (("HIGH", "EQUAL_HIGHS"), ("LOW", "EQUAL_LOWS")):
        members = [s for s in swings if s.kind == kind]
        group: list[Swing] = []
        for swing in members:
            if not group:
                group = [swing]
                continue
            gap = swing.index - group[-1].index
            group_mean = sum(m.price for m in group) / len(group)
            if abs(swing.price - group_mean) <= tol and gap >= min_gap_bars and gap <= max_gap_bars:
                group.append(swing)
            else:
                if len(group) >= 2:
                    events.append(_equal_event(group, kind, event_name, tol, atr_value, timeframe))
                group = [swing]
        if len(group) >= 2:
            events.append(_equal_event(group, kind, event_name, tol, atr_value, timeframe))
    events.sort(key=lambda e: int(e["ts"]))
    return events


def _equal_event(
    group: list[Swing],
    kind: str,
    event_name: str,
    tol: float,
    atr_value: float,
    timeframe: str,
) -> dict[str, object]:
    price = sum(s.price for s in group) / len(group)
    return {
        "event": event_name,
        "timeframe": timeframe,
        "display_timeframe": DISPLAY[timeframe],
        "ts": group[-1].confirmed_ts,
        "ts_utc": iso_utc(group[-1].confirmed_ts),
        "price": round(price, 8),
        "tolerance": round(tol, 8),
        "members": [round(s.price, 8) for s in group],
        "member_ts": [int(s.ts) for s in group],
        "confirmation_state": "CONFIRMED",
        "invalidation": {
            "type": "close_beyond",
            "price": round(price + (tol if kind == "HIGH" else -tol), 8),
            "note": f"level equal dianggap gagal bila close melewati batas {tol:.2f}",
        },
        "kind": kind.lower(),
        "atr": round(atr_value, 8),
    }
