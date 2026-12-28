# Stage 8 — Phase C.3.2 Batch 2: Continuation Engine Temporal Defect Reproduction

Date: 2026-12-27 | Mode: RESEARCH / ANALYSIS / VISUALIZATION ONLY (live, paper, ML, execution disabled)
Scope: reproduction and characterization only; production read-only (`analysis/continuation.py`,
`analysis/state.py`, `analysis/structure.py`, `analysis/aoi.py` unchanged). C.3.2 acceptance remains pending.

## 1. Contract semantics (from `analysis/structure.py`, `analysis/state.py`, `analysis/continuation.py`)

- **Occurrence `ts`** (`_base_event`): detecting bar open timestamp; **not** candle close/information-availability.
- **Confirmation `confirmed_at_ts`**: BOS/CHoCH `timestamp[i] + timeframe_ms(tf)`; BREAKOUT starts `PENDING`
  (`confirmed_at=None`), becomes `CONFIRMED` on retest/window completion, or `INVALIDATED` with a separate
  `FAILED_BREAKOUT` event (`confirmed_at_ts = failed_ts + step`); RETEST `confirmed_at_ts = ts + step`.
- **`StructureReport.last_ts`**: final included bar open timestamp (not close/availability).
- **As-of evidence contract (established for the state engine in C.3.1-R1.2,
  `analysis/state.py::_confirmed_evidence(event, cutoff)`):** `PENDING` is never confirmed evidence;
  `confirmation_state` non-None and != `CONFIRMED` is valid only for `INVALIDATED` + `FAILED_BREAKOUT`;
  `confirmed_at_ts` absent (legacy) or `<= cutoff`, with `cutoff = structure.last_ts`.
- **Continuation evidence window**: `analysis/continuation.py` uses
  `structure.recent_events(m5, "5m", types, bars=8)` → `start_ts = last_ts - 8 * M5_MS`, and the shared helper
  filters only `e["event"] in types and int(e["ts"]) >= start_ts` — **no upper bound `ts <= last_ts` and no
  `confirmed_at_ts`/`confirmation_state` eligibility**. Breakout check excludes only
  `confirmation_state == "INVALIDATED"`, so a `PENDING` or future-confirmed BREAKOUT counts; momentum and
  structure-confirmation checks accept any BOS/CHoCH/CHoCH in window; `FAILED_BREAKOUT` has no confirmation check.
- **Exact boundary**: `confirmed_at_ts == last_ts` is eligible (`<= cutoff`); event `ts == last_ts` is eligible
  (inclusive lower/upper window). Legacy events lacking confirmation metadata are eligible by the legacy rule
  (pinned by the boundary control subtests).

## 2. Regression tests added (max 5 methods, only test file changed)

`tests/test_stage8_continuation.py`, class `Stage8ContinuationTemporalTests` (+5 methods, 14 subtests; file hash
`3b78b09096f3571ce5ff9730112bbdf5020f9371d5a0fcbe34e3bc620712d51b` →
`e9ea7ef69a264d5a08460b9c2a6b0d80ee5102c602ea2b4b61318f8f8dd586c2`; pre-edit backup
`data/backups/phase_c3_20261224/test_stage8_continuation.py.c32_b2.bak` = `3b78b090…d51b`).

| Test | Result | Meaning |
|---|---|---|
| `test_future_dated_m5_events_do_not_score_continuation` | **FAIL** (1/2 subtests; legacy `ts == last_ts` control passes) | Defect reproduced |
| `test_confirmation_after_cutoff_is_not_continuation_evidence` | **FAIL** (1/2; exact-cutoff confirmation control passes) | Defect reproduced |
| `test_pending_breakout_is_not_confirmed_continuation_evidence` | **FAIL** (1/2; INVALIDATED exclusion + confirmed breakout control passes) | Defect reproduced |
| `test_failed_breakout_requires_confirmation_at_cutoff` | **FAIL** (1/2; confirmed-at-cutoff cancel control passes) | Defect reproduced |
| `test_emitted_state_alignment_and_bias_scope` | PASS (4/4 subtests) | Emitted-state alignment + M15 bias-penalty scope verified |

Targeted run only: `.venv/bin/python -m unittest tests.test_stage8_continuation -v` → `Ran 10 tests in 0.002s`,
`FAILED (failures=4)`; all 5 Batch 1 tests pass. No expectedFailure/skip/weakened assertions; failing tests preserved.

## 3. Exact reproduction (expected → actual)

