# Stage 8 — Phase C.3 Scope

Date: 2026-12-27 | Mode: RESEARCH / ANALYSIS / VISUALIZATION ONLY (live, paper, ML, execution disabled)
Authorization: Phase C.3.0 recovery approved; Phase C.3.1 explicitly authorized and COMPLETE (R1.1 reproduction 2026-12-26; R1.2 temporal evidence remediation user-authorized 2026-12-27; R1.3 final acceptance review 2026-12-27 — C.3.1 COMPLETE, report `data/stage8_phase_c3_1_final_report.md`). Stage 8 Phase C.3.2 Batch 1 (Continuation Engine contract tests, production read-only) explicitly authorized and COMPLETE 2026-12-27. Batch 2 (Continuation Engine temporal contract tests, production read-only) COMPLETE 2026-12-27 — 4 temporal defects reproduced, report `data/stage8_phase_c3_2_temporal_reproduction.md`. **C.3.2-R1 (continuation temporal evidence remediation, user-authorized 2026-12-27, only `analysis/continuation.py`) COMPLETE** — 4 defects fixed, targeted 11 tests OK, report `data/stage8_phase_c3_2_r1_remediation.md`. **C.3.2 Batch 3 (pullback quality and AOI interaction contract tests, production read-only, user-authorized 2026-12-27) COMPLETE** — 5 methods added to `tests/test_stage8_continuation.py` (16 tests total), targeted 16 tests OK. **C.3.2 Batch 4 (score thresholds, R:R geometry/penalty, weakening, output consistency contract tests, production read-only, user-authorized 2026-12-27) COMPLETE** — 5 methods appended (21 tests total), targeted 21 tests OK; **C.3.2 Batch 5 (numerical safety and remaining fallback contracts, production read-only, user-authorized 2026-12-27) COMPLETE** — 5 methods appended (26 tests total), targeted 26 tests OK. **C.3.2 final acceptance / completion decision (user-authorized `lanjutkan` 2026-12-27, production and tests read-only) — C.3.2 COMPLETE**; final report `data/stage8_phase_c3_2_final_report.md`; targeted 26 tests OK, full suite 511 tests OK, protected 16/16 OK; contract frozen at `f146c5d0…15086`. **C.3.3 Batch 1 (Reversal Engine basic contract tests, production read-only, user-authorized 2026-12-27) COMPLETE** — C.3.3 coverage checklist persisted; `tests/test_stage8_reversal.py` created (5 deterministic methods, targeted 5 tests OK); input contract + temporal risk review recorded below; C.3.3 NOT marked COMPLETE. C.3.3 Batch 2, R1 and final acceptance subsequently authorized and COMPLETE. C.3.4 subsequently authorized and COMPLETE. C.3.5 Batch 1 subsequently authorized and complete. C.3.6–C.3.7 have not started.

## Execution plan

- C.3.0: Recovery — COMPLETE (`data/stage8_phase_c3_recovery.md`)
- C.3.1: Market State Engine — COMPLETE (batches 1–4; R1.1 reproduction; R1.2 temporal evidence remediation; R1.3 final acceptance COMPLETE — 25 tests OK, full suite 485 OK, protected 16/16 OK)
- C.3.2: Continuation Engine — Batch 1 COMPLETE 2026-12-27 (scope checklist + 5 contract tests OK; production read-only); Batch 2 COMPLETE 2026-12-27 (5 temporal/alignment tests added; 4 temporal defects reproduced; production read-only; report `data/stage8_phase_c3_2_temporal_reproduction.md`); R1 remediation COMPLETE 2026-12-27 (user-authorized `analysis/continuation.py` local temporal evidence filter; 4 defects fixed; targeted 11 tests OK; report `data/stage8_phase_c3_2_r1_remediation.md`); Batch 3 COMPLETE 2026-12-27 (pullback quality + AOI interaction; 5 new tests, 16 tests total OK; production read-only); Batch 4 COMPLETE 2026-12-27 (score thresholds 60/80, R:R geometry/penalty, weakening, output consistency; 5 new tests, 21 tests total OK; production read-only; C.3.2 NOT marked COMPLETE); Batch 5 COMPLETE 2026-12-27 (numerical safety + remaining fallback contracts; 5 new tests, 26 tests total OK; production read-only); final acceptance 2026-12-27 — **C.3.2 COMPLETE** (targeted 26 tests OK, full suite 511 tests OK, protected 16/16 OK; report `data/stage8_phase_c3_2_final_report.md`); C.3.3–C.3.7 NOT AUTHORIZED
- C.3.3: Reversal Engine — COMPLETE (Batches 1–2, R1 and final acceptance). Targeted 10 tests OK, full regression 521 tests OK. Report `data/stage8_phase_c3_3_final_report.md`.
- C.3.4: Transition Engine — COMPLETE (5 baseline and 3 evidence contract tests, full regression 529 OK).
- C.3.5: Hysteresis and temporal correctness — COMPLETE (Batches 1–3 and scoped acceptance; 539 full regression tests OK).
- C.3.6: Multi-timeframe integration — COMPLETE (6 integration tests, 545 full regression tests OK).
- C.3.7: Final regression and reporting — COMPLETE (144 targeted, 545 full, 16/16 protected, same-cutoff replay invariant).

## Baseline

- Full regression: 460 tests OK (Phase C.2 baseline).
- Recovery targeted regression: 190 tests OK.
- No existing Phase C.3 tests; production/protected files unchanged.

## Contract checklist (`analysis/state.py`)

Public interface:
- Constants: 11 state strings; `ALL_STATES`; `CONFIRM_BARS` (1h=2, LTF=3); `RECENT_BARS`;
  `COOLDOWN_BARS_H1=5`; `TREND_STATES={TREND_UP,TREND_DOWN}`; `DIRECTION` map.
- `StructureReport` → dataclass `StateReport` with `summary()`.
- `candidate_state(structure, timeframe)` — pure single-TF classification (no hysteresis);
  returns dict with `state`, `direction`, `reason`, `event_ids`, `since_ts`.
- `evaluate_state(context, structures, aois, primary="1h")` — hysteresis, cooldown,
  mandatory TRANSITION before trend flip, `bias` per timeframe.

C.3.1 batch 1 contracts (predefined, deterministic):
- Bullish trend: `trend={"trend":"UP","weakening":False,...}` → TREND_UP / "UP".
- Bearish trend: `trend={"trend":"DOWN","weakening":False,...}` → TREND_DOWN / "DOWN".
- Insufficient evidence: empty StructureReport (bars=0, last_ts=None) → UNCERTAIN / NEUTRAL;
  MIXED without weakening → UNCERTAIN.
- Empty input: `evaluate_state(None, {}, {})` → StateReport UNCERTAIN, prev UNCERTAIN.
- Determinism: repeated `candidate_state` on identical report/OHLCV → identical dict;
  state always in `ALL_STATES`.

Remaining state contracts — covered by batches 2–4 (kept as checklist):
- Event-driven precedence: STRUCTURAL_REVERSAL (CHoCH + matching sweep) >
  BREAKOUT_FAILURE > BREAKOUT (non-INVALIDATED) > POTENTIAL_REVERSAL (weakening + opposite sweep) >
  WEAKENING (MIXED) > PULLBACK > RANGE > UNCERTAIN.
- `PULLBACK` for UP/DOWN with `structure.pullback`; `RANGE` with `structure.range`.
- `_trend_result` supporting BOS/CHoCH event IDs and `since_ts` selection.
- `evaluate_state` hysteresis/cooldown (`confirm_bars`, hold previous state without
  structural event, `cooldown_applied`), direct trend-flip → TRANSITION blocking,
  `transition` payload (`detected/from/to/event`), `bias` per timeframe, `_prev_candidate`
  truncation semantics (N bars), `since_ts`/direction mapping when state overridden.
- `StateReport.summary()` fields and `since_utc` rendering.

## Test file

- `tests/test_stage8_state.py`:
  - Batch 1 (5 tests, `Stage8StateClassificationTests`): trend UP/DOWN, insufficient evidence, empty input, determinism.
  - Batch 2 (5 tests, `Stage8StatePrecedenceTests`): CHoCH+sweep → STRUCTURAL_REVERSAL / no-sweep / opposite-sweep;
    FAILED_BREAKOUT outranks BREAKOUT; INVALIDATED breakout excluded; POTENTIAL_REVERSAL outranks WEAKENING (MIXED);
    PULLBACK (UP/DOWN) and RANGE; `_trend_result` latest BOS/CHoCH event_id + since_ts, fallback to last_ts.
  - Batch 3 (5 tests, `Stage8StateHysteresisTests`): history-reconstructed prev candidate + hold cooldown (missing/short
    frames, non-trend change held at prev trend); direct flip with recent BOS/CHoCH (including exact 5-bar boundary)
    → TRANSITION `direct_trend_flip_blocked`, cooldown bypassed; flip without evidence (none / 1 ms stale BOS / sweep
    only) → TRANSITION `trend_flip_without_structural_event`; per-TF `bias` mapping + primary absent/empty bars;
    override direction/since_ts/supporting_event_ids for held trend, TRANSITION, held UNCERTAIN.
  - Batch 4 (5 tests, `Stage8StateContractTests`, ADDED 2026-12-26): `_prev_candidate` truncation/minimum-history per TF;
    event-window boundaries (H1/M15/M5/M1, inclusive lower bound, 1 ms outside/inside, ts vs confirmed_at_ts, window
    anchored to last_ts, 15m cooldown boundary, future-dated events); multi-event selection/ordering/INVALIDATED/CHoCH pairing;
    `StateReport.summary()` keys/sorted JSON/`since_utc`/display fallback; remaining precedence matrix.
    Initial run exposed 3 future-dated-evidence subtest failures; fixed with explicit user approval in `analysis/state.py`
    (`_recent_events` bounded `start_ts <= ts <= last_ts`; `_trend_result` filters `ts <= last_ts`).
    Re-run: 20 tests, **OK**; full suite 480 tests OK.
  - Total: 20 tests OK at batch 4; **25 tests OK after R1.1/R1.2**; **C.3.1 COMPLETE — final acceptance R1.3 (2026-12-27)**; report `data/stage8_phase_c3_1_final_report.md`.

