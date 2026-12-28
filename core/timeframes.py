"""Utilitas timeframe untuk CCXT dan annualisasi metrik."""

TIMEFRAME_MS = {
    "1m": 60_000,
    "5m": 300_000,
    "15m": 900_000,
    "30m": 1_800_000,
    "1h": 3_600_000,
    "4h": 14_400_000,
    "1d": 86_400_000,
}

MS_PER_YEAR = 365 * 24 * 60 * 60 * 1000


def timeframe_ms(timeframe: str) -> int:
    """Kembalikan durasi satu candle dalam milidetik."""
    try:
        return TIMEFRAME_MS[timeframe]
    except KeyError as exc:
        supported = ", ".join(TIMEFRAME_MS)
        raise ValueError(f"timeframe tidak didukung: {timeframe!r} (pilihan: {supported})") from exc


def bars_per_year(timeframe: str) -> float:
    """Perkiraan jumlah candle per tahun, untuk annualisasi Sharpe."""
    return MS_PER_YEAR / timeframe_ms(timeframe)
