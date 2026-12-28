# Stage 8 Phase B.1 Remediation Report

**Date:** 2026-12-18
**Mode:** RESEARCH / ANALYSIS / VISUALIZATION ONLY (live, paper, ML, order execution disabled)
**Scope:** Fix Defect B1 and Defect B2 found in Phase B. Phase C not started.

## 1. Phase B.1 Status at Start

NOT_STARTED. `data/stage8_phase_b1_remediation_report.md` did not exist, and both `@unittest.expectedFailure` decorators were still present in `tests/test_stage8_mtf_sync.py`.

## 2. Defects Reproduced (before any change)

Both defects were reproduced on the current code before editing.

- **B1** (`market_data/storage.py::normalize_ohlcv`): on randomized-order frames with one duplicate timestamp, 6 of 9 cases retained a row other than the last occurrence in input order. Deterministic case (sorted input) was correct.
- **B2** (`analysis/structure.py::_resolve_breakout`): on `make_ohlcv(n=300, seed=3, vol=0.01)` at 1h, 4 CONFIRMED→INVALIDATED state changes across hourly cutoffs when compared with full history (for example breakout `ts=1704297600000` CONFIRMED at cutoff `1704304800000`, INVALIDATED in full history).

## 3. Recorded Diagnosis of B2 (per brief: distinguish the cases)

- **Premature confirmation:** YES. When the available data ends inside the `confirm_n` window, the fallback at `last_seen` marked the breakout CONFIRMED using the last available close, even though the window was incomplete.
- **Legitimate later invalidation:** Not applicable to the defect. A later invalidation of a *completed-window* confirmed breakout cannot occur because `_resolve_breakout` stops at the first CONFIRMED/INVALIDATED event within the window.
- **Historical state rewriting:** YES, as a consequence. A state reported at cutoff T (CONFIRMED) could differ from the state in full history (INVALIDATED).
- **Incorrect event availability timestamps:** YES for the same fallback path. At cutoff index 112 on `make_breakout_ohlcv(n=200)`, `confirmed_at_ts` was set to the last-seen bar + step and later revised when more bars existed.

## 4. Changes Made

Backups created first: `data/backups/phase_b1_20261218/storage.py`, `structure.py`, `test_stage8_mtf_sync.py.bak` (SHA-256 matched pre-edit files: storage `ad248f04…`, structure `a83c2581…`).

| File | Change |
|---|---|
| `market_data/storage.py` (`normalize_ohlcv`) | `sort_values("timestamp", kind="mergesort")` before `drop_duplicates(keep="last")`. Stable sort preserves input order, so "keep last" keeps the last occurrence in input order. Public interface unchanged. |
| `analysis/structure.py` (`_resolve_breakout`) | Fallback confirmation now requires a complete window: `window_complete = n >= i + 1 + confirm_n`. If data ends mid-window, state stays PENDING. Public interface unchanged. |
| `tests/test_stage8_mtf_sync.py` | Removed both `expectedFailure` decorators. Corrected the B1 regression assertion: the previous version asserted `[-1.0]`, which assumed the appended row was always the survivor; under stable sort the correct contract is "last occurrence in shuffled input order". The test now computes the expected survivor from the shuffled input. Updated module docstring. |

No other implementation file was touched. No protected or historical file was modified.

## 5. Test Results (actual)

| Run | Ran | Result |
|---|---|---|
| `.venv/bin/python -m unittest tests.test_stage8_mtf_sync -v` | 46 | OK, 0 expected failures |
| `.venv/bin/python -m unittest tests.test_stage8_analysis` | 10 | OK |
| `.venv/bin/python -m unittest tests.test_storage -v` | 11 | OK |
| `.venv/bin/python -m unittest discover -s tests -t .` | 326 | OK, 0 expected failures, 0 failures, 0 errors |

No new expected failures were introduced. The count matches the prior baseline (326).

## 6. Post-fix Verification

- B1: randomized-order duplicate cases now keep the last occurrence in input order (0 failures across seeds).
- B2 on `make_ohlcv(n=300, seed=3, vol=0.01)`, all hourly cutoffs: 0 state revisions vs full history; 0 cases where `confirmed_at_ts > cutoff`; 0 `confirmed_at_ts` revisions; 43 PENDING→resolved transitions occur later, which is allowed.
- Historical dataset `data/ohlcv_BTCUSDT_1h.csv`: `dataset_hash` still matches metadata `sha256`; 43,799 bars. The dataset was not regenerated (the fix only changes duplicate handling and this dataset has no duplicates).

## 7. Protected File Integrity (after changes)

Re-hashed after the edits. All protected values are unchanged from the Phase B report Section 8.

- `risk/manager.py` `b2d6ec58…` unchanged
- `core/config.py` `e1691434…` unchanged
- `config/settings.json` `caa974c8…` unchanged
- `execution/broker.py` `702d88ef…` unchanged
- `strategies/*.py` (10 files) unchanged
- `data/final_holdout_ledger.json`, `data/final_holdout_report.json` unchanged
- `data/stage7_experiment_ledger.json`, `data/stage7_hypothesis_design.md`, `data/stage7_hypothesis_confirmation.md` unchanged
- `data/ohlcv_BTCUSDT_1h.csv` `9ca904fb…`, `data/ohlcv_BTCUSDT_1h.csv.meta.json` `15d98aef…` unchanged

Changed implementation file hashes (new baseline): `market_data/storage.py` `8fe9edcd…`, `analysis/structure.py` `fe08a422…`.

## 8. Remaining Defects / Ambiguities

None open for Phase B.1. Ambiguities documented in `data/stage8_phase_b_report.md` Section 7 remain as documentation notes (for example `MTFContext.price()` `or` fallback at 0.0). They are not defects and were not changed.

## 9. Next Recommended Task

Phase C: market analysis validation tests (per master brief). Do not start it without approval.