## Actual hysteresis mechanism (verified Batch 3)

- NOT persistent runtime state: `_prev_candidate` reconstructs the previous candidate on every call from
  `context.frames[timeframe]` by dropping the last `CONFIRM_BARS[tf]` bars (1h=2; LTF=3), re-running
  `analyze_structure` + `candidate_state`. Missing frame or `len(df) <= confirm_bars + 1` → prev UNCERTAIN.
  No state is stored/carried between `evaluate_state` calls.
- Cooldown is bar-based, not a wall-clock timer: "structural evidence" window is
  `ts >= last_ts - bars * timeframe_ms(tf)` inclusive; for primary 1h `bars = COOLDOWN_BARS_H1 = 5`
  (verified exact boundary: 5 bars included, 5 bars + 1 ms excluded). For non-1h primary, `bars=None`
  → `RECENT_BARS[tf]` (15m/5m=5, 1m=6) is used for the same check.
- `cooldown_applied=True` is a single-step hold of `prev_state` when the candidate changed without recent
  structural evidence (BOS/CHoCH/BREAKOUT/FAILED_BREAKOUT); no cross-call flip counter exists in the code
  (docstring "flip dua kali dalam <= 5 candle" is approximated by this evidence window, not tracked per call).
- Structural evidence bypasses the hold (cooldown False) but a direct TREND_UP↔TREND_DOWN transition is still
  forced to TRANSITION (`direct_trend_flip_blocked`); without recent evidence it is TRANSITION
  (`trend_flip_without_structural_event`). LIQUIDITY_SWEEP does not count as structural evidence.
- Causality/consistency nuance: stale BOS/CHoCH still appears in `supporting_event_ids` and `since_ts`
  (latest all-time structural event via `_trend_result`) even when outside the cooldown evidence window.
  When final state is overridden (held/TRANSITION), `direction = DIRECTION[state]` but `since_ts` remains the
  current candidate's `since_ts` (e.g., held TREND_UP reports pullback ts).

## Naming note (documented, not renamed)

`analysis/state.py` exposes symbol constants `TREND_UP` = `"TRENDING_UP"` and
`TREND_DOWN` = `"TRENDING_DOWN"`. Tests use the actual implementation symbols and values;
no implementation symbol renamed.

## Batch 4 verified mechanics and future-dated-evidence fix (2026-12-26)

- `_prev_candidate` confirmed: rows are truncated with `df.iloc[:-bars].reset_index(drop=True)` (`bars = CONFIRM_BARS[tf]`);
  trailing bars are excluded from the analysis; `len(df) <= bars + 1` → fixed 2-key `UNCERTAIN/NEUTRAL`; `bars + 2`
  rows truncate to 2 rows and analyze (all 4 TFs).
- Event windows confirmed per TF: `start_ts = last_ts - window * timeframe_ms(tf)` (`window = RECENT_BARS[tf]`:
  1h=3, 15m=5, 5m=5, 1m=6); closed interval `start_ts <= ts <= last_ts` after the fix; eligibility uses `ts` (not
  `confirmed_at_ts`); a `+1 ms` shift of `last_ts` moves the boundary and excludes a boundary event.
- Multi-event selection confirmed: latest by `ts`; equal-`ts` tie keeps first in input list; INVALIDATED BREAKOUTs
  are filtered out; CHoCH pairing uses the latest CHoCH direction; `event_ids` = CHoCH id + in-window sweeps in
  input order.
- `StateReport.summary()` confirmed: ordered 12-key dict, deep-copied lists/dict, `since_utc` via `iso_utc`
  (`None` stays `None`), `display_timeframe` fallback to raw timeframe when not in `DISPLAY`.
- **Resolved defect (fixed with explicit user approval 2026-12-26):** previously `_recent_events` had no upper bound
  (`int(e["ts"]) >= start_ts` only) and `_trend_result` scanned all `BOS`/`CHoCH` without any time filter, so
  future-dated events relative to `structure.last_ts` could change an earlier valid as-of evaluation
  (future CHoCH + sweep → `STRUCTURAL_REVERSAL`; future BOS cited in `_trend_result` `event_ids`/`since_ts`;
  future BOS counted as recent structural evidence → `direct_trend_flip_blocked` instead of
  `trend_flip_without_structural_event`). Preserved failing regression first; then applied minimal fix:
  `_recent_events` filters `start_ts <= int(e["ts"]) <= last_ts`, `_trend_result` filters
  `e["event"] in ("BOS", "CHoCH") and int(e["ts"]) <= last_ts`. Production hash `2e7972a1…6887` →
  `82f8e360…d435`; pre-fix backup `data/backups/phase_c3_20261224/analysis_state.py.before_batch4_fix.bak`;
  new baseline `data/backups/phase_c3_20261224/analysis_state.py.sha256`.
- Re-run after fix: `tests.test_stage8_state` 20 tests OK; full suite 480 tests OK; protected hashes verified OK.
- Remaining candidate-precedence checklist items from the scope (lines 103–105) are covered in
  `test_remaining_candidate_precedence_matrix` and pass.

## R1.2 temporal evidence remediation (2026-12-27, user-authorized)

- Defect (reproduced in R1.1, `data/stage8_phase_c3_1_r1_reproduction.md`): eligibility ignored
  `confirmed_at_ts`/`confirmation_state` in `_recent_events`/`_trend_result`/CHoCH+sweep/breakout/
  `evaluate_state.structural_recent`; events confirmed after `structure.last_ts` counted as confirmed
  evidence, `PENDING` breakouts classified/bypassed hysteresis as `BREAKOUT`, and historical prefixes
  gained later-resolved CONFIRMED evidence.
- Minimal production fix (only `analysis/state.py`): `_confirmed_evidence(event, cutoff)` (`PENDING` never
  confirmed; `INVALIDATED` valid only for `FAILED_BREAKOUT`; `confirmed_at_ts` absent or `<= cutoff`);
  `_recent_events(..., confirmed_only=True)` and `_trend_result` use confirmed evidence at
  `cutoff = structure.last_ts`; `candidate_state` selects the latest confirmed non-INVALIDATED breakout,
  else keeps a `PENDING` breakout as annotation only; `evaluate_state` uses confirmed-only structural
  evidence and a `pending_breakout` guard (PENDING-only BREAKOUT held at `prev_state`,
  `cooldown_applied=True`).
- Tests: 2 old-contract subtests intentionally revised in `tests/test_stage8_state.py`
  (confirmed-after-`last_ts` excluded despite `ts` in window; confirmed BREAKOUT beats newer PENDING);
  retained R1.1 `Stage8StateConfirmationTemporalTests` (5) and future-dated `ts <= last_ts` fix.
  Targeted 25 tests OK; full suite 485 tests OK; protected hashes 16/16 OK.
- Files: `analysis/state.py` `82f8e360…d435` → `2af70573…ac93` (backup `analysis_state.py.r1_2.bak`;
  baseline `analysis_state.py.sha256` refreshed); `tests/test_stage8_state.py` `12021fd0…b035` →
  `b75a1186…fea0` (backup `test_stage8_state.py.r1_2.bak`); report
  `data/stage8_phase_c3_1_r1_2_remediation.md`; this scope and `data/development_state.md` updated.
- Remaining documented limitations (not fixed in R1.2): cutoff is `structure.last_ts` (last bar open
  timestamp; no end-of-bar offset); `_trend_result` may cite stale all-time confirmed BOS/CHoCH;
  no cross-call cooldown counter; held/TRANSITION states keep candidate `since_ts` and candidate `bias`.

## R1.3 final acceptance (2026-12-27)

- Verdict **C.3.1 COMPLETE** — all mandatory acceptance criteria satisfied; no blocking temporal defect
  remains. Report `data/stage8_phase_c3_1_final_report.md`.
- Verified: temporal contract (cutoff `structure.last_ts`, inclusive boundary, missing-timestamp handling,
  PENDING annotation only, FAILED_BREAKOUT eligibility, INVALIDATED exclusion, `pending_breakout` guard not
  an independent hysteresis bypass); 5 R1.1 regression methods intact/passing; 2 revised legacy subtests
  causally justified; no weakened/deleted/skipped tests; hashes match recorded 25-test / 485-test results
  (no rerun); protected hashes 16/16 OK. `analysis_state.py.sha256` is a mutable current-baseline manifest
  (prior batch-4 content `82f8e360…d435` refreshed in R1.2; disclosed, not rewritten in R1.3); three
  implementation versions verified (`2e7972a1…6887` / `82f8e360…d435` / `2af70573…ac93`).
- Remaining non-blocking review items (C.3.5/C.3.6): end-of-bar availability convention (`last_ts` vs
  `last_ts + step`); stale `_trend_result` citation; held-state `since_ts`/`bias`; cross-call cooldown counter.

## C.3.2 Continuation Engine scope checklist (Batch 1, 2026-12-27)

Read-only contract inspection: `analysis/continuation.py` (`8a8191c8…6c72`). Consumes the **emitted**
`StateReport` (`state`, `direction`, `bias` per TF), per-TF `StructureReport` (events, pullback, bias,
ATR, last_price, swings, last_ts) and `AOIReport` per TF; it does not call `candidate_state`.
Direction: `state.direction` UP/DOWN wins; else `structures["1h"].bias` BULLISH/BEARISH; else fixed
`NO CONTINUATION` dict (`direction=None`, `score=0`, `components={}`).

Implemented behavior vs future Stage 9 requirements:
- Bullish/bearish continuation — IMPLEMENTED: weighted score 0–100, thresholds ≥80
  `POTENTIAL BULLISH/BEARISH CONTINUATION` (available), ≥60 `CONTINUATION WATCH` (available),
  else `NO CONTINUATION` (unavailable). Heuristic only; never emits BUY/SELL.
  Stage 9: validated setup pipeline integration (not present).
- Trend alignment — IMPLEMENTED: `htf_alignment` 30 when `state.state` is matching
  `TREND_UP`/`TREND_DOWN`/`PULLBACK`; 18 when `state.direction` matches but state is not a full
  trend; 0 otherwise; −15 (floor 0) when M15 emitted bias is opposite and both H1/M15 structures exist.
  Stage 9: cross-TF trend-strength calibration not present.
