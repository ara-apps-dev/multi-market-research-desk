# Stage 8 — Phase C.3.1-R1.1: Temporal Defect Reproduction

Date: 2026-12-26 | Mode: RESEARCH / ANALYSIS / VISUALIZATION ONLY (live, paper, ML, execution disabled)
Scope: reproduction and characterization only; production read-only. The prior minimal future-dated-event fix in
`analysis/state.py` is retained (not rolled back). C.3.1 final acceptance remains pending.

## 1. Contract semantics (from `analysis/structure.py`, `analysis/mtf.py`, `analysis/state.py`)

- **Occurrence `ts`** (`_base_event`): the input frame `df["timestamp"].iloc[i]` of the detecting bar — the bar's
  timestamp/open, **not** candle close or information-availability time.
- **Confirmation `confirmed_at_ts`**: BOS/CHoCH `timestamp[i] + timeframe_ms(tf)`; BREAKOUT in `_resolve_breakout`
  starts `state="PENDING"`, `confirmed_at=None`; becomes `CONFIRMED` on a retest bar `ts[j] + step` or, only if the
  forward confirmation window is complete (`n >= i + 1 + confirm_n`), on `ts[last_seen] + step`; becomes
  `INVALIDATED` on a close back inside the level and emits a separate `FAILED_BREAKOUT` event
  (`confirmed_at_ts = failed_ts + step`). RETEST `confirmed_at_ts = ts + step`.
- **Detection/availability timestamp**: there is **no dedicated availability field**. `confirmed_at_ts` is the only
  contract signal for when an event could be known; it is `None` for `PENDING` breakouts. Absence of a distinct
  availability field is a documented contract limitation.
- **`StructureReport.last_ts`**: `int(df["timestamp"].iloc[-1])` — final included bar's open timestamp, **not** candle
  close/availability. Frame close availability is ≈ `last_ts + timeframe_ms(tf)` per `analysis/mtf.py`
  (`resolve_cutoff` uses `timestamp.iloc[-1] + timeframe_ms(tf)`; `closed_frame` keeps `timestamp <= cutoff - step`;
  `closed_through_ms = ts + step`).
- **Effective as-of cutoff**: `state.py` uses `structure.last_ts` as its cutoff anchor (no separate cutoff parameter);
  `_prev_candidate` cutoff is the final row of `df.iloc[:-bars]`.
- **Statuses**: `PENDING` = breakout seen, unresolved (possibly data ends mid-window); `CONFIRMED` = retest or complete
  window still valid; `INVALIDATED` = failed breakout (BREAKOUT event carries status plus FAILED_BREAKOUT emitted);
  `state.py::candidate_state` filters only `INVALIDATED` breakouts and accepts `PENDING` as `BREAKOUT`.
- Realized fixture (`_ramp` 1h): final-bar BOS has `confirmed_at_ts = last_ts + 1h`; final-bar BREAKOUT is `PENDING`
  (`confirmed_at_ts=None`); penultimate-bar BOS confirms exactly at `last_ts`.

## 2. Regression tests added (max 5, only file changed)

`tests/test_stage8_state.py`, class `Stage8StateConfirmationTemporalTests` (+5 methods; file hash
`761fddb8…da77` → `12021fd033e8030df2719bd93c842055fbe1441f6a045622e16920bc9097b035`; pre-edit backup
`data/backups/phase_c3_20261224/test_stage8_state.py.r1_1.bak`).

| Test | Result | Meaning |
|---|---|---|
| `test_pre_cutoff_event_confirmed_after_cutoff_not_confirmed_evidence` | **FAIL** (3/3 subtests) | Defect reproduced |
| `test_pending_breakout_is_pending_not_confirmed_evidence` | **FAIL** (2/3 subtests; "may be represented as pending" passes) | Defect reproduced |
| `test_historical_prefix_does_not_gain_future_confirmation` | **FAIL** | Defect reproduced |
| `test_confirmation_at_effective_cutoff_is_eligible` | PASS | Exact-boundary confirmation currently accepted |
| `test_direct_upper_bound_equality_ts_last_ts` | PASS | Retained future-dated fix (`ts <= last_ts` inclusive) |

Targeted run only: `.venv/bin/python -m unittest tests.test_stage8_state -v` → `Ran 25 tests in 0.108s`,
`FAILED (failures=6)`; all 20 pre-existing tests pass. No expectedFailure/skip/weakened assertions; failing tests
preserved.

