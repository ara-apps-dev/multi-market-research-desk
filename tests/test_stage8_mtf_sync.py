"""Stage 8 Phase B: sinkronisasi multi-timeframe (H1/M15/M5/M1) dan no-lookahead.

Hanya riset/analisis. Data sintetis deterministik; tanpa network; tanpa order.

Kontrak waktu yang diuji:
- ``ts`` candle = waktu OPEN (epoch ms, UTC).
- Candle closed pada ``ts + tf_ms`` (CLOSE, eksklusif).
- Candle hanya dipakai bila ``ts + tf_ms <= cutoff`` (cutoff inklusif).
- ``asof`` tanpa zona waktu diperlakukan sebagai UTC.

Defek B1 (normalize_ohlcv) dan B2 (_resolve_breakout) sudah diperbaiki pada
Phase B.1; regresinya diuji di kelas DuplicateTimestampTests dan NoLookaheadTests.
Lihat data/stage8_phase_b_report.md dan data/stage8_phase_b1_remediation_report.md.
"""

from __future__ import annotations

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
import pandas as pd

from analysis.mtf import (
    MTF_TIMEFRAMES,
    STALENESS_MS,
    TF_MS,
    MTFContext,
    bucket_floor,
    build_context,
    closed_frame,
    iso_utc,
    resolve_cutoff,
    timeframe_ms,
)
from analysis.structure import analyze_structure
from analysis.swings import PIVOT_K, detect_swings
from forward.manifest import partition_path
from market_data.storage import normalize_ohlcv, save_ohlcv, validate_dataset
from tests.helpers import START_MS, make_ohlcv

SYMBOL = "BTC/USDT"
HOUR = TF_MS["1h"]
END_MS = START_MS + 24 * HOUR  # close candle terakhir seluruh TF
BARS = {"1h": 24, "15m": 96, "5m": 288, "1m": 1440}  # 24 jam per TF
STRUCT_EVENTS = ("BOS", "CHoCH", "LIQUIDITY_SWEEP")


def _base_frames() -> dict[str, pd.DataFrame]:
    """Satu rangkaian sintetis per TF; semua mulai di START_MS dan berakhir di END_MS."""
    frames: dict[str, pd.DataFrame] = {}
    for idx, tf in enumerate(MTF_TIMEFRAMES):
        df = make_ohlcv(n=BARS[tf], seed=7 + idx)
        df["timestamp"] = START_MS + np.arange(BARS[tf], dtype="int64") * TF_MS[tf]
        frames[tf] = df
    return frames


BASE = _base_frames()


def _write(data_dir: Path, frames: dict[str, pd.DataFrame]) -> None:
    for tf, df in frames.items():
        save_ohlcv(df, partition_path(data_dir, SYMBOL, tf, START_MS))


def _cut_before(frames: dict[str, pd.DataFrame], cutoff_ms: int) -> dict[str, pd.DataFrame]:
    """Salinan setiap TF yang hanya berisi candle dengan open < cutoff."""
    return {tf: df[df["timestamp"] < cutoff_ms].reset_index(drop=True) for tf, df in frames.items()}


def _iso(ms: int) -> str:
    return iso_utc(ms)


def _event_key(e: dict[str, object]) -> tuple:
    return (
        e["event"],
        e["ts"],
        e["price"],
        e["level"],
        e["confirmation_state"],
        e["confirmed_at_ts"],
    )