All fixtures use `T0 = START_MS + 100 * H1_MS`; `h1 = StructureReport("1h", bias="BULLISH")`,
`state = StateReport(state=TREND_UP, direction="UP", bias={"15m": "UP", "5m": "UP"})`,
`m5 = StructureReport("5m", bias="BULLISH", last_ts=T0)` with controlled events; `{}` AOIs.
RR is `None`/invalid in all cases (no invalidation anchor), so no R:R penalty applies.

1. **Future-dated M5 events score continuation** (`test_future_dated_m5_events_do_not_score_continuation`)
   - Events: BOS, CHoCH, BREAKOUT BULLISH, `ts = T0 + M5_MS`, CONFIRMED, `confirmed_at_ts = T0 + 2*M5_MS`.
   - Expected (events after `last_ts` not eligible): momentum falls back to `m5.bias` 7, structure 0,
     breakout 0 → `score=37`, `NO CONTINUATION`, `available=False`,
     `reasons_for=["H1 struktur naik selaras"]`, `reasons_against=["skor di bawah ambang kontinuasi"]`.
   - Actual: `components={htf_alignment:30, pullback_quality:0, aoi_reaction:0, momentum:15,
     structure_confirmation:15, breakout_retest:10}` → `score=70`, `CONTINUATION WATCH`, `available=True`,
     `reasons_for` = `["H1 struktur naik selaras", "M5 BOS searah (momentum bertahan)",
     "M5 CHoCH searah (konfirmasi struktur lokal)", "M5 breakout/retest searah"]`, `reasons_against=[]`.
   - Control ("legacy events at exact last_ts remain eligible"): same events at `ts = T0` without confirmation
     metadata → 70 `CONTINUATION WATCH` (expected and actual) — PASS.

2. **Pre-cutoff occurrence confirmed after cutoff counted as confirmed evidence**
   (`test_confirmation_after_cutoff_is_not_continuation_evidence`)
   - Events: BOS/CHoCH `ts = T0 - 2*M5_MS`, BREAKOUT `ts = T0 - 3*M5_MS`, CONFIRMED,
     `confirmed_at_ts = T0 + M5_MS`.
   - Expected: `score=37`, `NO CONTINUATION`, `available=False` (same components as case 1 expected).
   - Actual: `score=70`, `CONTINUATION WATCH`, `available=True`, same components/reasons as case 1 actual.
   - Control ("confirmation at exact cutoff last_ts is eligible"): same events with `confirmed_at_ts = T0` →
     70 `CONTINUATION WATCH`, `reasons_against=[]` (expected and actual) — PASS.

3. **PENDING breakout treated as confirmed continuation evidence**
   (`test_pending_breakout_is_not_confirmed_continuation_evidence`)
   - Events: BOS/CHoCH `ts = T0 - 2*M5_MS`, BREAKOUT `ts = T0 - 3*M5_MS`, all `confirmation_state="PENDING"`,
     `confirmed_at_ts=None`.
   - Expected: `score=37`, `NO CONTINUATION`, `available=False`.
   - Actual: `score=70`, `CONTINUATION WATCH`, `available=True`, same components/reasons as case 1 actual.
   - Control ("INVALIDATED breakout excluded, confirmed breakout counts"): INVALIDATED BREAKOUT
     (`confirmed_at_ts = T0 - 2*M5_MS`) + CONFIRMED BREAKOUT (`confirmed_at_ts = T0`) →
     `htf 30 + momentum 7 + breakout_retest 10 = 47`, `NO CONTINUATION`, reasons_for
     `["H1 struktur naik selaras", "M5 breakout/retest searah"]` (expected and actual) — PASS.

4. **Future-confirmed FAILED_BREAKOUT cancels an eligible breakout**
   (`test_failed_breakout_requires_confirmation_at_cutoff`)
   - Events: BREAKOUT BULLISH `ts = T0 - 3*M5_MS`, CONFIRMED, `confirmed_at_ts = T0 - 2*M5_MS`;
     FAILED_BREAKOUT BULLISH `ts = T0 - 2*M5_MS`, `confirmation_state="INVALIDATED"`,
     `confirmed_at_ts = T0 + M5_MS`.
   - Expected (failure not yet confirmed at cutoff): `breakout_retest=10`, `momentum=7`, `htf=30` →
     `score=47`, `NO CONTINUATION`, `available=False`, reasons_for
     `["H1 struktur naik selaras", "M5 breakout/retest searah"]`.
   - Actual: breakout zeroed → `components={htf_alignment:30, pullback_quality:0, aoi_reaction:0, momentum:7,
     structure_confirmation:0, breakout_retest:0}` → `score=37`, `NO CONTINUATION`, `available=False`,
     `reasons_for=["H1 struktur naik selaras", "M5 breakout/retest searah"]`,
     `reasons_against=["M5 failed breakout searah", "skor di bawah ambang kontinuasi"]`.
   - Control ("confirmed FAILED_BREAKOUT at exact cutoff cancels breakout"): same fixture with
     `confirmed_at_ts = T0` → `score=37`, `NO CONTINUATION`, reasons_against as above (expected and actual) — PASS.

