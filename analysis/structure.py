"""Deteksi struktur pasar deterministik dari OHLCV (closed candles only).

Menghasilkan event: BOS, CHoCH, BREAKOUT, RETEST, FAILED_BREAKOUT,
LIQUIDITY_SWEEP, PULLBACK, RANGE, MINOR_FLUCTUATION.

Aturan anti-noise (dokumen arsitektur §3.2):
- BOS/CHoCH hanya dari swing yang sudah terkonfirmasi (pivot valid).
- Breakout butuh close di luar channel >= 0.25 x ATR, selain itu
  ``MINOR_FLUCTUATION`` dan tidak memicu perubahan state.
- Semua event memuat ts, timeframe, price, confirmation_state, invalidation.

Tidak ada eksekusi order. Tidak ada klaim order institusional / order flow.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from analysis.mtf import DISPLAY, closed_frame, iso_utc, timeframe_ms
from analysis.swings import (
    PIVOT_K,
    Swing,
    detect_swings,
    equal_levels,
    structural_trend,
    swing_labels,
)

BREAKOUT_LOOKBACK = 20
BREAKOUT_MIN_ATR = 0.25
BREAKOUT_CONFIRM_N = {"1h": 3, "15m": 5, "5m": 5, "1m": 5}
# Sweep likuiditas: wick menembus swing lalu close kembali dalam <= 2 bar.
SWEEP_HORIZON_BARS = 2
PULLBACK_MIN_LEG_ATR = 1.2
PULLBACK_LOW = 0.236
PULLBACK_HIGH = 0.786
RANGE_SWINGS = 4
RANGE_MAX_WIDTH_ATR = 1.5
ATR_PERIOD = 14


def atr_series(df: pd.DataFrame, period: int = ATR_PERIOD) -> pd.Series:
    """Wilder ATR pada candle closed. Nilai awal yang belum stabil = NaN."""
    if df.empty:
        return pd.Series(dtype="float64")
    high = df["high"].astype("float64")
    low = df["low"].astype("float64")
    close = df["close"].astype("float64")
    prev_close = close.shift(1)
    tr = pd.concat(
        [
            (high - low).abs(),
            (high - prev_close).abs(),
            (low - prev_close).abs(),
        ],
        axis=1,
    ).max(axis=1)
    return tr.ewm(alpha=1.0 / period, adjust=False, min_periods=period).mean()


def _atr_at(series: pd.Series, index: int) -> float:
    if series.empty or index < 0 or index >= len(series):
        return 0.0
    value = series.iloc[index]
    if pd.isna(value):
        return 0.0
    return float(value)


def _base_event(
    event: str,
    timeframe: str,
    ts: int,
    price: float,
    direction: str,
    confirmation_state: str,
    *,
    level: float | None = None,
    confirmed_at_ts: int | None = None,
    invalidation_price: float | None = None,
    invalidation: dict[str, object] | None = None,
    reason: str = "",
    atr_value: float = 0.0,
    extra: dict[str, object] | None = None,
) -> dict[str, object]:
    payload: dict[str, object] = {
        "event_id": "",
        "event": event,
        "timeframe": timeframe,
        "display_timeframe": DISPLAY[timeframe],
        "ts": int(ts),
        "ts_utc": iso_utc(int(ts)),
        "price": round(float(price), 8),
        "level": round(float(level), 8) if level is not None else None,
        "direction": direction,
        "confirmation_state": confirmation_state,
        "confirmed_at_ts": int(confirmed_at_ts) if confirmed_at_ts is not None else None,
        "confirmed_at_utc": iso_utc(confirmed_at_ts)
        if confirmed_at_ts is not None
        else None,
        "invalidation_price": round(float(invalidation_price), 8)
        if invalidation_price is not None
        else None,
        "invalidation": invalidation or {},
        "reason": reason,
        "atr": round(float(atr_value), 8),
    }
    if extra:
        payload.update(extra)
    return payload


def _assign_ids(events: list[dict[str, object]], timeframe: str) -> None:
    for idx, event in enumerate(events):
        event["event_id"] = f"{timeframe}:{event['event']}:{event['ts']}:{idx}"


@dataclass
class StructureReport:
    timeframe: str
    bars: int
    atr: float
    swings: list[Swing]
    labels: list[dict[str, object]]
    events: list[dict[str, object]] = field(default_factory=list)
    trend: dict[str, object] = field(default_factory=dict)
    pullback: dict[str, object] | None = None
    range: dict[str, object] | None = None
    dominant: str = "UNDEFINED"
    bias: str = "NEUTRAL"
    last_price: float | None = None
    last_ts: int | None = None
    closed_through_ms: int | None = None

    def events_of(self, *types: str) -> list[dict[str, object]]:
        wanted = set(types)
        return [e for e in self.events if e["event"] in wanted]

    def summary(self) -> dict[str, object]:
        counts: dict[str, int] = {}
        for event in self.events:
            counts[event["event"]] = counts.get(event["event"], 0) + 1
        return {
            "timeframe": self.timeframe,
            "display_timeframe": DISPLAY[self.timeframe],
            "bars": self.bars,
            "atr": round(self.atr, 8),
            "swings": len(self.swings),
            "dominant": self.dominant,
            "bias": self.bias,
            "trend": self.trend,
            "event_counts": counts,
            "pullback": self.pullback,
            "range": self.range,
            "last_price": self.last_price,
            "last_ts": self.last_ts,
            "last_ts_utc": iso_utc(self.last_ts),
        }


def analyze_structure(
    df: pd.DataFrame, timeframe: str, *, asof_ms: int | None = None
) -> StructureReport:
    """Analisis struktur penuh untuk satu timeframe (tanpa lookahead)."""
    if timeframe not in PIVOT_K:
        raise ValueError(f"Timeframe tidak didukung: {timeframe}")
    if asof_ms is not None and df is not None and not df.empty:
        if int(df["timestamp"].iloc[-1]) + timeframe_ms(timeframe) > asof_ms:
            df = closed_frame(df, timeframe, asof_ms)
    if df is None or df.empty:
        return StructureReport(
            timeframe=timeframe,
            bars=0,
            atr=0.0,
            swings=[],
            labels=[],
            trend={"trend": "UNDEFINED", "weakening": False},
        )

    atr_ser = atr_series(df)
    atr_value = _atr_at(atr_ser, len(df) - 1)
    k = PIVOT_K[timeframe]
    swings = detect_swings(df, k)
    labels = swing_labels(swings, timeframe)

    events: list[dict[str, object]] = []
    events.extend(_detect_bos_choch(df, swings, atr_ser, timeframe))
    events.extend(_detect_breakouts(df, atr_ser, timeframe))
    events.extend(_detect_sweeps(df, swings, atr_ser, timeframe))
    events.sort(key=lambda e: (int(e["ts"]), _event_rank(str(e["event"]))))
    _assign_ids(events, timeframe)

    trend = structural_trend(labels)
    pullback = _detect_pullback(df, swings, atr_ser, timeframe, trend)
    range_state = _detect_range(swings, atr_value, timeframe, df)

    dominant = _dominant_from_events(events, trend)
    bias = "BULLISH" if dominant == "UP" else "BEARISH" if dominant == "DOWN" else "NEUTRAL"

    last_ts = int(df["timestamp"].iloc[-1])
    return StructureReport(
        timeframe=timeframe,
        bars=int(len(df)),
        atr=atr_value,
        swings=swings,
        labels=labels,
        events=events,
        trend=trend,
        pullback=pullback,
        range=range_state,
        dominant=dominant,
        bias=bias,
        last_price=float(df["close"].iloc[-1]),
        last_ts=last_ts,
        closed_through_ms=last_ts + timeframe_ms(timeframe) if asof_ms is not None else None,
    )


def _event_rank(event: str) -> int:
    order = {
        "LIQUIDITY_SWEEP": 0,
        "BOS": 1,
        "CHoCH": 2,
        "BREAKOUT": 3,
        "RETEST": 4,
        "FAILED_BREAKOUT": 5,
        "PULLBACK": 6,
        "RANGE": 7,
        "MINOR_FLUCTUATION": 8,
    }
    return order.get(event, 9)


def _dominant_from_events(
    events: list[dict[str, object]], trend: dict[str, object]
) -> str:
    structural = [e for e in events if e["event"] in ("BOS", "CHoCH")]
    if structural:
        last = structural[-1]
        return "UP" if last["direction"] == "BULLISH" else "DOWN"
    label_trend = trend.get("trend")
    if label_trend == "UP":
        return "UP"
    if label_trend == "DOWN":
        return "DOWN"
    return "UNDEFINED"


def _detect_bos_choch(
    df: pd.DataFrame,
    swings: list[Swing],
    atr_ser: pd.Series,
    timeframe: str,
) -> list[dict[str, object]]:
    n = len(df)
    if n == 0:
        return []
    closes = df["close"].to_numpy(dtype="float64")
    step = timeframe_ms(timeframe)
    highs = [s for s in swings if s.kind == "HIGH"]
    lows = [s for s in swings if s.kind == "LOW"]

    hi_ptr = lo_ptr = 0
    last_high: Swing | None = None
    last_low: Swing | None = None
    broken_highs: set[int] = set()
    broken_lows: set[int] = set()
    dominant = "UNDEFINED"
    events: list[dict[str, object]] = []

    for i in range(n):
        while hi_ptr < len(highs) and highs[hi_ptr].confirmed_index <= i:
            last_high = highs[hi_ptr]
            hi_ptr += 1
        while lo_ptr < len(lows) and lows[lo_ptr].confirmed_index <= i:
            last_low = lows[lo_ptr]
            lo_ptr += 1

        close = closes[i]
        atr_value = _atr_at(atr_ser, i)

        if (
            last_high is not None
            and last_high.index not in broken_highs
            and close > last_high.price
        ):
            broken_highs.add(last_high.index)
            event_type = "CHoCH" if dominant == "DOWN" else "BOS"
            invalidation_price = last_low.price if last_low is not None else last_high.price
            events.append(
                _base_event(
                    event_type,
                    timeframe,
                    int(df["timestamp"].iloc[i]),
                    close,
                    "BULLISH",
                    "CONFIRMED",
                    level=last_high.price,
                    confirmed_at_ts=int(df["timestamp"].iloc[i]) + step,
                    invalidation_price=invalidation_price,
                    invalidation={
                        "type": "close_below",
                        "price": round(invalidation_price, 8),
                        "note": "breakout struktural gagal bila close kembali di bawah swing",
                    },
                    reason=f"close {close:.2f} > swing high {last_high.price:.2f}",
                    atr_value=atr_value,
                    extra={
                        "broken_swing_ts": last_high.confirmed_ts,
                        "magnitude_atr": round(
                            (close - last_high.price) / atr_value, 4
                        )
                        if atr_value > 0
                        else None,
                    },
                )
            )
            dominant = "UP"
        elif (
            last_low is not None
            and last_low.index not in broken_lows
            and close < last_low.price
        ):
            broken_lows.add(last_low.index)
            event_type = "CHoCH" if dominant == "UP" else "BOS"
            invalidation_price = last_high.price if last_high is not None else last_low.price
            events.append(
                _base_event(
                    event_type,
                    timeframe,
                    int(df["timestamp"].iloc[i]),
                    close,
                    "BEARISH",
                    "CONFIRMED",
                    level=last_low.price,
                    confirmed_at_ts=int(df["timestamp"].iloc[i]) + step,
                    invalidation_price=invalidation_price,
                    invalidation={
                        "type": "close_above",
                        "price": round(invalidation_price, 8),
                        "note": "breakout struktural gagal bila close kembali di atas swing",
                    },
                    reason=f"close {close:.2f} < swing low {last_low.price:.2f}",
                    atr_value=atr_value,
                    extra={
                        "broken_swing_ts": last_low.confirmed_ts,
                        "magnitude_atr": round(
                            (last_low.price - close) / atr_value, 4
                        )
                        if atr_value > 0
                        else None,
                    },
                )
            )
            dominant = "DOWN"

    return events


def _detect_breakouts(
    df: pd.DataFrame,
    atr_ser: pd.Series,
    timeframe: str,
) -> list[dict[str, object]]:
    n = len(df)
    lookback = BREAKOUT_LOOKBACK
    if n <= lookback:
        return []
    highs = df["high"].to_numpy(dtype="float64")
    lows = df["low"].to_numpy(dtype="float64")
    closes = df["close"].to_numpy(dtype="float64")
    ts = df["timestamp"].to_numpy(dtype="int64")
    step = timeframe_ms(timeframe)
    confirm_n = BREAKOUT_CONFIRM_N[timeframe]

    events: list[dict[str, object]] = []
    for i in range(lookback, n):
        atr_value = _atr_at(atr_ser, i)
        prior_high = float(np.max(highs[i - lookback : i]))
        prior_low = float(np.min(lows[i - lookback : i]))

        if closes[i] > prior_high and closes[i - 1] <= prior_high:
            magnitude = (closes[i] - prior_high) / atr_value if atr_value > 0 else 0.0
            if magnitude < BREAKOUT_MIN_ATR:
                events.append(
                    _base_event(
                        "MINOR_FLUCTUATION",
                        timeframe,
                        int(ts[i]),
                        closes[i],
                        "BULLISH",
                        "CONFIRMED",
                        level=prior_high,
                        reason=(
                            f"close di atas channel hanya {magnitude:.2f}x ATR "
                            f"(< {BREAKOUT_MIN_ATR}x) — bukan breakout"
                        ),
                        atr_value=atr_value,
                    )
                )
                continue
            events.extend(
                _resolve_breakout(
                    i,
                    "BULLISH",
                    prior_high,
                    ts,
                    highs,
                    lows,
                    closes,
                    atr_value,
                    confirm_n,
                    step,
                    n,
                    timeframe,
                )
            )
        elif closes[i] < prior_low and closes[i - 1] >= prior_low:
            magnitude = (prior_low - closes[i]) / atr_value if atr_value > 0 else 0.0
            if magnitude < BREAKOUT_MIN_ATR:
                events.append(
                    _base_event(
                        "MINOR_FLUCTUATION",
                        timeframe,
                        int(ts[i]),
                        closes[i],
                        "BEARISH",
                        "CONFIRMED",
                        level=prior_low,
                        reason=(
                            f"close di bawah channel hanya {magnitude:.2f}x ATR "
                            f"(< {BREAKOUT_MIN_ATR}x) — bukan breakout"
                        ),
                        atr_value=atr_value,
                    )
                )
                continue
            events.extend(
                _resolve_breakout(
                    i,
                    "BEARISH",
                    prior_low,
                    ts,
                    highs,
                    lows,
                    closes,
                    atr_value,
                    confirm_n,
                    step,
                    n,
                    timeframe,
                )
            )
    return events


def _resolve_breakout(
    i: int,
    direction: str,
    level: float,
    ts: np.ndarray,
    highs: np.ndarray,
    lows: np.ndarray,
    closes: np.ndarray,
    atr_value: float,
    confirm_n: int,
    step: int,
    n: int,
    timeframe: str,
) -> list[dict[str, object]]:
    """Tentukan status breakout (PENDING/CONFIRMED/INVALIDATED) dalam N bar."""
    state = "PENDING"
    confirmed_at: int | None = None
    retest_ts: int | None = None
    failed_ts: int | None = None
    last_seen = i

    for j in range(i + 1, min(i + 1 + confirm_n, n)):
        last_seen = j
        if direction == "BULLISH":
            if closes[j] < level:
                state = "INVALIDATED"
                failed_ts = int(ts[j])
                break
            if lows[j] <= level and closes[j] >= level:
                retest_ts = int(ts[j])
                state = "CONFIRMED"
                confirmed_at = int(ts[j]) + step
                break
        else:
            if closes[j] > level:
                state = "INVALIDATED"
                failed_ts = int(ts[j])
                break
            if highs[j] >= level and closes[j] <= level:
                retest_ts = int(ts[j])
                state = "CONFIRMED"
                confirmed_at = int(ts[j]) + step
                break

    # Fallback hanya bila jendela konfirmasi sudah lengkap (n menutup i + confirm_n).
    # Bila data berakhir di tengah jendela, status tetap PENDING agar tidak ada
    # konfirmasi sebelum bukti cukup (anti lookahead).
    window_complete = n >= i + 1 + confirm_n
    if state == "PENDING" and window_complete and last_seen > i:
        still_valid = (
            closes[last_seen] > level
            if direction == "BULLISH"
            else closes[last_seen] < level
        )
        if still_valid:
            state = "CONFIRMED"
            confirmed_at = int(ts[last_seen]) + step

    magnitude = (
        abs(closes[i] - level) / atr_value if atr_value > 0 else 0.0
    )
    invalidation_price = level
    events = [
        _base_event(
            "BREAKOUT",
            timeframe,
            int(ts[i]),
            closes[i],
            direction,
            state,
            level=level,
            confirmed_at_ts=confirmed_at,
            invalidation_price=invalidation_price,
            invalidation={
                "type": "close_back_inside",
                "price": round(level, 8),
                "note": "close kembali ke dalam level membatalkan breakout",
            },
            reason=(
                f"close {closes[i]:.2f} menembus channel {level:.2f} "
                f"sebesar {magnitude:.2f}x ATR"
            ),
            atr_value=atr_value,
            extra={"magnitude_atr": round(magnitude, 4)},
        )
    ]
    if retest_ts is not None:
        events.append(
            _base_event(
                "RETEST",
                timeframe,
                retest_ts,
                level,
                direction,
                "CONFIRMED",
                level=level,
                confirmed_at_ts=confirmed_at,
                invalidation_price=invalidation_price,
                invalidation={
                    "type": "close_back_inside",
                    "price": round(level, 8),
                },
                reason="retest level breakout tertahan, close kembali di sisi breakout",
                atr_value=atr_value,
            )
        )
    if state == "INVALIDATED" and failed_ts is not None:
        events.append(
            _base_event(
                "FAILED_BREAKOUT",
                timeframe,
                failed_ts,
                closes[i],
                direction,
                "INVALIDATED",
                level=level,
                confirmed_at_ts=failed_ts + step,
                invalidation_price=invalidation_price,
                invalidation={
                    "type": "failed",
                    "price": round(level, 8),
                },
                reason="close kembali melewati level breakout dalam jendela konfirmasi",
                atr_value=atr_value,
            )
        )
    return events


def _detect_sweeps(
    df: pd.DataFrame,
    swings: list[Swing],
    atr_ser: pd.Series,
    timeframe: str,
) -> list[dict[str, object]]:
    n = len(df)
    if n == 0 or not swings:
        return []
    highs = df["high"].to_numpy(dtype="float64")
    lows = df["low"].to_numpy(dtype="float64")
    closes = df["close"].to_numpy(dtype="float64")
    ts = df["timestamp"].to_numpy(dtype="int64")
    step = timeframe_ms(timeframe)

    events: list[dict[str, object]] = []
    for swing in swings:
        start = swing.confirmed_index + 1
        end = min(start + SWEEP_HORIZON_BARS, n)
        if start >= end:
            continue
        for i in range(start, end):
            if swing.kind == "HIGH":
                if highs[i] > swing.price and closes[i] < swing.price:
                    depth = (highs[i] - swing.price) / _atr_at(atr_ser, i) if _atr_at(atr_ser, i) > 0 else 0.0
                    events.append(
                        _base_event(
                            "LIQUIDITY_SWEEP",
                            timeframe,
                            int(ts[i]),
                            highs[i],
                            "BEARISH",
                            "CONFIRMED",
                            level=swing.price,
                            confirmed_at_ts=int(ts[i]) + step,
                            invalidation_price=float(highs[i]),
                            invalidation={
                                "type": "close_above",
                                "price": round(float(highs[i]), 8),
                                "note": "sweep gugur bila close melewati wick tertinggi",
                            },
                            reason=(
                                "wick menembus swing high lalu close kembali di bawah level"
                            ),
                            atr_value=_atr_at(atr_ser, i),
                            extra={"depth_atr": round(depth, 4)},
                        )
                    )
                    break
                if closes[i] > swing.price:
                    break
            else:
                if lows[i] < swing.price and closes[i] > swing.price:
                    depth = (swing.price - lows[i]) / _atr_at(atr_ser, i) if _atr_at(atr_ser, i) > 0 else 0.0
                    events.append(
                        _base_event(
                            "LIQUIDITY_SWEEP",
                            timeframe,
                            int(ts[i]),
                            lows[i],
                            "BULLISH",
                            "CONFIRMED",
                            level=swing.price,
                            confirmed_at_ts=int(ts[i]) + step,
                            invalidation_price=float(lows[i]),
                            invalidation={
                                "type": "close_below",
                                "price": round(float(lows[i]), 8),
                                "note": "sweep gugur bila close melewati wick terendah",
                            },
                            reason=(
                                "wick menembus swing low lalu close kembali di atas level"
                            ),
                            atr_value=_atr_at(atr_ser, i),
                            extra={"depth_atr": round(depth, 4)},
                        )
                    )
                    break
                if closes[i] < swing.price:
                    break
    return events


def _detect_pullback(
    df: pd.DataFrame,
    swings: list[Swing],
    atr_ser: pd.Series,
    timeframe: str,
    trend: dict[str, object],
) -> dict[str, object] | None:
    highs = [s for s in swings if s.kind == "HIGH"]
    lows = [s for s in swings if s.kind == "LOW"]
    if not highs or not lows:
        return None
    last_high = highs[-1]
    last_low = lows[-1]
    atr_value = _atr_at(atr_ser, len(df) - 1)
    if atr_value <= 0:
        return None
    close = float(df["close"].iloc[-1])
    leg = last_high.price - last_low.price
    if leg <= 0:
        return None
    leg_atr = leg / atr_value

    if last_low.index < last_high.index:
        retrace = (last_high.price - close) / leg
        if (
            leg_atr >= PULLBACK_MIN_LEG_ATR
            and PULLBACK_LOW <= retrace <= PULLBACK_HIGH
            and close > last_low.price
        ):
            return _pullback_event(
                df,
                timeframe,
                "BULLISH",
                last_high,
                last_low,
                close,
                retrace,
                leg_atr,
                atr_value,
            )
    else:
        retrace = (close - last_low.price) / leg
        if (
            leg_atr >= PULLBACK_MIN_LEG_ATR
            and PULLBACK_LOW <= retrace <= PULLBACK_HIGH
            and close < last_high.price
        ):
            return _pullback_event(
                df,
                timeframe,
                "BEARISH",
                last_high,
                last_low,
                close,
                retrace,
                leg_atr,
                atr_value,
            )
    return None


def _pullback_event(
    df: pd.DataFrame,
    timeframe: str,
    direction: str,
    swing_high: Swing,
    swing_low: Swing,
    close: float,
    retrace: float,
    leg_atr: float,
    atr_value: float,
) -> dict[str, object]:
    ts = int(df["timestamp"].iloc[-1])
    step = timeframe_ms(timeframe)
    invalid = swing_low.price if direction == "BULLISH" else swing_high.price
    return _base_event(
        "PULLBACK",
        timeframe,
        ts,
        close,
        direction,
        "CONFIRMED",
        level=round(swing_low.price if direction == "BULLISH" else swing_high.price, 8),
        confirmed_at_ts=ts + step,
        invalidation_price=invalid,
        invalidation={
            "type": "close_below_leg" if direction == "BULLISH" else "close_above_leg",
            "price": round(invalid, 8),
            "note": "pullback berubah menjadi reversal bila leg dilanggar",
        },
        reason=(
            f"retracement {retrace * 100:.1f}% dari leg {leg_atr:.2f}x ATR"
        ),
        atr_value=atr_value,
        extra={
            "retracement_pct": round(retrace * 100, 2),
            "leg_atr": round(leg_atr, 4),
            "leg_high": round(swing_high.price, 8),
            "leg_low": round(swing_low.price, 8),
        },
    )


def _detect_range(
    swings: list[Swing],
    atr_value: float,
    timeframe: str,
    df: pd.DataFrame,
) -> dict[str, object] | None:
    if atr_value <= 0 or len(swings) < RANGE_SWINGS:
        return None
    recent = swings[-RANGE_SWINGS:]
    prices = [s.price for s in recent]
    upper = max(prices)
    lower = min(prices)
    width = upper - lower
    if width > RANGE_MAX_WIDTH_ATR * atr_value:
        return None
    ts = int(df["timestamp"].iloc[-1])
    return _base_event(
        "RANGE",
        timeframe,
        ts,
        (upper + lower) / 2.0,
        "NEUTRAL",
        "CONFIRMED",
        level=round((upper + lower) / 2.0, 8),
        confirmed_at_ts=ts + timeframe_ms(timeframe),
        invalidation_price=None,
        invalidation={
            "type": "close_outside_range",
            "price": round(upper, 8),
            "note": "range berakhir bila close keluar dari batas",
        },
        reason=(
            f"{RANGE_SWINGS} swing terakhir dalam lebar {width / atr_value:.2f}x ATR"
        ),
        atr_value=atr_value,
        extra={
            "upper": round(upper, 8),
            "lower": round(lower, 8),
            "width_atr": round(width / atr_value, 4),
            "swing_count": RANGE_SWINGS,
        },
    )


def equal_level_events(
    df: pd.DataFrame, timeframe: str
) -> list[dict[str, object]]:
    """Equal highs/lows berdasarkan ATR TF (wrapper deterministik)."""
    atr = atr_series(df)
    atr_value = _atr_at(atr, len(df) - 1)
    swings = detect_swings(df, PIVOT_K[timeframe])
    return equal_levels(swings, atr_value, timeframe)


def recent_events(
    report: StructureReport,
    timeframe: str,
    types: tuple[str, ...],
    bars: int | None = None,
) -> list[dict[str, object]]:
    """Event tipe tertentu dalam jendela ``bars`` candle terakhir."""
    if report.last_ts is None:
        return []
    window = bars if bars is not None else 5
    start_ts = int(report.last_ts) - window * timeframe_ms(timeframe)
    return [
        e
        for e in report.events
        if e["event"] in types and int(e["ts"]) >= start_ts
    ]


def confirmed_event_as_of(report: StructureReport, event: dict[str, object]) -> bool:
    """Require occurrence in the retained frame and confirmation by its close."""
    if report.last_ts is None or int(event["ts"]) > report.last_ts:
        return False
    status = event.get("confirmation_state")
    if status not in (None, "CONFIRMED") and (
        status, event.get("event")
    ) != ("INVALIDATED", "FAILED_BREAKOUT"):
        return False
    cutoff = report.closed_through_ms
    if cutoff is None:
        cutoff = report.last_ts
    confirmed_at = event.get("confirmed_at_ts")
    return confirmed_at is None or int(confirmed_at) <= cutoff


def recent_events_as_of(
    report: StructureReport,
    timeframe: str,
    types: tuple[str, ...],
    *,
    bars: int,
    pending_only: bool = False,
) -> list[dict[str, object]]:
    """Return recent confirmed evidence or occurred pending annotations."""
    if report.last_ts is None:
        return []
    events = recent_events(report, timeframe, types, bars=bars)
    if pending_only:
        return [
            event for event in events
            if int(event["ts"]) <= report.last_ts and event.get("confirmation_state") == "PENDING"
        ]
    return [event for event in events if confirmed_event_as_of(report, event)]


def estimate_rr(entry: float, invalidation: float, target: float) -> dict[str, object]:
    """R:R sederhana deterministik (tanpa fee). Mengembalikan None bila risk<=0."""
    risk = abs(entry - invalidation)
    reward = abs(target - entry)
    if risk <= 0:
        return {"risk": 0.0, "reward": reward, "rr": None, "valid": False}
    return {
        "risk": round(risk, 8),
        "reward": round(reward, 8),
        "rr": round(reward / risk, 4),
        "valid": True,
    }