class TimestampAlignmentTests(unittest.TestCase):
    def test_bucket_floor_aligns_to_timeframe_grid(self) -> None:
        self.assertEqual(bucket_floor(START_MS + 90_000, "1m"), START_MS + 60_000)
        self.assertEqual(bucket_floor(START_MS + 899_999, "15m"), START_MS)
        self.assertEqual(bucket_floor(START_MS + HOUR + 1, "1h"), START_MS + HOUR)

    def test_base_bars_lie_on_their_timeframe_grid(self) -> None:
        for tf, df in BASE.items():
            with self.subTest(tf=tf):
                ts = df["timestamp"].to_numpy(dtype="int64")
                self.assertTrue(np.all(ts % TF_MS[tf] == START_MS % TF_MS[tf]))

    def test_timeframe_ms_rejects_unsupported_timeframe(self) -> None:
        with self.assertRaises(ValueError):
            timeframe_ms("4h")

    def test_all_timeframes_end_on_same_close_boundary(self) -> None:
        with TemporaryDirectory() as tmp:
            _write(Path(tmp), BASE)
            ctx = build_context(tmp, SYMBOL)
        self.assertEqual(ctx.cutoff_ms, END_MS)
        for tf in MTF_TIMEFRAMES:
            with self.subTest(tf=tf):
                self.assertEqual(ctx.closed_through_ms(tf), END_MS)
                self.assertEqual(ctx.age_ms(tf), 0)


class TimezoneConsistencyTests(unittest.TestCase):
    def test_offset_and_utc_forms_resolve_to_same_instant(self) -> None:
        utc = resolve_cutoff({}, "2024-01-01T01:00:00Z")
        shanghai = resolve_cutoff({}, "2024-01-01T09:00:00+08:00")
        self.assertEqual(utc, shanghai)
        self.assertEqual(utc, START_MS + HOUR)

    def test_naive_asof_is_treated_as_utc(self) -> None:
        self.assertEqual(
            resolve_cutoff({}, "2024-01-01 01:00"),
            resolve_cutoff({}, "2024-01-01T01:00:00Z"),
        )

    def test_local_offset_does_not_shift_candle_alignment(self) -> None:
        # 08:00 di Asia/Shanghai (+08:00) == 00:00 UTC == open candle pertama.
        cutoff = resolve_cutoff({}, "2024-01-01T08:00:00+08:00")
        self.assertEqual(cutoff, START_MS)
        self.assertEqual(_iso(cutoff), "2024-01-01T00:00:00+00:00")

    def test_iso_output_is_utc(self) -> None:
        self.assertEqual(iso_utc(START_MS), "2024-01-01T00:00:00+00:00")
        self.assertIsNone(iso_utc(None))

    def test_invalid_asof_is_rejected(self) -> None:
        with self.assertRaises(ValueError):
            resolve_cutoff({}, "bukan-tanggal")

    def test_resolve_cutoff_without_data_or_asof_fails_closed(self) -> None:
        with self.assertRaises(FileNotFoundError):
            resolve_cutoff({}, None)


class ClosedCandleFilterTests(unittest.TestCase):
    def setUp(self) -> None:
        self.h1 = BASE["1h"]

    def test_candle_closing_exactly_at_cutoff_is_kept(self) -> None:
        cutoff = START_MS + HOUR  # close bar pertama tepat di cutoff
        out = closed_frame(self.h1, "1h", cutoff)
        self.assertEqual(int(out["timestamp"].iloc[-1]), START_MS)

    def test_candle_still_open_at_cutoff_is_excluded(self) -> None:
        cutoff = START_MS + HOUR - 1  # 1 ms sebelum close bar pertama
        self.assertTrue(closed_frame(self.h1, "1h", cutoff).empty)

    def test_cutoff_at_open_time_keeps_nothing(self) -> None:
        self.assertTrue(closed_frame(self.h1, "1h", START_MS).empty)

    def test_in_progress_bar_never_appears_mid_period(self) -> None:
        # Di tengah H1 pertama, tidak ada candle H1 yang boleh lolos.
        cutoff = START_MS + HOUR // 2
        self.assertTrue(closed_frame(self.h1, "1h", cutoff).empty)

    def test_closed_frame_on_empty_frame_returns_empty(self) -> None:
        empty = BASE["1h"].iloc[0:0]
        self.assertTrue(closed_frame(empty, "1h", END_MS).empty)

    def test_closed_frame_rejects_unsupported_timeframe(self) -> None:
        with self.assertRaises(ValueError):
            closed_frame(self.h1, "4h", END_MS)


class HTFLTFIsolationTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = TemporaryDirectory()
        self.data_dir = Path(self._tmp.name)
        _write(self.data_dir, BASE)
        # Cutoff 01:30 UTC: H1 bar 01:00-02:00 masih open, M15/M5/M1 sudah ada yang closed.
        self.cutoff = START_MS + HOUR + HOUR // 2
        self.ctx = build_context(self.data_dir, SYMBOL, asof=_iso(self.cutoff))

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_open_htf_candle_is_excluded(self) -> None:
        self.assertEqual(self.ctx.last_ts("1h"), START_MS)

    def test_ltf_keeps_candles_closed_by_cutoff(self) -> None:
        self.assertEqual(self.ctx.last_ts("15m"), self.cutoff - TF_MS["15m"])
        self.assertEqual(self.ctx.last_ts("5m"), self.cutoff - TF_MS["5m"])
        self.assertEqual(self.ctx.last_ts("1m"), self.cutoff - TF_MS["1m"])

    def test_every_retained_candle_is_closed_by_cutoff(self) -> None:
        for tf in MTF_TIMEFRAMES:
            with self.subTest(tf=tf):
                closed_through = self.ctx.closed_through_ms(tf)
                self.assertIsNotNone(closed_through)
                self.assertLessEqual(closed_through, self.ctx.cutoff_ms)

    def test_open_htf_candle_content_cannot_influence_ltf(self) -> None:
        # Ubah harga H1 bar 01:00 (masih open pada cutoff).
        mutated = {tf: df.copy() for tf, df in BASE.items()}
        h1 = mutated["1h"]
        idx = h1.index[h1["timestamp"] == START_MS + HOUR][0]
        h1.loc[idx, ["open", "high", "low", "close"]] *= 1.5
        with TemporaryDirectory() as tmp:
            _write(Path(tmp), mutated)
            other = build_context(tmp, SYMBOL, asof=_iso(self.cutoff))
        for tf in ("15m", "5m", "1m"):
            with self.subTest(tf=tf):
                self.assertEqual(self.ctx.data_hash(tf), other.data_hash(tf))
                self.assertEqual(
                    analyze_structure(self.ctx.frames[tf], tf).events,
                    analyze_structure(other.frames[tf], tf).events,
                )
        # H1 yang open memang berubah, tetapi tidak boleh terlihat di konteks.
        self.assertEqual(self.ctx.data_hash("1h"), other.data_hash("1h"))