- Pullback quality — IMPLEMENTED: scans 15m then 5m; matching-bias pullback gives 15 (15m) or 10 (5m);
  opposite-bias pullback adds a reason against only. No depth/retracement scoring beyond presence.
  Stage 9: quantitative pullback quality (depth/volume/time) not present.
- Structural confirmation — IMPLEMENTED: M5 CHoCH matching bias → 15; else M5 BOS matching → 8
  (window `bars=8` via `structure.recent_events`).
- AOI interaction — IMPLEMENTED: nearest matching-bias 15m AOI (fallback 5m) via `AOIReport.nearest`;
  inside zone → 15; within 0.75×15m ATR → 8; else 0. No AOI lifecycle/reaction-bar scoring.
- Weakening and failed continuation — IMPLEMENTED only via M5 events: matching `FAILED_BREAKOUT`
  zeroes `breakout_retest` and adds a reason against (no separate weakening-state check on
  `state.state`). Stage 9: explicit weakening degradation model not present.
- Invalidation — IMPLEMENTED in R:R plan only: entry zone lower (UP) / upper (DOWN), fallback last
  15m swing low/high; missing both → `invalidation_price=None`, `rr.valid=False`; target = opposite-bias
  15m AOI edge (lower for UP, upper for DOWN), else `price ± 2×risk`; `rr < 1.5` → −10 score
  (`RR_PENALTY_THRESHOLD`). No invalidation of the continuation thesis itself.
- Insufficient/conflicting evidence — IMPLEMENTED: low component score → `NO CONTINUATION`;
  opposite M15 bias penalty; opposite pullback/AOI/BOS/CHoCH events contribute 0; absent direction →
  short-circuit. Stage 9: explicit conflict-resolution output beyond `reasons_against` not present.
- Temporal evidence eligibility — PARTIAL / deferred (unresolved cross-engine review item):
  `analysis/structure.py::recent_events` filters only `ts >= last_ts - window` with **no upper bound
  and no `confirmed_at_ts`/`confirmation_state` eligibility predicate**; continuation's breakout check
  excludes only `confirmation_state == "INVALIDATED"`, so a `PENDING` breakout would count, and
  `FAILED_BREAKOUT` has no confirmation check. Batch 1 fixtures use only CONFIRMED events with
  `confirmed_at_ts <= last_ts` and do not assume pending evidence qualifies. Not silently fixed
  (production read-only); deferred to C.3.5/C.3.6 cross-engine temporal remediation with approval.
  Reproduced in Batch 2 below.
- Determinism — IMPLEMENTED: pure function of inputs; repeated calls return identical dicts.

Batch 1 tests: `tests/test_stage8_continuation.py` — 5 deterministic methods (max), no skips/
expectedFailure: `test_valid_bullish_continuation`, `test_valid_bearish_continuation`,
`test_insufficient_continuation_evidence`, `test_conflicting_or_absent_trend_context`,
`test_empty_or_insufficient_market_data`. Targeted run: 5 tests OK. Production files unchanged
(continuation/state/structure/aoi hashes match pre-change manifest); protected hashes 16/16 OK.
Limitations: temporal eligibility gap above; `recent_events` window is `ts`-only; R:R plan is a
level plan without invalidation of the thesis.
Next incomplete batch: C.3.2 Batch 3 (NOT AUTHORIZED).

## C.3.2 Batch 2 (2026-12-27, production read-only — temporal reproduction)

Report: `data/stage8_phase_c3_2_temporal_reproduction.md`.

- Added `Stage8ContinuationTemporalTests` (5 methods, 14 subtests) to `tests/test_stage8_continuation.py`;
  docstring header updated to Batch 1–2. File hash `3b78b090…d51b` → `e9ea7ef6…86c2`; pre-edit backup
  `data/backups/phase_c3_20261224/test_stage8_continuation.py.c32_b2.bak`. Production read-only
  (`analysis/continuation.py` `8a8191c8…6c72`, `state.py` `2af70573…ac93`, `structure.py` `fe08a422…3dd2`,
  `aoi.py` `33917fb7…c62a` unchanged; verified against `c32_b2_pre_change.sha256`; protected 16/16 OK).
- Targeted run only: `.venv/bin/python -m unittest tests.test_stage8_continuation -v` → `Ran 10 tests in
  0.002s`, `FAILED (failures=4)`; Batch 1 5 tests OK; alignment method OK (4/4 subtests); 4 temporal methods
  fail (1 subtest each, defect reproduction, production not modified):
  - `test_future_dated_m5_events_do_not_score_continuation`: M5 BOS/CHoCH/BREAKOUT at `ts = T0 + M5_MS`
    scored → expected 37 `NO CONTINUATION`, actual 70 `CONTINUATION WATCH` (`available=True`).
  - `test_confirmation_after_cutoff_is_not_continuation_evidence`: pre-cutoff events with
    `confirmed_at_ts = T0 + M5_MS` counted → expected 37, actual 70 `CONTINUATION WATCH`.
  - `test_pending_breakout_is_not_confirmed_continuation_evidence`: `PENDING` BOS/CHoCH/BREAKOUT counted →
    expected 37, actual 70 `CONTINUATION WATCH`.
  - `test_failed_breakout_requires_confirmation_at_cutoff`: FAILED_BREAKOUT with `INVALIDATED` and
    `confirmed_at_ts = T0 + M5_MS` cancels an eligible breakout → expected 47 (`breakout_retest=10`),
    actual 37 (`breakout_retest=0`).
- Passing controls: legacy event at exact `ts == last_ts` (70 WATCH); `confirmed_at_ts == last_ts` inclusive
  (70 WATCH); INVALIDATED BREAKOUT excluded + confirmed BREAKOUT counts (47); confirmed FAILED_BREAKOUT at
  exact cutoff cancels breakout (37); emitted-state alignment/bias scope 4/4 (emitted direction wins over
  opposite H1 bias; `PULLBACK` = full 30; non-trend matching direction = 18; M15-bias −15 penalty scoped to
  M15 structure + `state.bias["15m"]`).
- Root cause: shared `analysis/structure.py::recent_events` filters only `ts >= start_ts` (no upper bound
  `ts <= last_ts`, no `confirmation_state`/`confirmed_at_ts` eligibility); continuation momentum/confirmation
  checks accept any in-window BOS/CHoCH; breakout check excludes only `INVALIDATED` (PENDING and future-confirmed
  count); FAILED_BREAKOUT has no confirmation check. Proposed minimal remediation (confirmed-evidence predicate
  at cutoff `m5.last_ts`, consistent with C.3.1-R1.2; either opt-in as-of mode on `recent_events` or
  continuation-local filter) is documented in the report and NOT implemented — deferred to C.3.5/C.3.6 with
  explicit approval; a global `recent_events` change affects warnings/reversal/transition/opportunity.
- Additional observation (non-blocking): when a confirmed FAILED_BREAKOUT zeroes `breakout_retest`, the reason
  `"M5 breakout/retest searah"` remains in `reasons_for` (pinned by control subtest); cutoff anchor remains bar-open
  `last_ts` (no close offset). No full regression run (Batch 2 restriction); no dataset/protected/backup changes.

## C.3.2-R1 (2026-12-27, user-authorized continuation temporal evidence remediation)

Report: `data/stage8_phase_c3_2_r1_remediation.md`.

- Scope: only `analysis/continuation.py` production change (local filter; shared
  `analysis/structure.py::recent_events` and `analysis/state.py` untouched; no private state helper import).
- Added `_confirmed_evidence(event, cutoff)` (mirrors accepted C.3.1-R1.2 state contract: `PENDING` never
  eligible; non-`CONFIRMED` valid only for `INVALIDATED` + `FAILED_BREAKOUT`; legacy metadata eligible;
  `confirmed_at_ts` absent or `<= cutoff`) and `_recent_confirmed(structure, types, *, bars=8)` wrapping
  `recent_events` with `ts <= last_ts` upper bound and eligibility at `cutoff = m5.last_ts` (inclusive).
- Applied in `analyze_continuation` to momentum (`BOS`), structure confirmation (`CHoCH`/`BOS`),
  breakout/retest (`BREAKOUT`/`RETEST`), failed breakout (`FAILED_BREAKOUT`). Weights, thresholds, RR,
  reasons ordering, output contract, state alignment unchanged.
- 4 reproduced defects fixed: future-dated events 70→37; future-confirmed events 70→37; PENDING events
  70→37; future-confirmed FAILED_BREAKOUT cancellation 37→47. Controls preserved (legacy/inclusive
  boundaries, INVALIDATED breakout exclusion, confirmed FAILED_BREAKOUT at cutoff cancels, alignment 4/4,
  Batch 1 5/5).
- Tests: all 10 existing continuation methods preserved; 1 new method
  `test_retest_temporal_eligibility_boundaries` (2 subtests: future-confirmed RETEST excluded; legacy RETEST
  at exact `last_ts` eligible). Targeted `.venv/bin/python -m unittest tests.test_stage8_continuation -v`
  → `Ran 11 tests in 0.001s`, **OK**. Full regression NOT run (restriction).
- Files: `analysis/continuation.py` `8a8191c8…6c72` → `f146c5d01acecf44c5e5d11d9eb61eae0f97adf2092ae702a0243ae8b8215086`
  (backup `analysis_continuation.py.c32_r1.bak`); `tests/test_stage8_continuation.py` `e9ea7ef6…86c2` →
  `be57f8b3…8b50b` (backup `test_stage8_continuation.py.c32_r1.bak`); manifest `c32_r1_pre_change.sha256`;
  report `stage8_phase_c3_2_r1_remediation.md`; this scope and `data/development_state.md` updated.
  Reference hashes verified: state `2af70573…ac93`, structure `fe08a422…3dd2`, aoi `33917fb7…c62a`;
  protected 16/16 OK.
- Remaining limitations: cutoff anchor bar-open `last_ts` vs completed candle deferred to C.3.5; shared
  `recent_events` unchanged (warnings/reversal/transition/opportunity still lack as-of eligibility);
  reason `"M5 breakout/retest searah"` retained in `reasons_for` when FAILED_BREAKOUT zeroes score.