## 3. Exact reproduction (expected → actual)

1. **Pre-cutoff event confirmed after cutoff treated as confirmed structural evidence**
   - Realized production output: `analyze_structure(_ramp("1h", 49), "1h")` last-bar BOS (`ts = last_ts = 1704247200000`,
     `confirmed_at_ts = last_ts + 3600000`).
     Expected `candidate_state(_report(UP_TREND), "1h")` = `TREND_UP`, `event_ids=[]`, `since_ts=LAST_TS`;
     actual same report with that BOS = `event_ids=['1h:BOS:1704247200000:19']`, `since_ts=LAST_TS`.
   - CHoCH BULLISH + matching sweep at `EVENT_TS`, `confirmed_at_ts = LAST_TS + 1h`:
     expected base `TREND_UP` (no evidence); actual `STRUCTURAL_REVERSAL`, `event_ids=['1h:CHoCH:fc','1h:SWEEP:fc']`,
     `since_ts=EVENT_TS`.
   - `evaluate_state` with DOWN trend + future-confirmed BOS BEARISH at `LAST_TS`:
     expected `TRANSITION` with event `trend_flip_without_structural_event`, `supporting_event_ids=[]`, `since_ts=LAST_TS`;
     actual `TRANSITION` with event `direct_trend_flip_blocked` (the future-confirmed BOS was counted as
     `structural_recent`, bypassing the "no structural evidence" branch).
2. **PENDING breakout masquerades as confirmed evidence**
   - Realized final-bar `PENDING` BREAKOUT (`confirmed_at_ts=None`) and isolated `PENDING` event:
     expected not to bypass hysteresis; actual `evaluate_state` → `(state='BREAKOUT', cooldown_applied=False)` in both.
3. **Historical prefix gains future confirmation**
   - Prefix `analyze_structure(_ramp("1h", 50).iloc[:-6])`: base reason `["breakout BULLISH (PENDING)"]`.
     Same prefix report (`bars`, `last_ts` unchanged) carrying events re-analyzed from the full frame (same `ts`):
     actual reason `["breakout BULLISH (CONFIRMED)"]` — later-resolved confirmation changed the earlier as-of result.

## 4. Production reachability

- Subtest 1 "realized last-bar BOS": reachable through normal `analyze_structure` output on chronological OHLCV
  (last-bar BOS/CHoCH always confirms at `ts + step > last_ts`). CHoCH+sweep and BOS case use the public
  `StructureReport`/event contract with valid field values.
