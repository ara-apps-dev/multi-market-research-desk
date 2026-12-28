# Stage 8 — Phase C.3.1 Focused Remediation Audit Review

Date: 2026-12-26 | Mode: RESEARCH / ANALYSIS / VISUALIZATION ONLY (live, paper, ML, execution disabled)
Audit scope: read-only focused review of C.3.1 Batch 4 remediation, temporal correctness, acceptance evidence.

## Task 1 — Remediation identified

- Original defect: as-of causality violation in `analysis/state.py`. `_recent_events()` filtered only
  `int(e["ts"]) >= start_ts` (no upper bound) and `_trend_result()` scanned all `BOS`/`CHoCH` events without
  any timestamp filter, so events dated after `structure.last_ts` could affect classification/evidence.
- Exact reproduction (3 subtests in `test_event_window_boundaries_and_timestamp_semantics`):
  1. `candidate_state(_report(UP_TREND, events=[CHoCH BULLISH, SWEEP BULLISH at LAST_TS+step]), "1h")`
  2. `candidate_state(_report(DOWN_TREND, events=[BOS BEARISH at LAST_TS+step]), "1h")`
  3. `evaluate_state(ctx, {"1h": _report(DOWN_TREND, events=[BOS BEARISH at LAST_TS+step])}, {})`
- Before fix (expected → actual):
  1. expected base `TREND_UP` / `event_ids=[]` / `since_ts=LAST_TS` → actual `STRUCTURAL_REVERSAL` / future ids / `since_ts=future`.
  2. expected base `TREND_DOWN` / `event_ids=[]` / `since_ts=LAST_TS` → actual `event_ids=["1h:BOS:future"]`, `since_ts=future`.
  3. expected `TRANSITION`, event `trend_flip_without_structural_event`, `supporting_event_ids=[]`, `since_ts=LAST_TS`
     → actual `TRANSITION`, event `direct_trend_flip_blocked`, future BOS treated as recent structural evidence.
- Root cause: no `ts <= last_ts` bound in `_recent_events`; no time predicate in `_trend_result`.
- Modified production file/functions: only `analysis/state.py`, `_recent_events` and `_trend_result`.
- Minimal before/after difference: add `last_ts = int(structure.last_ts)`; predicate
  `start_ts <= int(e["ts"]) <= last_ts`; `_trend_result` predicate
  `e["event"] in ("BOS", "CHoCH") and int(e["ts"]) <= last_ts`.
- Hashes: pre-fix `analysis/state.py` = `2e7972a1a8b0add177eaa7ee99b96ce145f356ef9b9d2d9d77e78a656a916887`;
  post-fix = `82f8e360f50416e25fe1d3c6083bdf80765d7eea51102083ce7bd6db2421d435`.
- Backup location: `data/backups/phase_c3_20261224/analysis_state.py.before_batch4_fix.bak` (verified pre-fix hash);
  post-fix baseline `data/backups/phase_c3_20261224/analysis_state.py.sha256`.
- Explicit remediation authorization evidence: **NOT FOUND** as an independent user-message/authorization artifact in
  the workspace. `development_state.md` and `stage8_phase_c3_scope.md` assert "explicit user approval", but they are
  agent-generated records and are not accepted as proof here.

## Task 2 — Temporal correctness

- Future-dated events (`ts > last_ts`): excluded in both `_recent_events` (used by all candidate/evidence paths) and
  `_trend_result`; three regression subtests pass. `_trend_result` is always passed `structure.last_ts` locally.
- Inclusive boundaries: window is closed `start_ts <= ts <= last_ts` (`start_ts = last_ts - window*timeframe_ms`).
  Lower bound inclusive, `-1 ms` excluded, `+1 ms` included are tested per TF (1h/15m/5m/1m); 15m cooldown boundary
  tested. Upper bound equality (`ts == last_ts`) is implemented but not directly asserted by a Batch 4 subtest
  (future `+step` is asserted; `last_ts+1` anchor test exercises shifting).
- Occurrence vs confirmation/availability: eligibility uses event occurrence `ts` only; `confirmed_at_ts` is ignored.
  Test explicitly locks this ("eligibility uses ts, not confirmed_at_ts") even when confirmation is after `last_ts`.
  Therefore events not yet confirmed/available at `last_ts` (e.g., last-bar BOS/CHoCH with `confirmed_at_ts = ts + step`)
  can still influence the as-of result. This is a remaining temporal limitation, reachable from normal
  `analyze_structure` output, not fixed by this remediation.