- C.3.2 NOT marked COMPLETE; next incomplete batch C.3.2 Batch 3 READY but NOT AUTHORIZED.

## C.3.2 Batch 3 (2026-12-27, production read-only — pullback quality and AOI interaction)

Scope: pullback quality and AOI interaction/eligibility contract tests only; production read-only.

- Added `Stage8ContinuationPullbackAOITests` (5 methods) to `tests/test_stage8_continuation.py`; docstring
  header updated to Batch 1–3. All 11 pre-existing continuation methods preserved (Batch 1 5 + Batch 2/R1 6),
  including R1 temporal remediation and the `"M5 breakout/retest searah"` reasons_for review item.
  File `be57f8b3…8b50b` → `f62f287d56a3e350fa346ff15abbf5a08ddece28d3b7e2f44895f35dd7c5bfe3` (16 tests;
  pre-edit backup `data/backups/phase_c3_20261224/test_stage8_continuation.py.c32_b3.bak`).
- Targeted run only: `.venv/bin/python -m unittest tests.test_stage8_continuation -v` → `Ran 16 tests in
  0.001s`, **OK** (11 prior + 5 new; no skips/expectedFailure/weakened assertions; no full regression run).
- Production read-only verified against `data/backups/phase_c3_20261224/c32_b3_pre_change.sha256`:
  continuation `f146c5d0…15086`, state `2af70573…ac93`, structure `fe08a422…3dd2`, aoi `33917fb7…c62a`;
  protected hashes 16/16 OK.
- Validated pullback contracts (methods `test_bullish_pullback_quality`,
  `test_bearish_pullback_quality`, `test_weak_absent_and_conflicting_pullback`):
  - Scan order is 15m then 5m; matching-direction (`bias_word`) pullback awards 15.0 (15m) or 10.0 (5m,
    only when 15m has no pullback) and `break`s (15m precedence); reason
    `"{display} pullback {retracement_pct}% searah"`.
  - Absent pullback → 0.0, no pullback reason. Opposing-direction pullback → 0.0 and reason
    `"pullback {display} berlawanan"`, then the scan continues (a matching 5m pullback can still add 10.0
    while the opposing 15m reason remains).
  - Directional symmetry verified (bullish/bearish identical components/scores/reason structure) and
    bullish 15m pullback at producer boundaries `PULLBACK_LOW`=23.6% / `PULLBACK_HIGH`=78.6% scores 15.0.
  - `retracement_pct` is rendered only; continuation performs no range check, weak/excessive classification,
    weakening, or depth scoring. Values outside the producer range (5.0%, 95.0%) still score 15.0 (test
    documents that the range is enforced by `analysis/structure.py`, not the continuation engine).
  - Score contributions: 15m +15.0 (score 45 with htf 30), 5m +10.0 (score 40 with htf 30); both remain
    `NO CONTINUATION` (available False) with `"skor di bawah ambang kontinuasi"`.
- Validated AOI contracts (methods `test_aoi_interaction_and_proximity`,
  `test_aoi_eligibility_and_timeframe_attribution`):
  - Proximity only: `_nearest_zone` uses `AOIReport.nearest(price, bias, max_distance_atr=2.5)`;
    inside zone (distance 0) → 15.0 with `"harga berada di dalam AOI {type} ({display})"`; otherwise
    positive 15m structure ATR and distance ≤ 0.75×ATR (inclusive boundary 7.5 → 8.0; 7.6 → 0.0) → 8.0 with
    `"harga dekat AOI {type} ({display})"`; else 0. Missing/zero 15m structure ATR disables near scoring
    (8.0 unreachable) while inside still scores 15.0.
  - Eligibility: `INVALIDATED` zones excluded via `active()`; opposing-bias zones excluded from the
    continuation side; wrong-side zones (`BULLISH` lower > price / `BEARISH` upper < price) excluded.
    Nearest eligible zone wins; equal-distance ties follow list order (verified both orders); overlapping
    zones resolve by `nearest` distance/order, not confluence.
  - Timeframe attribution: 15m zone selected first; 5m fallback only when 15m returns `None`. A selected
    15m zone beyond 0.75×structure ATR still blocks 5m fallback (yields 0). 5m fallback scores proximity
    but never supplies the R:R entry zone (R:R entry uses 15m AOI only).
  - ATR rules: near threshold uses 15m **structure** ATR, not `AOIReport.atr` (verified with structure ATR
    5.0 vs AOI ATR 10.0); distance cap 2.5× uses `AOIReport.atr`; `AOIReport.atr <= 0` skips the distance
    cap entirely (far zone can be selected but still scores 0 proximity).
  - Proximity is NOT price-reaction confirmation, entry confirmation, confluence, or continuation validity
    (inside-zone score 45 remains `NO CONTINUATION`, unavailable). R:R plan values observed as side effects:
    invalidation from selected 15m entry zone lower (UP) / upper (DOWN), target fallback `price ± 2×risk`,
    RR 2.0 in fixtures; no 15m swings present.
- Unsupported capabilities documented (not implemented, no invented classifications):
  pullback depth/weak/excessive quality, volume/time quality, pullback weakening/invalidation in
  continuation; AOI lifecycle/reaction-bar scoring, AOI confluence or multi-TF conflict, AOI-based entry
  timeout/confirmation, thesis invalidation, and detailed threshold (60/80) / weakening / R:R geometry
  coverage beyond the fixtures above.
- Reviewed score contributions: `pullback_quality` 15.0/10.0/0.0; `aoi_reaction` 15.0/8.0/0.0; `htf_alignment`
  30.0 in fixtures; boundary behavior at 0.75×15m structure ATR inclusive and producer pullback
  boundaries 23.6%/78.6% inclusive; no score reaches 60 except when combined with other components (not in
  these fixtures).
- Unsupported/review item preserved: breakout reason `"M5 breakout/retest searah"` remains in `reasons_for`
  when `FAILED_BREAKOUT` zeroes breakout score (not touched here; deferred to C.3.5/C.3.6).
- Changed files: `tests/test_stage8_continuation.py`, `data/stage8_phase_c3_scope.md`,
  `data/development_state.md`. No production, protected, dataset, manifest, or backup changes (backups
  `*.c32_b3.bak` preserved). No defects or blockers reproduced.
- Next batch: **C.3.2 Batch 4** — remaining continuation contracts (score thresholds 60/80,
  weakening/failed continuation, R:R geometry and `<1.5` penalty, reasons/output consistency) — authorized
  2026-12-27 and COMPLETE (see next section).

## C.3.2 Batch 4 (2026-12-27, production read-only — thresholds, R:R geometry/penalty, weakening, output consistency)

Scope: remaining continuation contract tests (score thresholds 60/80, weakening/failed continuation, R:R
geometry and `<1.5` penalty, reasons/output consistency) only; production read-only (user-authorized 2026-12-27).

- Appended `Stage8ContinuationThresholdRRTests` (5 methods) at EOF of `tests/test_stage8_continuation.py`;
  docstring header updated to Batch 1–4. All 16 pre-existing continuation methods preserved (Batch 1 5 +
  Batch 2/R1 6 + Batch 3 5); helper `_structure` gained additive optional `swings` parameter
  (`list[Swing] | None`, default `[]`) and imports added `WEAKENING` + `Swing`. File
  `f62f287d…bfe3` → `647b7eee77aa443cb6a6450e0efcd00aaf288b7d10c993cee713479cbcdcf78f` (3059 lines, 21 tests;
  pre-edit backup `data/backups/phase_c3_20261224/test_stage8_continuation.py.c32_b4.bak` = `f62f287d…bfe3`).
- Targeted run only: `.venv/bin/python -m unittest tests.test_stage8_continuation -v` → `Ran 21 tests in
  0.002s`, **OK** (16 prior + 5 new; no skips/expectedFailure/weakened assertions; no full regression run).
- Production read-only verified against `data/backups/phase_c3_20261224/c32_b4_pre_change.sha256`:
  continuation `f146c5d0…15086`, state `2af70573…ac93`, structure `fe08a422…3dd2`, aoi `33917fb7…c62a`,
  stage8 `6ea8f9a7…c9c1`; protected hashes 16/16 OK.
- Validated threshold contracts (`test_score_threshold_boundaries_60_80`):
  - Thresholds are applied after the R:R penalty: raw 83 (no penalty) → 83 `POTENTIAL BULLISH CONTINUATION`
    (available); raw 78 → `CONTINUATION WATCH`; raw 60 → exactly `CONTINUATION WATCH` (available); raw 55 →
    `NO CONTINUATION` + `"skor di bawah ambang kontinuasi"` (unavailable).
  - Penalized labels: raw 83 with rr 1.40 → 73 `CONTINUATION WATCH`; raw 90 with rr 1.40 → 80
    `POTENTIAL BULLISH CONTINUATION`; raw 70 with rr 0.25 → 60 `CONTINUATION WATCH`; raw 68 with rr 0.15 →
    58 `NO CONTINUATION`; zero-component score with rr 0.15 clamps at 0 (no negative score).
  - Penalty reason `"R:R {rr:.2f} < 1.5"` precedes the below-threshold reason in `reasons_against`, while
    non-penalized rr adds `"R:R {rr:.2f}"` to `reasons_for`; components rounded to 1 decimal.