class NoLookaheadTests(unittest.TestCase):
    def test_future_appended_candles_do_not_change_past_context(self) -> None:
        cutoff = START_MS + 6 * HOUR
        with TemporaryDirectory() as full_tmp, TemporaryDirectory() as past_tmp:
            _write(Path(full_tmp), BASE)
            _write(Path(past_tmp), _cut_before(BASE, cutoff))
            full = build_context(full_tmp, SYMBOL, asof=_iso(cutoff))
            past = build_context(past_tmp, SYMBOL, asof=_iso(cutoff))
        self.assertEqual(full.cutoff_ms, past.cutoff_ms)
        for tf in MTF_TIMEFRAMES:
            with self.subTest(tf=tf):
                self.assertEqual(full.data_hash(tf), past.data_hash(tf))
                self.assertEqual(full.last_ts(tf), past.last_ts(tf))

    def test_context_never_exposes_candles_after_cutoff(self) -> None:
        cutoff = START_MS + 6 * HOUR
        with TemporaryDirectory() as tmp:
            _write(Path(tmp), BASE)
            ctx = build_context(tmp, SYMBOL, asof=_iso(cutoff))
        for tf in MTF_TIMEFRAMES:
            with self.subTest(tf=tf):
                df = ctx.frames[tf]
                if not df.empty:
                    self.assertLessEqual(int(df["timestamp"].max()) + TF_MS[tf], cutoff)

    def test_default_cutoff_is_latest_closed_boundary(self) -> None:
        with TemporaryDirectory() as tmp:
            _write(Path(tmp), BASE)
            ctx = build_context(tmp, SYMBOL)
        for tf in MTF_TIMEFRAMES:
            with self.subTest(tf=tf):
                self.assertLessEqual(ctx.closed_through_ms(tf), ctx.cutoff_ms)

    def test_same_inputs_give_identical_hashes(self) -> None:
        with TemporaryDirectory() as tmp:
            _write(Path(tmp), BASE)
            first = build_context(tmp, SYMBOL)
            second = build_context(tmp, SYMBOL)
        self.assertEqual(first.info(), second.info())

    def test_structure_at_cutoff_matches_closed_prefix_of_full_history(self) -> None:
        # Event BOS/CHoCH/LIQUIDITY_SWEEP yang terlihat pada cutoff T harus sama
        # persis dengan event pada riwayat penuh. Tidak boleh ada perubahan masa lalu.
        df = make_ohlcv(n=200, seed=11)
        full_keys = {
            _event_key(e)
            for e in analyze_structure(df, "1h").events_of(*STRUCT_EVENTS)
        }
        for cut in range(START_MS + 20 * HOUR, int(df["timestamp"].iloc[-1]) + HOUR, HOUR):
            with self.subTest(cutoff=_iso(cut)):
                closed = closed_frame(df, "1h", cut)
                prefix = analyze_structure(closed, "1h").events_of(*STRUCT_EVENTS)
                for e in prefix:
                    self.assertIn(_event_key(e), full_keys)

    def test_breakout_state_at_cutoff_is_not_revised_by_future_bars(self) -> None:
        # Kontrak: state yang sudah CONFIRMED/INVALIDATED pada cutoff T tidak
        # boleh berubah ketika candle setelah T ditambahkan. Breakout pada
        # jendela konfirmasi yang belum lengkap harus tetap PENDING.
        df = make_ohlcv(n=300, seed=3, vol=0.01)
        full = {
            e["ts"]: e["confirmation_state"]
            for e in analyze_structure(df, "1h").events_of("BREAKOUT")
        }
        mismatches: list[tuple[str, int, str, str]] = []
        for cut in range(START_MS + 25 * HOUR, int(df["timestamp"].iloc[-1]) + HOUR, HOUR):
            closed = closed_frame(df, "1h", cut)
            for e in analyze_structure(closed, "1h").events_of("BREAKOUT"):
                state = e["confirmation_state"]
                if state == "PENDING":
                    continue  # PENDING boleh menjadi CONFIRMED/INVALIDATED nanti
                later = full.get(e["ts"])
                if later != state:
                    mismatches.append((_iso(cut), e["ts"], state, later))
        self.assertEqual(mismatches, [])

    def test_confirmed_swings_are_closed_by_cutoff(self) -> None:
        df = make_ohlcv(n=200, seed=11)
        k = PIVOT_K["1h"]
        for cut in range(START_MS + 10 * HOUR, int(df["timestamp"].iloc[-1]) + HOUR, HOUR):
            with self.subTest(cutoff=_iso(cut)):
                closed = closed_frame(df, "1h", cut)
                for s in detect_swings(closed, k):
                    self.assertLessEqual(s.confirmed_ts + HOUR, cut)


class MissingCandleTests(unittest.TestCase):
    def test_missing_bar_is_not_fabricated(self) -> None:
        h1 = BASE["1h"].drop(index=10).reset_index(drop=True)
        missing_ts = START_MS + 10 * HOUR
        with TemporaryDirectory() as tmp:
            frames = dict(BASE)
            frames["1h"] = h1
            _write(Path(tmp), frames)
            ctx = build_context(tmp, SYMBOL)
        out = ctx.frames["1h"]
        self.assertEqual(len(out), 23)
        self.assertNotIn(missing_ts, set(out["timestamp"].tolist()))

    def test_gap_is_reported_by_validation(self) -> None:
        h1 = BASE["1h"].drop(index=10).reset_index(drop=True)
        report = validate_dataset(h1, HOUR)
        self.assertEqual(report["gaps"], 1)
        self.assertEqual(report["missing_bars"], 1)
        self.assertFalse(report["complete"])

    def test_gap_does_not_shift_later_candles(self) -> None:
        h1 = BASE["1h"].drop(index=10).reset_index(drop=True)
        later = h1[h1["timestamp"] > START_MS + 10 * HOUR]
        original = BASE["1h"][BASE["1h"]["timestamp"] > START_MS + 10 * HOUR]
        self.assertTrue(
            np.array_equal(
                later[["open", "high", "low", "close", "volume"]].to_numpy(),
                original[["open", "high", "low", "close", "volume"]].to_numpy(),
            )
        )