- PENDING breakout: reachable directly from `analyze_structure` when data ends mid-confirmation-window or breakout
  just formed on the final bar (fixture's final bar produces one).
- Historical prefix: reachable via the existing public contract — a caller supplying a re-analyzed/later-resolved
  event list for a prefix (e.g. cached full-frame analysis filtered by `ts <= prefix last_ts`, as the test does).
- Availability lookahead is thus reachable with valid production inputs and public `StructureReport` events.

## 5. Root cause

`analysis/state.py` evaluates eligibility using occurrence `ts` only; `confirmed_at_ts` and `confirmation_state` are
never consulted in classification/evidence paths:

- `_recent_events` filters `event in types and start_ts <= ts <= last_ts` (no confirmation check).
- `_trend_result` filters `event in ("BOS","CHoCH") and ts <= last_ts` (no confirmation check).
- `candidate_state`: CHoCH+sweep branch, `_trend_result` branches, and breakout branch (`confirmation_state != "INVALIDATED"`)
  accept `PENDING` breakouts and events confirmed after `last_ts`.
- `evaluate_state`: `structural_recent` built from `_recent_events(..., ("BOS","CHoCH","BREAKOUT","FAILED_BREAKOUT"))`
  has no confirmation/availability filter.
- Existing contracts lock this: `test_event_window_boundaries_and_timestamp_semantics` ("eligibility uses ts, not
  confirmed_at_ts") and `test_multi_event_selection_and_ordering` (PENDING breakout wins as `BREAKOUT`).
- `last_ts` is a bar-open timestamp; the engine provides no close/availability offset, so treating `ts <= last_ts`
  as observable is itself optimistic for same-bar events.

## 6. Affected functions (all in `analysis/state.py`)

`_recent_events`, `_trend_result`, `candidate_state` (CHoCH+sweep, breakout, trend branches), `evaluate_state`
(`structural_recent`), `_prev_candidate` (inherits same semantics on truncated frame). Read-only inspection also
covered `analysis/structure.py` (`_base_event`, `_detect_bos_choch`, `_resolve_breakout`, `analyze_structure`) and
`analysis/mtf.py` (`resolve_cutoff`, `closed_frame`, `closed_through_ms`).

## 7. Proposed minimal remediation (not implemented in R1.1)

Define one availability predicate in `state.py`, e.g.:

- `CONFIRMED`-only evidence: `e.get("confirmation_state") == "CONFIRMED"` (or events lacking
  `confirmation_state`, for legacy hand-built reports, treated per an explicit rule) **and**
  `confirmed_at_ts is None or int(confirmed_at_ts) <= cutoff` where `cutoff = last_ts` (or `last_ts + step` if an
  end-of-bar availability cutoff is adopted; see §9 ambiguity).
- Apply in `_recent_events`, `_trend_result`, `candidate_state` (CHoCH+sweep, breakout branch: expose `PENDING` as
  pending evidence/annotation only, not as confirmed `BREAKOUT`; keep `FAILED_BREAKOUT` with `INVALIDATED` as a
  confirmed failure), and hence `evaluate_state.structural_recent`.
- `PENDING` contract: retain representation as pending evidence (e.g. reason `"breakout BULLISH (PENDING)"`) without
  counting as confirmed structural evidence or bypassing hysteresis.
- Update the two existing tests that explicitly lock `ts`-only eligibility / PENDING-as-`BREAKOUT` (user approval
  required — they encode the old contract).
- Keep `ts` window filter (`start_ts <= ts <= last_ts`) as-is; retained fix unchanged.

## 8. Potential downstream impact

`candidate_state`/`evaluate_state` outputs (`state`, `reason`, `event_ids`, `since_ts`, `transition`,
`cooldown_applied`) used by `analysis/mtf.py`, snapshot, opportunity, warnings, continuation/reversal/transition
modules and SVG chart; changing eligibility can flip `BREAKOUT`/`STRUCTURAL_REVERSAL`/`PULLBACK`/`TREND_*` on
recent-bar data and alter `transition.event`. The two existing locking tests must be intentionally revised.
`analysis/structure.py` emits `confirmed_at_ts`/`confirmation_state` already, so no producer change is required.

## 9. Additional temporal ambiguity / documented limitations

- **No availability timestamp separate from `confirmed_at_ts`**; availability for unfiltered event types
  (LIQUIDITY_SWEEP, RETEST, FAILED_BREAKOUT) relies on their `confirmed_at_ts` (`ts + step`).
- **`last_ts` = final bar open**, while availability/close is ≈ `last_ts + timeframe_ms`. The state engine's cutoff
  anchor has no close offset; whether exact eligibility cutoff should be `last_ts` or `last_ts + step` needs a
  contract decision (test 2 asserts `confirmed_at_ts == last_ts` is currently eligible).
- **PENDING resolution**: a `PENDING` breakout near data end may later resolve `CONFIRMED` or `INVALIDATED`; prefix
  consumers cannot know, which is why pending must not count as confirmed.
- **Event `event_id` suffix `:idx`** is position-dependent in sorted events, so cross-frame ids may differ; tests
  derive ids from analyzed frames or explicit values.
- PENDING-sweep/`RETEST` availability and whether stale all-time `BOS`/`CHoCH` citation (`_trend_result`) should also
  be bounded remain open contract questions.

## 10. Files changed / integrity

- Changed: `tests/test_stage8_state.py` only (hash above); added `data/stage8_phase_c3_1_r1_reproduction.md` (new);
  updated `data/development_state.md`.
- Production unchanged: `analysis/state.py` = `82f8e360f50416e25fe1d3c6083bdf80765d7eea51102083ce7bd6db2421d435`;
  `analysis/structure.py` = `fe08a422…33dd2`; `analysis/mtf.py` = `db75e0f3…b1b12`.
- Historical backups/manifests unchanged: `analysis_state.py.before_batch4_fix.bak` = `2e7972a1…6887`;
  `test_stage8_state.py.r1_1.bak` = `761fddb8…da77`; `protected_hashes.sha256` verified 16/16 OK.
- No full regression run in R1.1 (restriction); no dataset/holdout/network/AI/ML/trading actions.