- Validated R:R geometry (`test_rr_geometry_entry_zone_and_target_selection`,
  `test_rr_geometry_swing_and_2r_target_fallbacks`):
  - 15m entry zone from `nearest(price=100, bias, max_distance_atr=2.5)`: bullish demand 99..101 →
    invalidation lower 99, target = lower edge of opposite supply 104..105 → 104; risk 1, reward 4, rr 4.0.
    Bearish supply 99..101 → invalidation upper 101, target = upper edge of opposite demand 95..96 → 96;
    risk 1, reward 4, rr 4.0. Positive reason `"R:R 4.00"`.
  - Side constraints exclude mismatched zones (bullish entry zone above price, opposite zone below price) →
    `aoi_reaction` 0.0, score 45 `NO CONTINUATION`, invalid plan `{entry_area: 100.0,
    invalidation_price: None, targets: [], risk: None, reward: None, rr: None, valid: False}`. 5m AOI
    proximity scores 8.0 (score 38, 5m reason) but never feeds R:R entry → invalid plan.
  - Entry zone boundary at price: bullish demand 100..101 → invalidation 100.0, risk 0.0, reward 3.0,
    target [103.0], rr None, valid False; bearish supply 99..100 mirrors (risk 0.0, reward 4.0, target
    [96.0], rr None, valid False). No R:R reason/penalty and no target fallback when risk is zero.
  - m15 swing fallback uses the swing with highest `index`, not price extremum: bullish LOW index 12
    (98.0) wins over LOW index 3 (90.0) and HIGH index 20 (97.0) → target fixed 2R = 104.0, rr 2.0; bearish
    HIGH index 15 (101.5) wins over HIGH index 7 (104.0) and LOW index 20 (90.0) → target 97.0, rr 2.0.
  - Missing invalidation (no entry zone, no swings) keeps opposite target [103.0] but returns
    invalidation None, risk/reward/rr None, valid False, score 30. No opposite target → fixed 2R target
    `price ± 2×risk` (risk 3 → target 106.0 UP / 94.0 DOWN, reward 6, rr 2.0) with reasons including
    `"R:R 2.00"`.
- Validated penalty boundary (`test_rr_penalty_is_strictly_less_than_1_5`):
  - rr exactly 1.5 (demand lower 98, resistance lower 103 → risk 2, reward 3) → no penalty, positive reason
    `"R:R 1.50"`, score 38.
  - rr 1.49 (resistance lower 102.98 → reward 2.98, risk 2) → score 28 (−10), `reasons_for` omits R:R,
    `reasons_against` = `["R:R 1.49 < 1.5", "skor di bawah ambang kontinuasi"]`.
  - rr None (no AOI/swings) and zero-risk invalid plan (risk 0.0, rr None, valid False) add no R:R reason
    and no penalty (scores 30 and 45 respectively).
- Validated weakening/failed breakout/output consistency (`test_weakening_failed_breakout_and_output_consistency`):
  - `WEAKENING` with matching direction → `htf_alignment` 18.0 + `"H1 bias selaras (belum tren penuh)"`
    vs 30.0 (`"H1 struktur naik selaras"`) for `TREND_UP`/`PULLBACK`; opposite M15 bias −15 → 3.0 with
    `"M15 berlawanan arah dengan H1"` first in `reasons_against`; `WEAKENING` with neutral direction → 0.0 +
    `"H1 tidak selaras dengan arah kontinuasi"` (direction falls back to H1 bias BULLISH).
  - Matching M5 `FAILED_BREAKOUT` zeroes `breakout_retest` (10 → 0) and appends `"M5 failed breakout searah"`;
    when a matching BREAKOUT exists (or FAILED_BREAKOUT is `INVALIDATED`), `"M5 breakout/retest searah"`
    remains in `reasons_for` despite score 0 (pinned non-blocking review item); opposite-direction or
    `PENDING` FAILED_BREAKOUT is ignored (breakout_retest 10.0, score 40).
  - Output shape verified: top-level keys exactly `available, direction, label, score, components,
    reasons_for, reasons_against, rr, entry_area, invalidation_price, targets`; components keys = `set(WEIGHTS)`;
    `rr` keys exactly `entry_area, invalidation_price, targets, risk, reward, rr, valid`; reason ordering
    (for: H1 → breakout/retest; against: M15 opposite bias → opposing pullback → failed breakout → R:R
    penalty → below threshold); top-level `entry_area`/`invalidation_price`/`targets` mirror `rr`;
    repeated call returns identical dict.
- Unsupported capabilities documented (not implemented, no invented classifications): thesis invalidation
  beyond R:R plan levels, standalone WEAKENING degradation model (only M5 FAILED_BREAKOUT + HTF 18
  alignment), ATR/volatility-adjusted risk sizing, multi-target/R-multiple scaling, and penalty magnitudes
  other than fixed −10 at strict `< 1.5`.
- Changed files: `tests/test_stage8_continuation.py`, `data/stage8_phase_c3_scope.md`,
  `data/development_state.md`. No production, protected, dataset, manifest, or backup changes (backups
  `*.c32_b4.bak` preserved). No defects or blockers reproduced.
- Next incomplete batch: **C.3.2 Batch 5** (numerical safety and remaining fallback contracts) — authorized
  2026-12-27 and COMPLETE (see next section).

## C.3.2 Batch 5 (2026-12-27, production read-only — numerical safety and remaining fallback contracts)

Scope: numerical safety and remaining fallback contracts only (user-authorized 2026-12-27); production
read-only. Batch 4 contracts (R:R geometry, score thresholds, weakening) not repeated.

- Appended `Stage8ContinuationNumericalSafetyTests` (5 methods) at EOF of `tests/test_stage8_continuation.py`;
  docstring header updated to Batch 1–5; `import math` added. All 21 pre-existing continuation methods
  preserved (Batch 1 5 + Batch 2/R1 6 + Batch 3 5 + Batch 4 5). File
  `647b7eee77aa443cb6a6450e0efcd00aaf288b7d10c993cee713479cbcdcf78f` →
  `b263e25e0b091e21131bb1fc4b21e74f21d64c7bb6f7d877ef9f6c572c93c8ef` (3568 lines, 26 tests; pre-edit backup
  `data/backups/phase_c3_20261224/test_stage8_continuation.py.c32_b5.bak` = `647b7eee…cf78f`).
- Targeted run only: `.venv/bin/python -m unittest tests.test_stage8_continuation -v` → `Ran 26 tests in
  0.004s`, **OK** (21 prior + 5 new; no skips/expectedFailure/weakened assertions; no full regression run).
- Production read-only verified against `data/backups/phase_c3_20261224/c32_b5_pre_change.sha256`:
  continuation `f146c5d0…15086`, state `2af70573…ac93`, structure `fe08a422…3dd2`, aoi `33917fb7…c62a`,
  stage8 `6ea8f9a7…c9c1`; protected hashes 16/16 OK.
- Validated price/last_ts fallbacks (`test_price_and_last_ts_fallback_contracts`):
  - `last_price` precedence `1m > 5m > 15m > 1h`: 1m=120 wins over 15m=110/1h=100 → entry 120.0,
    invalidation 118.0, target [124.0], `aoi_reaction` 15.0, score 45, full rr dict (risk 2.0, reward 4.0,
    rr 2.0), reasons `["H1 struktur naik selaras", "harga berada di dalam AOI DEMAND (M15)", "R:R 2.00"]`.
  - `None` last_price skipped per timeframe: 1m/5m None → 15m=110 used → entry 110.0, invalidation 108.0,
    target [114.0], rr 2.0; `None` on every timeframe → price 0.0, entry_area 0.0, invalid plan.
  - `m5.last_ts = None` truncates all M5 event evidence (BOS/CHoCH/BREAKOUT ignored regardless of event ts):
    momentum falls back to m5 bias (0.0 NEUTRAL → score 30; 7.0 BULLISH → score 37); no event reasons.
- Validated zero-risk plans via swing fallback (`test_zero_risk_distance_via_swing_fallback`):
  - Bullish m15 swing LOW at price 100 (no entry zone) → invalidation 100.0, risk 0.0, reward 3.0
    (target [103.0] from opposite AOI), rr None, valid False, score 30; no R:R reason/penalty
    (below-threshold reason only).
  - Bearish m15 swing HIGH at price 100 (no AOIs) → invalidation 100.0, target [100.0] (`price - 2×0`),
    risk 0.0, reward 0.0, rr None, valid False, score 30, `reasons_for` = `["H1 struktur turun selaras"]`.
- Validated zero/missing structure ATR on the 5m AOI fallback path (`test_zero_structure_atr_with_5m_aoi_fallback`):
  - 15m structure missing or `atr=0.0`: 5m demand inside price (99..101) still scores `aoi_reaction` 15.0
    (score 45, reason `"harga berada di dalam AOI DEMAND (M5)"`); 5m demand nearby (92..94) scores 0.0
    (score 30; near scoring requires `_atr(15m) > 0`; only H1 reason retained).
  - 5m AOI never feeds R:R entry in either case: invalid plan `{entry_area: 100.0, invalidation_price: None,
    targets: [], risk: None, reward: None, rr: None, valid: False}`.
- Validated non-finite numeric inputs reachable through dataclass contracts
  (`test_non_finite_numeric_inputs_follow_ieee_comparisons`; engine has no finiteness guard — behavior pinned,
  not endorsement):
  - NaN 15m structure ATR: near zone 92..94 → `aoi_reaction` 0.0, score 30 (NaN comparisons False), no
    proximity reason; inside zone 99..101 → `aoi_reaction` 15.0, score 45; R:R uses AOI edges (invalidation
    92.0, target [116.0], rr 2.0).
  - Inf 15m structure ATR: near zone 92..94 → `aoi_reaction` 8.0, score 38, `"harga dekat AOI DEMAND (M15)"`,
    `"R:R 2.00"`, invalidation 92.0, target [116.0].
  - NaN `AOIReport.atr`: `self.atr > 0` is False → 2.5× distance cap skipped, far zone 50..55 selected
    (invalidation 50.0, target [200.0], rr 2.0) while `aoi_reaction` 0.0 (score 30).
  - NaN 15m `last_price`: `nearest` comparisons all False → no zone, entry_area NaN, invalidation None,
    targets [], valid False, direction still BULLISH, score 30, `NO CONTINUATION`, available False;
    repeated call compared by score/components equality + `math.isnan` (dict `==` fails because NaN != NaN).
- Validated missing invalidation with only wrong-kind swings
  (`test_missing_invalidation_when_only_wrong_kind_swings_exist`):
  - Bullish with only m15 swing HIGH 105.0 → invalidation None; opposite AOI target retained [103.0];
    risk/reward/rr None, valid False, score 30.
  - Bearish with only m15 swing LOW 95.0 → invalidation None; target [96.0]; risk/reward/rr None,
    valid False, score 30.