class StalenessTests(unittest.TestCase):
    def _ctx_at(self, asof_ms: int) -> MTFContext:
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        _write(Path(tmp.name), BASE)
        return build_context(tmp.name, SYMBOL, asof=_iso(asof_ms))

    def test_fresh_context_is_not_stale(self) -> None:
        ctx = self._ctx_at(END_MS)
        self.assertFalse(ctx.stale("1h"))
        self.assertFalse(ctx.is_partial())

    def test_staleness_boundary_is_inclusive_of_threshold(self) -> None:
        threshold = STALENESS_MS["1h"]
        at_limit = self._ctx_at(END_MS + threshold)
        self.assertEqual(at_limit.age_ms("1h"), threshold)
        self.assertFalse(at_limit.stale("1h"))

    def test_one_ms_beyond_threshold_is_stale(self) -> None:
        threshold = STALENESS_MS["1h"]
        beyond = self._ctx_at(END_MS + threshold + 1)
        self.assertTrue(beyond.stale("1h"))
        self.assertTrue(beyond.is_partial())

    def test_lagging_timeframe_is_flagged_stale_not_aligned(self) -> None:
        # Kontrak: TF yang tertinggal harus ditandai stale, bukan "disejajarkan" diam-diam.
        frames = _cut_before(BASE, END_MS)
        frames["1m"] = BASE["1m"][BASE["1m"]["timestamp"] < END_MS - HOUR].reset_index(drop=True)
        with TemporaryDirectory() as tmp:
            _write(Path(tmp), frames)
            ctx = build_context(tmp, SYMBOL)
        self.assertTrue(ctx.stale("1m"))
        self.assertFalse(ctx.stale("1h"))
        self.assertTrue(ctx.is_partial())

    def test_missing_timeframe_is_stale(self) -> None:
        ctx = MTFContext(symbol=SYMBOL, cutoff_ms=END_MS, data_dir="", frames={})
        self.assertTrue(ctx.stale("1m"))
        self.assertIsNone(ctx.age_ms("1m"))

    def test_build_context_without_data_fails_closed(self) -> None:
        with TemporaryDirectory() as tmp:
            with self.assertRaises(FileNotFoundError):
                build_context(tmp, SYMBOL)


