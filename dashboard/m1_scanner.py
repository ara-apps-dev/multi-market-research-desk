"""Exploratory M1 microstructure observations from closed OHLC candles."""

from analysis.mtf import iso_utc

LOOKBACK_BARS = 20
COUNT_WINDOW = 60


def _event_at(frame, index):
    prior = frame.iloc[index - LOOKBACK_BARS:index]
    bar = frame.iloc[index]
    previous_close = float(frame.iloc[index - 1]["close"])
    high = float(prior["high"].max())
    low = float(prior["low"].min())
    close = float(bar["close"])
    if float(bar["low"]) < low and close > low:
        return "SWEEP_LOW_RECLAIM", low
    if float(bar["high"]) > high and close < high:
        return "SWEEP_HIGH_REJECT", high
    if close > high and previous_close <= high:
        return "BREAKOUT_UP", high
    if close < low and previous_close >= low:
        return "BREAKOUT_DOWN", low
    return None


def scan_m1(frame):
    """Count confirmed range breaks/reclaims; never labels them as entries."""
    if frame is None or len(frame) < LOOKBACK_BARS + 2:
        bars = 0 if frame is None else len(frame)
        return {
            "state": "INSUFFICIENT", "bars": bars,
            "required_bars": LOOKBACK_BARS + 2, "events_60": 0,
            "last_close": None, "range_high": None, "range_low": None,
            "last_bar_utc": None,
            "summary": "Riwayat candle M1 belum cukup untuk membaca rentang mikro.",
        }

    start = max(LOOKBACK_BARS, len(frame) - COUNT_WINDOW)
    events = []
    for index in range(start, len(frame)):
        event = _event_at(frame, index)
        if event:
            kind, level = event
            events.append({
                "type": kind, "level": level,
                "at_utc": iso_utc(int(frame.iloc[index]["timestamp"])),
                "close": float(frame.iloc[index]["close"]),
            })

    current_range = frame.iloc[-LOOKBACK_BARS - 1:-1]
    last = frame.iloc[-1]
    latest = events[-1] if events and events[-1]["at_utc"] == iso_utc(int(last["timestamp"])) else None
    if latest:
        summaries = {
            "BREAKOUT_UP": "Candle M1 tertutup menembus batas atas rentang 20 candle.",
            "BREAKOUT_DOWN": "Candle M1 tertutup menembus batas bawah rentang 20 candle.",
            "SWEEP_LOW_RECLAIM": "Harga sempat menembus batas bawah lalu tutup kembali di atasnya.",
            "SWEEP_HIGH_REJECT": "Harga sempat melewati batas atas lalu tutup kembali di bawahnya.",
        }
        state = latest["type"]
        summary = summaries[state]
    else:
        state = "NO_NEW_EVENT"
        summary = "Candle M1 terakhir belum menutup breakout atau sweep-reclaim pada rentang 20 candle."
    return {
        "state": state, "bars": len(frame), "lookback_bars": LOOKBACK_BARS,
        "events_60": len(events), "latest_event": latest,
        "last_close": float(last["close"]),
        "range_high": float(current_range["high"].max()),
        "range_low": float(current_range["low"].min()),
        "last_bar_utc": iso_utc(int(last["timestamp"])),
        "summary": summary,
        "scope": "observasi mikrostruktur saja; bukan setup atau instruksi entry",
    }