- Unsupported capabilities documented (not implemented, no invented guards): finiteness/NaN validation in
  dataclasses or engine, ATR fallback between timeframes beyond the 15m structure field, 5m AOI entry zones
  in R:R planning, target fallback when risk is zero (fixed 2R fallback only when targets are empty), and
  invalidation from opposite-kind swings.
- Changed files: `tests/test_stage8_continuation.py`, `data/stage8_phase_c3_scope.md`,
  `data/development_state.md`. No production, protected, dataset, manifest, or backup changes (backups
  `*.c32_b5.bak` preserved). No defects or blockers reproduced.
- Next incomplete batch: **none** — C.3.2 COMPLETE via final acceptance 2026-12-27 (see next section);
  C.3.3–C.3.7 NOT AUTHORIZED.

## C.3.2 Final acceptance (2026-12-27, production and tests read-only — completion decision)

Authorization: C.3.2 final acceptance / completion decision (user-authorized `lanjutkan` 2026-12-27);
production `analysis/*` and tests read-only; docs, backups, and acceptance evidence only. Report:
`data/stage8_phase_c3_2_final_report.md` (**Verdict: C.3.2 COMPLETE**).

- Pre-change integrity: manifest `data/backups/phase_c3_20261224/c32_final_pre_change.sha256` (9 entries)
  all OK before acceptance edits; pre-edit doc backups created:
  `stage8_phase_c3_scope.md.c32_final.bak` (`0f767140…019a`),
  `development_state.md.c32_final.bak` (`ce900348…0638`),
  `development_roadmap.md.c32_final.bak` (`a536a197…c3fe`). All prior batch backups/manifests preserved.
- Production read-only verified unchanged: continuation `f146c5d0…15086`, state `2af70573…ac93`,
  structure `fe08a422…3dd2`, aoi `33917fb7…c62a`, stage8 `6ea8f9a7…c9c1`; tests unchanged
  (`tests/test_stage8_continuation.py` `b263e25e…c8ef`, 26 tests); protected hashes 16/16 OK.
- Targeted: `.venv/bin/python -m unittest tests.test_stage8_continuation -v` → `Ran 26 tests in 0.004s`, **OK**.
- Full suite (first inclusion of the continuation test module):
  `.venv/bin/python -m unittest discover -s tests -t .` → `Ran 511 tests in 15.170s`, **OK**
  (0 failures/errors/expected failures; 485 recorded R1.2 baseline + 26 new continuation tests = 511, so no
  other suite counts changed; prior module baselines unchanged: state 25, aoi 70, structure 61, analysis 13,
  mtf_sync 46, storage 11).
- Acceptance criteria satisfied: all implemented scope contracts covered by deterministic tests; as-of
  temporal contract accepted and remediated (C.3.2-R1); targeted 26/26 OK; full suite 511 OK; production
  changes limited to the authorized C.3.2-R1 remediation; protected 16/16 OK; docs consistent.
- Remaining non-blocking review items carried in the final report (end-of-bar availability convention,
  shared `structure.recent_events` ts-only eligibility, presentation-only "M5 breakout/retest searah"
  reason, legacy event eligibility, no finiteness validation, no 5m AOI entry zones / ATR cross-TF fallback,
  no thesis invalidation, no standalone WEAKENING model, no realized 5m OHLCV fixture).
- Changed files: `data/stage8_phase_c3_2_final_report.md` (new), `data/stage8_phase_c3_scope.md`,
  `data/development_state.md`, `data/development_roadmap.md`. No production, test, protected, dataset,
  manifest, or backup changes (new acceptance manifest/backups only).
- **C.3.2 COMPLETE** — contract frozen at `f146c5d0…15086`. C.3.3 (Reversal Engine) NOT STARTED /
  NOT AUTHORIZED; C.3.4–C.3.7 NOT AUTHORIZED.

## C.3.3 Batch 1 — Reversal Engine validation scope checklist and results (2026-12-27)

Authorization: C.3.3 Batch 1 explicitly authorized 2026-12-27 (production `analysis/reversal.py` read-only;
max 5 new deterministic test methods in new `tests/test_stage8_reversal.py`; targeted run only).
Pre-change integrity: manifest `data/backups/phase_c3_20261224/c33_b1_pre_change.sha256` (8 entries) all OK;
pre-edit doc backups `stage8_phase_c3_scope.md.c33_b1.bak` (`06e2fa7f…764e`) and
`development_state.md.c33_b1.bak` (`02d394e0…2e56`). Baseline: full suite 511 OK, continuation 26 OK, state 25 OK,
protected 16/16 OK.

### Implemented contracts (verified against `analysis/reversal.py`)

- **Bullish/bearish reversal**: direction is always opposite the dominant trend (`against_trend` = `"UP"`/`"DOWN"`,
  `direction` = `"DOWN"`/`"UP"`).
- **Tiers / labels**: `TIER_NONE=0` `NO REVERSAL`; `TIER_EARLY=1` `EARLY WARNING`; `TIER_POTENTIAL=2`
  `POTENTIAL REVERSAL`; `TIER_STRUCTURAL=3` `STRUCTURAL REVERSAL`; `TIER_HTF=4` `HTF REVERSAL CONFIRMED`.
  `available = tier >= TIER_EARLY`; `htf_confirmed = tier == TIER_HTF`;
  `transition_required = tier >= TIER_STRUCTURAL`.
- **Local structural reversal (`STRUCTURAL`)**: requires H1 `CHoCH` (reverse) + (`LIQUIDITY_SWEEP` reverse or
  `FAILED_BREAKOUT` trend), tier 3.
- **HTF confirmation (`HTF_REVERSAL_LABEL`)**: requires H1 `CHoCH` reverse + opposite `BOS` reverse, tier 4.
- **Early warning / potential reversal**: LTF-only evidence (`ltf_only`) or no H1 structural evidence caps at
  `EARLY WARNING` (label gets ` (LTF only)` when only LTF momentum/rejection fired);
  `POTENTIAL` requires score >= 35 with weakening or failed breakout and no CHoCH+BOS.
- **Trend weakening**: H1 `trend["weakening"]` boolean (`trend_weakening` 15 pts).
- **Structural evidence (H1, `recent_events`, bars=12)**: `FAILED_BREAKOUT` (trend direction), `LIQUIDITY_SWEEP`
  (reverse), `CHoCH` (reverse), `BOS` (reverse); LTF momentum = 15m/5m `BOS`/`CHoCH` reverse; rejection =
  5m/1m `LIQUIDITY_SWEEP`/`CHoCH`/`FAILED_BREAKOUT` reverse (no reason string).
- **AOI interaction**: `aois["1h"].nearest(price, reverse_word, max_distance_atr=1.0)` when `price > 0`;
  contributes `htf_aoi` 15 pts and `HTF_AOI` evidence.
- **Weights (sum 100)**: `htf_aoi` 15, `trend_weakening` 15, `failed_breakout` 15, `liquidity_sweep` 15,
  `choch` 15, `opposite_bos` 15, `momentum_shift` 5, `rejection` 5; `score = round(sum(weights of True))`.
  No-score case appends `"bukti reversal belum memenuhi ambang minimum"`; missing CHoCH appends
  `"belum ada CHoCH H1 berlawanan tren"`.
- **Confirmation**: `confirmation_level` = last H1 event in `("BOS","CHoCH","LIQUIDITY_SWEEP")` reverse
  direction with `level` (fallback last `HIGH` swing if reverse DOWN / `LOW` swing if reverse UP); requires
  `h1.last_price is not None`.
- **Invalidation**: `invalidation_price` = last swing of kind `LOW` (reverse DOWN) or `HIGH` (reverse UP); else None.
- **Temporal eligibility**: NOT implemented in reversal — it inherits shared `structure.recent_events` ts-only
  window (see risks). No `confirmed_at_ts`/`confirmation_state` gating, no upper `ts <= last_ts` bound.
- **Missing/conflicting timeframe context**: `_htf_trend` resolution order = emitted `state.state` TREND_UP/DOWN
  → `structures["1h"].trend["trend"]` UP/DOWN → `state.prev_state` trend state; else `_empty(...)` returns
  `available=False`, `direction=None`, all checklist empty. Explicit `UNCERTAIN`/non-trend `state.state` does
  not itself block reversal if H1 structure or `prev_state` gives a trend.
- **Determinism/output consistency**: pure function of inputs; fixed key set; ordered `reasons_for` in
  checklist order; `evidence` list in checklist order; repeated calls identical.

### Unsupported capabilities / future Stage 9 requirements (not implemented, not tested as present)

- No entry/execution signal semantics; reversal evidence is not an entry signal; LTF reversal never invalidates
  HTF trend.
- No independent temporal/as-of eligibility (uses shared `recent_events` lower-bound-only window).
- No `INVALIDATED`/`PENDING`/`confirmed_at_ts`/`FAILED_BREAKOUT` eligibility predicate; no upper timestamp bound.
- No finiteness/NaN guards; no cross-timeframe reversal confluence aggregation; no thesis invalidation model;
  no standalone trend-weakening state beyond H1 `trend["weakening"]`; no scoring/threshold changes.

### Input contract and temporal risk review (Batch 1, recorded — not remediated)

Consumes: per-TF `StructureReport` (`1h` trend/events/swings/last_price/last_ts; `15m`/`5m`/`1m` events for
momentum/rejection; `1m`→`5m`→`15m`→`1h` `last_price` precedence), `aois["1h"]` via `nearest`, and emitted
`StateReport` only via `state.state` and `state.prev_state` (**not** `state.direction`, **not** `state.bias`,
no `candidate_state`, no Continuation output).

Potential temporal risks recorded (deferred; full temporal reproduction NOT performed in Batch 1):
- Future occurrence timestamps: `recent_events` has only lower bound (`ts >= last_ts - window`); future `ts`
  events would score.
- Future confirmation timestamps: no `confirmed_at_ts <= cutoff` check.
- `PENDING` events: treated as evidence (no confirmation-state filter).
- `INVALIDATED` events: treated as evidence; no `FAILED_BREAKOUT` eligibility exception.
- `FAILED_BREAKOUT` evidence: no confirmation predicate.
- Stale structural evidence: `_confirmation_level` scans all H1 events with no window/as-of filter; `recent_events`
  bars=12 window itself not anchored to upper timestamp.
