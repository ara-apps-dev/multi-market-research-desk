"""Build a read-only XAU/USD MTF review from closed broker candles."""

from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

from analysis.local_qwen import REASONS
from analysis.mtf import MTFContext, MTF_TIMEFRAMES, TF_MS, empty_frame
from analysis.stage8 import analyze_context, build_diagnostic
from market_data.storage import OHLCV_COLUMNS, normalize_ohlcv
from dashboard.multi_source import read_mt5_history
from dashboard.m1_scanner import scan_m1

MIN_BARS_PER_TIMEFRAME = 100


def build_xau_analysis(mt5_files):
    """Return the unchanged deterministic analyst result and a UI payload."""
    history = read_mt5_history(Path(mt5_files) / "research_feed_XAUUSD.csv")
    if not history:
        raise RuntimeError("Riwayat candle XAUUSD dari MT5 belum tersedia.")

    cutoff_ms = int(datetime.now(timezone.utc).timestamp() * 1000)
    frames = {}
    source = "MT5_BROKER"
    for timeframe in MTF_TIMEFRAMES:
        display = {"1h": "H1", "15m": "M15", "5m": "M5", "1m": "M1"}[timeframe]
        rows = history.get(display, [])
        if not rows:
            frames[timeframe] = empty_frame()
            continue
        source = rows[-1]["source"]
        frame = pd.DataFrame([
            {
                "timestamp": row["open_epoch"] * 1000,
                "open": row["open"], "high": row["high"],
                "low": row["low"], "close": row["close"],
                "volume": row["tick_volume"],
            }
            for row in rows
            if row["open_epoch"] * 1000 + TF_MS[timeframe] <= cutoff_ms
        ], columns=OHLCV_COLUMNS)
        frames[timeframe] = normalize_ohlcv(frame) if not frame.empty else empty_frame()

    if all(frame.empty for frame in frames.values()):
        raise RuntimeError("Belum ada candle XAUUSD tertutup yang bisa dianalisis.")
    labels = {"1h": "H1", "15m": "M15", "5m": "M5", "1m": "M1"}
    short = [f"{labels[timeframe]} {len(frames[timeframe])}/{MIN_BARS_PER_TIMEFRAME}"
             for timeframe in MTF_TIMEFRAMES
             if len(frames[timeframe]) < MIN_BARS_PER_TIMEFRAME]
    if short:
        raise RuntimeError("Riwayat XAUUSD belum cukup untuk analisis multi-timeframe: "
                           + ", ".join(short) + " candle tertutup.")
    context = MTFContext("XAU/USD", cutoff_ms, f"MT5:{source}", frames)
    analysis = analyze_context(context)
    diagnostic = build_diagnostic(analysis)
    review = diagnostic["entry_review"]
    payload = {
        "symbol": "XAU/USD", "broker_symbol": "XAUUSD", "source": source,
        "asof_utc": context.asof_utc,
        "data_status": analysis.snapshot["data_status"],
        "closed_price": context.last_close("1m") or context.last_close("1h"),
        "timeframes": context.info(),
        "closes": context.frames["1m"][["timestamp", "close"]].tail(90).values.tolist(),
        "market_state": diagnostic["markets_state"],
        "bias": diagnostic["bias"],
        "review": review,
        "reversal": diagnostic.get("reversal"),
        "reason_labels": [REASONS.get(code, code) for code in review["reason_codes"]],
        "m1_scan": scan_m1(context.frames["1m"]),
        "order_execution": "OFF",
        "research_only": True,
    }
    return analysis, payload