- Pending/invalidated: `INVALIDATED` breakout events are filtered from `BREAKOUT`; `PENDING` breakout events are
  accepted and can classify as `BREAKOUT` (tested: latest PENDING wins). `FAILED_BREAKOUT` events (carrying
  `INVALIDATED`) are intentionally accepted as confirmed failure events. Pending-breakout acceptance is a remaining
  temporal/confirmation contract limitation.
- Historical as-of evaluation: `_prev_candidate` still truncates `df.iloc[:-bars]`, and `candidate_state` remains pure.
  The future-`ts` causality path is closed for the audited paths; the confirmation-availability and stale-event paths
  remain as documented limitations.
- Reachability: `analyze_structure` derives event `ts` from input frame rows and `last_ts` from the final row, so on
  normally ordered (chronologically sorted) OHLCV, `ts > last_ts` cannot occur; the fixed defect is reachable via
  public `StructureReport` construction with arbitrary events or out-of-order/unsorted frames (synthetic/malformed),
  not through the normal sorted production pipeline. Confirmation-availability lookahead remains reachable through
  valid production inputs.
- Remaining temporal limitations: `confirmed_at_ts`/availability ignored; PENDING breakout accepted; `_trend_result`
  may cite stale all-time BOS/CHoCH outside the cooldown window; no persistent cross-call flip counter; held states may
  inherit the current candidate `since_ts`; candidate `bias` may differ from final emitted direction.

## Task 3 — Acceptance evidence

- Batch 4 methods in `Stage8StateContractTests` (`tests/test_stage8_state.py`, hash `761fddb8…da77`):
  1. `test_prev_candidate_truncation_and_minimum_history` — exact `iloc[:-bars]` truncation, trailing bars excluded,
     `bars+1` rows → fixed 2-key UNCERTAIN, `bars+2` rows → truncated frame analyzed, all 4 TFs.
  2. `test_event_window_boundaries_and_timestamp_semantics` — lower boundary inclusive/1 ms outside/inside per TF,
     `ts` vs `confirmed_at_ts`, window anchored to `last_ts`, 15m cooldown boundary, future-dated CHoCH+sweep/BOS
     exclusion from classification, trend evidence and recent structural evidence.
  3. `test_multi_event_selection_and_ordering` — latest eligible BREAKOUT by `ts` independent of list position,
     equal-`ts` tie keeps first input, INVALIDATED exclusion/fallback, latest CHoCH direction pairing, sweep ordering.
  4. `test_state_report_summary_contract` — ordered 12 keys, 12-key values, `since_utc`, transition payload,
     deterministic sorted JSON, deep-copy isolation, `None` UTC, display fallback/defaults and DISPLAY mapping.
  5. `test_remaining_candidate_precedence_matrix` — confirmed BREAKOUT, STRUCTURAL_REVERSAL > BREAKOUT/FAILED_BREAKOUT,
     BREAKOUT > POTENTIAL_REVERSAL, same-direction sweep not reversal, weakening directions (DOWN/NEUTRAL), MIXED
     weakening > pullback, UP weakening pullback/trend fallback, CHoCH direction override, unpaired CHoCH citation.
- C.3.1 scope items: all documented C.3.1 checklist items are accounted for across Batches 1–4 (20 methods total);
  no Batch 5 needed; remaining items are documented downstream limitations, not missing C.3.1 tests.
- Recorded results (source/test hashes match current files): targeted `tests.test_stage8_state` 20 tests OK
  (`Ran 20 tests in 0.086s`); full suite `Ran 480 tests in 9.364s` OK (0 failures/errors/expected failures).
- Protected file integrity: `protected_hashes.sha256` verified all 16 files OK; `pre_change_hashes.sha256` verifies
  all listed files OK except `analysis/state.py` (intentional authorized change).
- Backups/manifests: pre-fix state backup matches `2e7972a1…6887`; test batch4 backup `b22d1790…58a5`, batch3
  `9dec577f…3211`, scope batch4 `a37d5084…cb91`, scope batch4_fix `30e36773…717f3`, development_state batch4
  `f85740df…01bc`; `docs_before.sha256` still matches preserved doc snapshots; historical manifests are intact.
- Remaining downstream contract review items: confirmation availability / `confirmed_at_ts` (C.3.5), pending
  breakout confirmation semantics (C.3.5), stale structural evidence citation and held-state `since_ts`/`bias`
  consistency (C.3.5/C.3.6), no persistent cross-call cooldown counter and history-reconstructed hysteresis
  semantics (C.3.6/C.4). None are hidden as harmless or deferred to Stage 9.

## Acceptance status

- Technical evidence for the reported fix is reproducible and green, with the temporal limitations above retained
  for downstream contract review.
- Final acceptance is **pending review**: explicit remediation authorization evidence is NOT FOUND in workspace files,
  and the confirmation-availability/PENDING temporal limitations remain documented contract items.