- Explicit neutral/uncertain Market State: `UNCERTAIN` falls through to H1 structure trend or `prev_state`
  trend, so state neutrality does not suppress reversal scoring.

### Batch 1 tests and results (`tests/test_stage8_reversal.py`, class `Stage8ReversalContractTests`, 5 methods)

1. `test_valid_bullish_reversal` — TREND_DOWN + all 8 checklist items → score 100, tier 4, `HTF REVERSAL CONFIRMED`,
   `direction="UP"`, `against_trend="DOWN"`, `available=True`, `htf_confirmed=True`, `transition_required=True`,
   evidence ordering, confirmation 101.0, invalidation 104.0, determinism.
2. `test_valid_bearish_reversal` — mirror in TREND_UP → score 100, tier 4, `direction="DOWN"`, confirmation 98.0,
   invalidation 92.0, determinism.
3. `test_insufficient_reversal_evidence` (4 subtests) — no evidence → score 0 `NO REVERSAL` unavailable;
   H1 AOI+weakening only → 30 `EARLY WARNING`; LTF-only m15 BOS → 5 `EARLY WARNING (LTF only)`, `ltf_only=True`,
   `transition_required=False`; m15 CHoCH ignored when trend same.
4. `test_conflicting_or_absent_trend_context` (3 subtests) — uncertain/uncertain + MIXED H1 → exact `_empty` dict;
   emitted TREND_UP overrides weaker h1 DOWN (score 45, tier 4, direction DOWN, `confirmation_level=98.0`);
   UNCERTAIN with `prev_state=TREND_DOWN` → `against_trend="DOWN"`, direction UP, score 0.
5. `test_empty_or_insufficient_market_data` (2 subtests) — empty `{}`/`{}` → exact `_empty` dict + determinism;
   zero-bar h1 with emitted TREND_UP → score 0 `NO REVERSAL`, direction DOWN, all checklist False, no evidence.

- Targeted run (only allowed command): `.venv/bin/python -m unittest tests.test_stage8_reversal -v` →
  `Ran 5 tests in 0.002s`, **OK**. No expectedFailure/skips/weakened assertions. No full regression run.
- File hashes: new `tests/test_stage8_reversal.py` `e245014316537595c555325ea5c7e509431778df8f26cadd245bd0146e9cc157`.
- Production read-only verified against `c33_b1_pre_change.sha256`: reversal `d8907818…e297`, state
  `2af70573…ac93`, structure `fe08a422…3dd2`, aoi `33917fb7…c62a`, continuation `f146c5d0…15086`,
  stage8 `6ea8f9a7…c9c1` all unchanged; protected hashes 16/16 OK.
- Changed files: `tests/test_stage8_reversal.py` (new), `data/stage8_phase_c3_scope.md`, `data/development_state.md`.
  No production, protected, dataset, manifest, or prior-backup changes (new `c33_b1` manifest/backups only).
- No defects or blockers reproduced. **C.3.3 NOT marked COMPLETE**; next incomplete batch:
  **C.3.3 Batch 2 — NOT AUTHORIZED** (do not start without explicit authorization; C.3.4–C.3.7 NOT AUTHORIZED).

## C.3.3 Batch 2 — Reversal Engine temporal reproduction (2026-12-27)

Codex resumed Batch 2 after TRAE stopped. The existing Batch 2 backups and all nine
pre-change checksums matched before editing. Production scope was read-only.

Five deterministic methods were added in `Stage8ReversalTemporalTests`. The as-of
contract under test applies each report's own `last_ts` to event and confirmation
availability. Cutoff equality and legacy events without confirmation metadata
remain eligible. `PENDING` is ineligible, and `INVALIDATED` is eligible only for a
`FAILED_BREAKOUT` whose outcome was available by the cutoff.

| Case | Expected | Observed |
| --- | --- | --- |
| H1 future BOS alongside eligible CHoCH | Score 15, level 102, only CHoCH cited | Score 30, level 110, both cited |
| H1 CHoCH confirmed after cutoff | Score 0, no level or evidence | Score 15, level 108, CHoCH cited |
| H1 pending CHoCH or invalidated BOS | Score 0, no level or evidence | Each gave score 15, level 108 and was cited |
| H1 invalidated FAILED_BREAKOUT confirmed after cutoff | Score 0, no evidence | Score 15 and failed breakout cited |
| M15 future BOS, M5 late-confirmed BOS, M1 pending sweep | Score 0, no evidence | Each gave score 5 and was cited |

Targeted run `.venv/bin/python -B -m unittest tests.test_stage8_reversal -v` ran 10 methods.
All five Batch 1 methods and the new positive-control method passed. Four temporal
methods reproduced eight failing cases, with no errors. The positive controls
covered exact occurrence and confirmation boundaries, legacy metadata, and an
invalidated FAILED_BREAKOUT resolved at the cutoff. Full regression remains 511
passing at C.3.2 final acceptance and was not rerun during reproduction.

All six production files match `c33_b2_pre_change.sha256`. All 16 files listed in
`protected_hashes.sha256` match. The three existing Batch 2 backups were reused.
The test module now hashes to
`bb6cf0741269ace39953b94ee1830c028f33afd3f538bf3cb9cfa319bc4f216e`.

Batch 2 reproduction is complete. C.3.3 acceptance remains open. The next task
is a reversal-local fix covering both event scoring and H1 confirmation-level
selection, followed by targeted then full regression. The lower freshness bound
for confirmation levels, swing timestamp eligibility, and completed-candle
availability remain outside this reproduction result.

## C.3.3-R1 — Reversal temporal remediation (2026-12-27)

The authorized production change was limited to `analysis/reversal.py`. One
eligibility predicate now filters H1, M15, M5 and M1 scoring evidence and the
H1 structural events used for `confirmation_level`. It requires occurrence
and, when present, confirmation on or before each report's own `last_ts`.
Missing confirmation metadata follows the legacy policy. Pending events and
invalidated normal events are excluded, and a resolved invalidated
`FAILED_BREAKOUT` remains eligible.

The existing scoring window, weights and tiers are preserved. The structural
confirmation-level scan still permits older eligible events. Swing fallback
and invalidation geometry retain their prior semantics. Completed-candle
availability and swing timestamp eligibility remain separate review items.

- Targeted `.venv/bin/python -B -m unittest tests.test_stage8_reversal -v`:
  10 methods OK (0.005s), including all eight previously failing assertions.
- Full `.venv/bin/python -B -m unittest discover -s tests -t .`:
  521 tests OK (9.554s). The increase from 511 is the 10-test reversal module.
- The reversal test file still matches its Batch 2 SHA-256
  `bb6cf0741269ace39953b94ee1830c028f33afd3f538bf3cb9cfa319bc4f216e`.
- The reversal production SHA-256 moved from `d8907818…e297` to
  `8cd8d773c2adda0770572bdc6ada771e41bcd3469acb0deaa2fab50e8c12dd3a`.
  Pre-change copies and checksums are in the Batch R1 backups and
  `data/backups/phase_c3_20261224/c33_r1_pre_change.sha256`. The other five
  Stage 8 sources from the Batch 2 manifest and all 16 protected hashes matched.

R1 is complete. Final acceptance is complete and documented in `data/stage8_phase_c3_3_final_report.md`.

## C.3.4 — Transition Engine acceptance (2026-12-27)

The Transition Engine describes the emitted `StateReport`. It reports an
unchanged state as `NONE`, honors an explicit transition annotation from the
State Engine, and otherwise derives the transition name from the emitted state
pair. A detected transition reports `PENDING` until qualifying H1 evidence is
available. The engine annotates the state without changing the State Engine's
hysteresis, legal sequencing or cooldown.

Five baseline contract methods passed before remediation. Three additional
methods reproduced eight failing cases: M1 could incorrectly confirm or block
an H1 close crossing (including when H1 close was missing), unavailable H1
CHoCH could complete a sweep pair, and a future H1 BOS could supply a false
confirmation level. The fix uses H1 close exclusively for the strict crossing
test and requires eligible H1 sweep, CHoCH and BOS events to have occurred and,
when present, been confirmed by H1 `last_ts`. Pending and invalidated H1 events
are excluded for those event types. Exact cutoff equality remains eligible.
Closed-candle timestamp convention, evidence pairing policy and cross-engine
hysteresis and temporal integration belong to subsequent reviews.

- Targeted `.venv/bin/python -B -m unittest tests.test_stage8_transition -v`:
  8 tests OK (0.003s), including all eight previously failing assertions.
- Full `.venv/bin/python -B -m unittest discover -s tests -t .`:
  529 tests OK (9.869s), up from 521 with the 8 new transition tests.
- Production change: `analysis/transition.py`
  `63301d7cbc95efdf665dbde3ff80ebd59d1518a98bca4090414b91d78f0267e5`.
  New test file: `tests/test_stage8_transition.py`
  `cfe104b377ff1c3f956bfe0bb905f924801f5d6d46eb8cca870aa9c838027f92`.
  Pre-change copies and SHA-256 manifest are under
  `data/backups/phase_c3_20261224/` (suffix `.c34.bak`,
  manifest `c34_pre_change.sha256`). Protected checksums matched 16/16.
- C.3.4 is complete. Next phase: C.3.5 Hysteresis and temporal correctness.

## C.3.5 Batch 1 — As-of warnings and opportunity scoring (2026-12-27)

The shared `recent_events` lower-bound window let future-dated, late-confirmed,
pending, and invalidated events suppress weak-confirmation warnings, trigger
H1 late-entry warnings, or contribute LTF structure and momentum points.
A future-dated pending breakout could also trigger an annotation. Four methods
in `tests/test_stage8_temporal.py` reproduced 13 failing cases.

Warnings and Opportunity now use the opt-in `recent_events_as_of` helper in
`analysis/structure.py`. The existing window sizes and inclusive lower bound
still apply. Occurrence and confirmation are capped at the report's `last_ts`
under the current engine contract. Pending breakouts can produce a warning
only once their occurrence is available. Other callers keep their existing
behavior through the original `recent_events` API. State, continuation,
reversal and transition implementations retain their prior hashes.

