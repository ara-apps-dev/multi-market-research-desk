"""Bounded public Kraken spot OHLC for the read-only Q&A session."""

import json
import ssl
import time
from urllib.parse import urlencode
from urllib.request import Request, urlopen

import certifi
import pandas as pd

from analysis.mtf import MTF_TIMEFRAMES, MTFContext, timeframe_ms
from forward.collector import validate_candles
from market_data.storage import OHLCV_COLUMNS

SOURCE = "Kraken spot public OHLC"
ENDPOINT = "https://api.kraken.com/0/public/OHLC"
PAIRS = {
    "BTC/USDT": ("XBTUSDT", "XBTUSDT"),
    "BTC/USD": ("XBTUSD", "XXBTZUSD"),
    "ETH/USD": ("ETHUSD", "XETHZUSD"),
}
MAX_BYTES = 256 * 1024
MIN_BARS = 120
SETTLE_MS = 5_000
REQUEST_SPACING_SECONDS = 1.0
REQUEST_TIMEOUT_SECONDS = 8


class MarketDataUnavailable(RuntimeError):
    """Raised when the current session cannot use a complete fresh batch."""


def _download(pair, interval, since):
    query = urlencode({"pair": pair, "interval": interval, "since": since})
    request = Request(f"{ENDPOINT}?{query}", headers={"Cache-Control": "no-cache"})
    tls = ssl.create_default_context(cafile=certifi.where())
    with urlopen(request, timeout=REQUEST_TIMEOUT_SECONDS, context=tls) as response:
        raw = response.read(MAX_BYTES + 1)
    if len(raw) > MAX_BYTES:
        raise ValueError("Respons OHLC melebihi batas.")
    return json.loads(raw)


def _decode(payload, response_pair, step, cutoff):
    if payload["error"]:
        raise ValueError("Endpoint publik Kraken mengembalikan error.")
    rows = payload["result"][response_pair]
    if not isinstance(rows, list) or not rows:
        raise ValueError("Kraken tidak mengembalikan candle.")
    # Kraken always includes the open candle last. Drop it even when our
    # local clock is ahead; the common cutoff separately clips all frames.
    records = [(row[0] * 1_000, row[1], row[2], row[3], row[4], row[6])
               for row in rows[:-1] if row[0] * 1_000 + step <= cutoff]
    frame, problems, _ = validate_candles(
        pd.DataFrame.from_records(records, columns=OHLCV_COLUMNS), step, now_ms=cutoff
    )
    if problems or len(frame) != len(records) or len(frame) < MIN_BARS:
        raise ValueError("Jumlah candle kurang, ada duplikat, atau OHLCV tidak valid.")
    timestamps = frame["timestamp"]
    if (timestamps % step != 0).any() or (timestamps.diff().iloc[1:] != step).any():
        raise ValueError("Timestamp candle tidak berurutan atau ada gap.")
    if int(timestamps.iloc[-1]) + step != cutoff // step * step:
        raise ValueError("Candle tertutup terbaru belum tersedia di sumber data.")
    return frame


class FreshMarket:
    """Fetch four aligned frames per settled minute without writing data."""

    def __init__(self):
        self._context = None
        self._last_request = None

    def context(self, symbol):
        if symbol not in PAIRS:
            raise ValueError("Pair tidak tersedia di feed Kraken.")
        minute = timeframe_ms("1m")
        cutoff = (time.time_ns() // 1_000_000 - SETTLE_MS) // minute * minute
        cached = self._context
        if cached is not None and cached.symbol == symbol and cached.cutoff_ms == cutoff:
            return cached

        pair, response_pair = PAIRS[symbol]
        frames = {}
        for tf in MTF_TIMEFRAMES:
            step = timeframe_ms(tf)
            if self._last_request is not None:
                remaining = REQUEST_SPACING_SECONDS - (time.monotonic() - self._last_request)
                if remaining > 0:
                    time.sleep(remaining)
            self._last_request = time.monotonic()
            try:
                payload = _download(pair, step // minute, (cutoff - 720 * step) // 1_000)
                frames[tf] = _decode(payload, response_pair, step, cutoff)
            except (OSError, ValueError, KeyError, TypeError, IndexError, OverflowError) as exc:
                raise MarketDataUnavailable(f"{SOURCE} {symbol} {tf}: {exc}") from exc

        if time.time_ns() // 1_000_000 - cutoff > 2 * minute:
            raise MarketDataUnavailable("Pengambilan data melewati batas umur dua menit.")
        self._context = MTFContext(symbol, cutoff, SOURCE, frames)
        return self._context