class DuplicateTimestampTests(unittest.TestCase):
    def test_duplicate_timestamps_are_unique_in_context(self) -> None:
        h1 = BASE["1h"]
        dup = h1.iloc[[5]].copy()
        dup["close"] = dup["close"] * 1.01
        with_dup = pd.concat([h1, dup], ignore_index=True)
        with TemporaryDirectory() as tmp:
            frames = dict(BASE)
            frames["1h"] = with_dup
            _write(Path(tmp), frames)
            ctx = build_context(tmp, SYMBOL)
        ts = ctx.frames["1h"]["timestamp"]
        self.assertTrue(ts.is_unique)
        self.assertEqual(len(ts), len(h1))

    def test_sorted_duplicate_keeps_last_row(self) -> None:
        base = pd.DataFrame(
            {
                "timestamp": [START_MS, START_MS + HOUR, START_MS + HOUR],
                "open": [1.0, 2.0, 2.0],
                "high": [1.5, 2.5, 2.5],
                "low": [0.5, 1.5, 1.5],
                "close": [1.0, 2.0, 9.0],
                "volume": [1.0, 1.0, 1.0],
            }
        )
        out = normalize_ohlcv(base)
        self.assertEqual(out["close"].tolist(), [1.0, 9.0])

    def test_unsorted_duplicate_keeps_last_row(self) -> None:
        # Kontrak "keep last" = kemunculan terakhir pada urutan INPUT, bukan
        # baris yang kebetulan ditambahkan terakhir. Sort harus stabil.
        for n in (5, 50, 200):
            for dup_at in (0, 1, n // 2):
                with self.subTest(n=n, dup_at=dup_at):
                    rows = [
                        {
                            "timestamp": i * 1000,
                            "open": 1.0,
                            "high": 2.0,
                            "low": 0.5,
                            "close": float(i),
                            "volume": 1.0,
                        }
                        for i in range(n)
                    ]
                    rows.append(
                        {
                            "timestamp": dup_at * 1000,
                            "open": 1.0,
                            "high": 2.0,
                            "low": 0.5,
                            "close": -1.0,
                            "volume": 1.0,
                        }
                    )
                    rng = np.random.default_rng(n + dup_at)
                    shuffled = [rows[i] for i in rng.permutation(len(rows))]
                    expected = [r["close"] for r in shuffled if r["timestamp"] == dup_at * 1000][-1]
                    out = normalize_ohlcv(pd.DataFrame(shuffled))
                    kept = out.loc[out["timestamp"] == dup_at * 1000, "close"].tolist()
                    self.assertEqual(kept, [expected])


class SwingConfirmationTimingTests(unittest.TestCase):
    TF = "1h"

    @classmethod
    def setUpClass(cls) -> None:
        cls.df = make_ohlcv(n=200, seed=11)
        cls.k = PIVOT_K[cls.TF]
        cls.full = detect_swings(cls.df, cls.k)

    def test_fixture_contains_swings(self) -> None:
        self.assertGreater(len(self.full), 0)

    def test_confirmation_index_is_pivot_plus_k(self) -> None:
        for s in self.full:
            with self.subTest(index=s.index):
                self.assertEqual(s.confirmed_index, s.index + self.k)
                self.assertEqual(s.confirmed_ts, int(self.df["timestamp"].iloc[s.index + self.k]))

    def test_swing_absent_until_right_side_candles_are_present(self) -> None:
        for s in self.full:
            with self.subTest(index=s.index):
                short = self.df.iloc[: s.confirmed_index].reset_index(drop=True)
                self.assertNotIn(
                    (s.kind, s.index), {(x.kind, x.index) for x in detect_swings(short, self.k)}
                )
                enough = self.df.iloc[: s.confirmed_index + 1].reset_index(drop=True)
                self.assertIn(
                    (s.kind, s.index), {(x.kind, x.index) for x in detect_swings(enough, self.k)}
                )

    def test_prefix_swings_match_full_history(self) -> None:
        full_keys = {(s.kind, s.index, s.price, s.confirmed_index) for s in self.full}
        for length in range(2 * self.k + 1, len(self.df) + 1, 7):
            prefix = self.df.iloc[:length].reset_index(drop=True)
            for s in detect_swings(prefix, self.k):
                with self.subTest(length=length, index=s.index):
                    self.assertIn((s.kind, s.index, s.price, s.confirmed_index), full_keys)
                    self.assertLess(s.confirmed_index, length)

    def test_closed_candle_cutoff_controls_swing_visibility(self) -> None:
        for s in self.full:
            conf_close = s.confirmed_ts + TF_MS[self.TF]
            with self.subTest(index=s.index):
                before = closed_frame(self.df, self.TF, conf_close - 1)
                self.assertNotIn(
                    (s.kind, s.index), {(x.kind, x.index) for x in detect_swings(before, self.k)}
                )
                at = closed_frame(self.df, self.TF, conf_close)
                self.assertIn(
                    (s.kind, s.index), {(x.kind, x.index) for x in detect_swings(at, self.k)}
                )

    def test_swing_timing_fields_are_consistent(self) -> None:
        for s in self.full:
            with self.subTest(index=s.index):
                self.assertLessEqual(s.ts, s.confirmed_ts)
                self.assertEqual(s.confirmed_ts - s.ts, self.k * HOUR)

    def test_detection_is_deterministic(self) -> None:
        again = detect_swings(self.df, self.k)
        self.assertEqual(self.full, again)


if __name__ == "__main__":
    unittest.main()