- Targeted `.venv/bin/python -B -m unittest tests.test_stage8_temporal tests.test_stage8_state -q`:
  29 tests OK (0.107s), comprising 4 new temporal and 25 existing state tests.
- Full `.venv/bin/python -B -m unittest discover -s tests -t .`:
  533 tests OK (9.547s). All 16 protected checksums matched.
- Production files: `analysis/structure.py` (opt-in query only, `7c6887c0…b0f32`),
  `analysis/warnings.py` (`8ef4d9e7…86ed`) and `analysis/opportunity.py` (`9ec8d633…fcc8`).
  Backups and manifest: `data/backups/phase_c3_20261224/`, suffix `.c35_b1.bak`
  and `c35_b1_pre_change.sha256`.

### Open C.3.5 temporal and hysteresis contracts

A synthetic 49-bar H1 run reproduced the close-boundary mismatch. The final
retained H1 bar opened at 1704247200000. Its BOS was confirmed at 1704250800000,
exactly equal to the MTF as-of cutoff and to H1's closed-through timestamp.
`candidate_state` omitted that BOS because its report-level confirmation cutoff
was the earlier bar-open timestamp. In the next batch, distinguish the last
retained bar's open (event-window anchor) from closed-through availability
(confirmation cap, bounded by the analysis cutoff). Verify exact close,
pre-close, future-prefix, and missing-frame cases before changing the
accepted state and downstream engine contracts. Do not add a timeframe step to
an arbitrary synthetic report timestamp as a substitute for a real closed frame.

The current State Engine compares the present candidate with one historical
prefix reconstructed N bars back. It does not check the intermediate
candidates for N consecutive agreement or track flip history across calls.
Review those separately from the availability fix. The existing positive
hysteresis and cooldown contracts remain green. C.3.5 acceptance remains open.

## C.3.5 Batch 2 — Closed-candle evidence and consecutive hysteresis (2026-12-27)

Explicit as-of structure reports now carry `closed_through_ms` from the last
retained candle. The Stage 8 pipeline passes the MTF cutoff and historical
hysteresis replays supply an as-of cutoff for the prefix. Structure analysis
excludes any candle still open at that cutoff. The shared evidence rule uses
the last retained bar open for event occurrence and lookback, and that bar's
close for confirmation availability. A later global as-of does not widen a
timeframe beyond its last retained candle. Legacy reports with no explicit
closed-through metadata keep the existing `last_ts` confirmation boundary.
Pending is separate annotation; a resolved invalidated FAILED_BREAKOUT remains
eligible under the existing rule.

State, Continuation, Reversal, Transition, Warnings and Opportunity use the
same confirmation predicate, directly or through the existing opt-in recent
query. Event windows, scoring weights and transition tier rules are unchanged.
The synthetic H1 pipeline now accepts the realized BOS at its closing
timestamp and excludes it immediately before close. Regression controls
cover legacy reports, later confirmation, future occurrence, a stale
timeframe's close cap and an empty closed frame.

For a non-direct state change without a qualifying recent structural event,
the State Engine now requires matching state and direction across the latest
N consecutive closed bars before releasing the hold. It reconstructs each
intervening candidate from its own prefix. Missing or interrupted sequences
hold the prior state. Existing PENDING-breakout and direct-trend-flip guards
still apply. This does not introduce persistent state or count repeated flips
over a rolling five-candle window. That policy and final C.3.5 acceptance are
the next review items.

- Targeted: 122 tests across temporal, state, continuation, reversal,
  transition and MTF sync passed (2.488s).
- Full: `.venv/bin/python -B -m unittest discover -s tests -t .` passed
  536 tests (9.585s). All 16 protected checksums matched.
- Production files: `analysis/structure.py`, `analysis/stage8.py`,
  `analysis/state.py`, `analysis/continuation.py`, `analysis/reversal.py`
  and `analysis/transition.py`. Three methods added to
  `tests/test_stage8_temporal.py`; prior tests retained.
- Pre-change copies and hashes are in `data/backups/phase_c3_20261224/`
  (suffix `.c35_b2.bak`, manifest `c35_b2_pre_change.sha256`).

## C.3.5 Batch 3 — Rolling H1 cooldown and final acceptance (2026-12-27)

The old H1 gate could accept a second qualified state change when a
five-candle-old event was still inside its evidence window, regardless of
whether that event was newer than the first change. The B3 gate reconstructs
qualified H1 states from bounded closed prefixes and blocks a second change
at an elapsed distance of five H1 bars or less. A new eligible structural
event releases the rolling hold only if its availability time is strictly
later than the first change. Pending, late-confirmed, and previously used
evidence cannot release it. A direct opposing trend proposal still goes
through TRANSITION. The held report carries the reconstructed state's
direction and marks the cooldown.

The implementation is deterministic from the supplied frame, with no
persistent or cross-session counter. Historical replay uses matching
consecutive state and direction, or newly available structural evidence,
and reapplies the rolling guard during reconstruction. The first qualified
historical state seeds the replay without counting as a flip. History gaps
reset reconstruction. Reports without explicit closed-through metadata use
the previous behavior.

- Targeted temporal, State Engine and MTF sync: 81 tests OK (2.503s).
  Three new test methods cover the 5/6-bar boundary, stale/late/pending
  evidence, new evidence and the mandatory direct-flip transition.
- Full `.venv/bin/python -B -m unittest discover -s tests -t .`:
  539 tests OK (9.782s). Protected checksums matched 16/16.
- Production change limited to `analysis/state.py`
  (`5a58cb76d128039bd0f5ae78dd60645ed529bae742cb884b53d69b2560446ff4`).
  Test file `tests/test_stage8_temporal.py` now at
  `f54504b032fdeb193680f8e7b082401d53a69d71f25b8e1f447ac4d7f29b041b`.
  Pre-change copies and checksums are in `data/backups/phase_c3_20261224/`
  (suffix `.c35_b3.bak`, manifest `c35_b3_pre_change.sha256`).

C.3.5 is complete for the temporal and hysteresis contracts. C.3.6
multi-timeframe integration is next, including end-to-end propagation and
conflict behavior. Live trading, paper trading, ML and execution remain disabled.

## C.3.6 — Multi-timeframe integration acceptance (2026-12-27)

Five failing cases reproduced before remediation: a proposed H1 transition
could not confirm while the State Engine still emitted TRANSITION; a direct
H1/M5 conflict was missed without a directional M15 bias; a lower-timeframe
continuation could supply direction without H1; a contrary reversal could
override H1 without a confirmed transition; and an otherwise high-scoring
opportunity could still show CONTINUATION despite a flagged conflict.

- Transition evaluates the State Engine's explicit proposed destination for H1
  evidence when the emitted state is TRANSITION. The visible `to_state`
  continues to show the emitted state. Confirmation remains subject to the
  H1 sweep/CHoCH pair or H1 close rule and the existing as-of cutoff.
- Opportunity starts with emitted H1 direction, retaining the previous trend
  as context during TRANSITION. Continuation fallback requires a matching H1
  directional structure report. Reversal direction must agree with that
  context or have a matching confirmed H1 transition. A held reversal has an
  explicit reason. A mismatched continuation cannot label the chosen setup.
- Warnings compare emitted H1 direction with M15 and M5 independently and
  preserve the M15/M5 divergence warning. M1 stays outside the hard conflict
  check. Conflicted opportunity status is capped at WAIT or REVERSAL WATCH
  as appropriate, with the reason exported. The score remains available
  for diagnostics and NO_TRADE or INVALIDATED retains precedence.
- A synthetic run through the complete pipeline with M1 alone exports PARTIAL
  and NO_TRADE. A controlled cross-timeframe fixture verifies that Warning and
  Opportunity agree in the canonical snapshot and that high scores only
  reach CONTINUATION when aligned.

Targeted integration, analysis, MTF sync, transition and temporal tests:
83 passed (2.772s). Full `.venv/bin/python -B -m unittest discover -s tests -t .`:
545 passed (9.912s). Protected checksums matched 16/16.

Production changes were limited to `analysis/transition.py` (`cbd488c7…4200`),
`analysis/warnings.py` (`73f416b8…342f`) and `analysis/opportunity.py`
(`10583e1f…3ff5`). The six new methods are in
`tests/test_stage8_mtf_integration.py`. Backups and pre-change manifest are in
`data/backups/phase_c3_20261224/` (suffix `.c36.bak`, manifest
`c36_pre_change.sha256`). C.3.6 scoped acceptance is complete.
C.3.7 final Phase C.3 regression and acceptance is next.

## C.3.7 — Final Phase C.3 acceptance (2026-12-27)

C.3.1 through C.3.6 were verified together. The targeted suite passed 144 tests
and the full suite passed 545 tests without failures, errors, skips or expected
failures. The four-timeframe replay at a fixed cutoff returned identical
snapshots after appending future candles. Protected checksums matched 16/16.
Production and tests remained read-only throughout this acceptance.
See `data/stage8_phase_c3_final_report.md`. Phase C.3 is complete; Stage 8
Phase D Forward collector validation is next.

## Remaining C.3.1 contracts

- None open. C.3.1 is COMPLETE (R1.3 final acceptance 2026-12-27); the pilot/gate for Stage 8 Phase C.3
  continues at C.3.2 (Batch 1 COMPLETE 2026-12-27; Batch 2 COMPLETE 2026-12-27; R1 remediation COMPLETE
  2026-12-27 — 4 temporal defects fixed in continuation; Batch 3 COMPLETE 2026-12-27 — pullback/AOI
  contract tests, targeted 16 tests OK; Batch 4 COMPLETE 2026-12-27 — thresholds/R:R geometry/penalty,
  weakening, output consistency, targeted 21 tests OK; Batch 5 COMPLETE 2026-12-27 — numerical safety and
  remaining fallback contracts, targeted 26 tests OK; final acceptance COMPLETE 2026-12-27 — C.3.2
  COMPLETE, targeted 26 tests OK, full suite 511 OK). C.3.3 Batch 1 COMPLETE 2026-12-27 (scope checklist,
  input/temporal review, 5 basic contract tests OK, production read-only; C.3.3 NOT COMPLETE).
- C.3.3 final contract acceptance and C.3.4 Transition Engine are complete. C.3.5 is the next open phase.