## 4. Production reachability

- **Naturally reachable through `analyze_structure` on chronological OHLCV**: a signal on the final bar (or within
  its confirmation step) emits `confirmed_at_ts = ts + step > last_ts` for BOS/CHoCH, `PENDING` with
  `confirmed_at_ts=None` for an unresolved BREAKOUT, and `FAILED_BREAKOUT` with
  `confirmed_at_ts = failed_ts + step > last_ts` when failure occurs on the final bar. Because continuation's
  momentum/confirmation/breakout/failed checks apply no confirmation/upper-bound predicate, these natural outputs
  are counted as confirmed evidence at the cutoff (e.g. a last-bar BOS immediately raises momentum from 7 to 15;
  a last-bar unresolved BREAKOUT adds `breakout_retest` 10; a same-bar failure cancels an earlier confirmed
  breakout before its failure could be known).
- **Pre-cutoff `ts` with future confirmation** is reachable via the public `StructureReport` contract (e.g. an
  event list re-analyzed on a later frame attached to an earlier snapshot/prefix — the same pattern used for
  R1.1 state-engine prefix reproduction).
- **PENDING breakout** is directly produced when data ends mid-confirmation-window.
- Fixture events use only documented producer fields (`event`, `direction`, `ts`, `event_id`,
  `confirmation_state`, `confirmed_at_ts`); no hidden state or monkeypatching.

## 5. Root cause

- `analysis/structure.py::recent_events` (L821–836) filters only
  `e["event"] in types and int(e["ts"]) >= start_ts` with `start_ts = last_ts - window * timeframe_ms`.
  It has **no upper bound `ts <= last_ts`** and **no confirmation/availability eligibility check**. The state
  engine received its as-of predicate in C.3.1-R1.2 via its own `_recent_events`/`_confirmed_evidence`
  (`analysis/state.py` L104–146); the shared `structure.recent_events` helper was not migrated.
- `analysis/continuation.py::analyze_continuation`:
  - momentum (L110–118) and structure confirmation (L120–131) accept any in-window BOS/CHoCH matching bias;
  - breakout (L133–148) accepts any matching `BREAKOUT`/`RETEST` where
    `confirmation_state != "INVALIDATED"` — so `PENDING` and future-confirmed events count;
  - failed breakout (L144–147) zeroes `breakout_retest` for any matching `FAILED_BREAKOUT` without checking
    that the failure is confirmed by `last_ts`.
- No cutoff/eligibility parameter exists; the implicit anchor is `m5.last_ts` (same convention as the state
  engine, including the documented bar-open vs close ambiguity).

## 6. Affected functions

- `analysis/structure.py::recent_events` (L821–836) — shared helper also used by
  `analysis/warnings.py` (L123, L156, L206), `analysis/reversal.py` (L90–171), `analysis/transition.py`
  (L146–151), `analysis/opportunity.py` (L132–154), and `analysis/continuation.py` (L112–144).
- `analysis/continuation.py::analyze_continuation` (L110–148; full function inspected read-only, including
  `_direction`, `_price`, `_atr`, `_nearest_zone`, `_distance`, `_rr_plan`).
- Reference semantics checked read-only: `analysis/structure.py::estimate_rr` (L839–850), producer
  `FAILED_BREAKOUT` fields, and `analysis/state.py::_confirmed_evidence` / `_recent_events` (L104–146).

## 7. Proposed minimal remediation (not implemented in Batch 2)

- Adopt one confirmed/as-of evidence predicate consistent with C.3.1-R1.2
  (`confirmed_at_ts <= cutoff`, `PENDING` never confirmed, `INVALIDATED` only valid for `FAILED_BREAKOUT`,
  legacy events without metadata eligible; `cutoff = m5.last_ts`, boundary inclusive):
  - Either add an opt-in as-of mode to `structure.recent_events` (upper bound `ts <= last_ts` + confirmation
    predicate) and use it in `continuation`, or apply a continuation-local filter before scoring so other
    engines' behavior is untouched until their own acceptance batches.
- Apply in momentum, structure_confirmation, breakout, and FAILED_BREAKOUT checks:
  - BREAKOUT/RETEST: require confirmed eligibility (`!= PENDING`, not future-confirmed, not INVALIDATED for
    BREAKOUT); `RETEST` has no `confirmation_state`/confirmed metadata contract beyond `confirmed_at_ts`.
  - FAILED_BREAKOUT: cancel only when the failure is confirmed at cutoff and applies to an eligible breakout.
  - Keep `ts` window (`start_ts <= ts <= last_ts`) and inclusive exact-boundary semantics.
- No `analysis/structure.py` producer change is required (emitter already writes `confirmation_state` and
  `confirmed_at_ts`).
- Because `recent_events` is shared, a global helper change requires cross-engine regression review and explicit
  approval (deferred to C.3.5/C.3.6 as documented in the C.3 scope; the 4 failing subtests here are the
  continuation-side reproduction and should turn green after remediation; the passing control/alignment subtests
  must remain green).

## 8. Potential downstream impact

- `analyze_continuation` output is consumed by `analysis/stage8.py` (L100) and downstream Stage 8 snapshot,
  opportunity/warnings presentation and SVG chart. Fixing eligibility can lower scores/availability
  (`CONTINUATION WATCH`/`POTENTIAL … CONTINUATION` → `NO CONTINUATION`) on recent-bar data, especially when the
  latest M5 bar carries BOS/CHoCH/BREAKOUT/failure; emitted direction is unchanged by the temporal filter.
- If `structure.recent_events` is changed globally, `warnings`, `reversal`, `transition`, and `opportunity` also
  become as-of consistent and require their own acceptance/reproduction review (C.3.3/C.3.4/C.3.5/C.3.6).

## 9. Additional observations / documented limitations

- **Legacy events without confirmation metadata** (`confirmation_state`/`confirmed_at_ts` absent) remain
  eligible at `ts == last_ts` by explicit legacy rule; pinned by the boundary control subtest and consistent with
  C.3.1-R1.2.
- **Reason-string order**: when a confirmed FAILED_BREAKOUT zeroes `breakout_retest`, the reason
  `"M5 breakout/retest searah"` remains in `reasons_for` (appended before the failed check; pinned by the passing
  boundary control subtest). Emitted score/availability are consistent; reason cleanup is a non-blocking
  presentation observation for the remediation batch.
- **Cutoff anchor**: `last_ts` is the final bar open, not candle close/availability (`≈ last_ts + step`); the
  same ambiguity documented in C.3.1-R1.1/R1.3 applies (decision deferred to C.3.5/C.3.6).
- **No dedicated availability field** exists apart from `confirmed_at_ts`; `PENDING` carries `None`.
- **No realized OHLCV fixture** was added for 5m; reproduction uses deterministic `StructureReport`/event fixtures
  with the documented producer field contract (controlled cases in R1.1 style).

## 10. Files changed / integrity

- Changed: `tests/test_stage8_continuation.py` only (10 tests total; hash above); pre-edit backup
  `data/backups/phase_c3_20261224/test_stage8_continuation.py.c32_b2.bak` (`3b78b090…d51b`).
- Added: `data/stage8_phase_c3_2_temporal_reproduction.md` (new).
- Updated: `data/stage8_phase_c3_scope.md`, `data/development_state.md` (pre-edit backups
  `data/backups/phase_c3_20261224/stage8_phase_c3_scope.md.c32_b2.bak` = `5f1c3026…977d`,
  `data/backups/phase_c3_20261224/development_state.md.c32_b2.bak` = `ae184c94…eb81`).
- Production unchanged: `analysis/continuation.py` = `8a8191c8…6c72`, `analysis/state.py` = `2af70573…ac93`,
  `analysis/structure.py` = `fe08a422…3dd2`, `analysis/aoi.py` = `33917fb7…c62a` — verified against
  `data/backups/phase_c3_20261224/c32_b2_pre_change.sha256` (production entries OK; the manifest's test-file entry
  is intentionally superseded by this batch's test edit).
- Historical backups/manifests unchanged; `data/backups/phase_c3_20261224/protected_hashes.sha256` verified
  16/16 OK. No full regression run (Batch 2 restriction: targeted continuation command only); no dataset/holdout/
  network/AI/ML/trading actions.
