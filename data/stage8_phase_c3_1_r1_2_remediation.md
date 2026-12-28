# Stage 8 — Phase C.3.1-R1.2: Temporal Evidence Remediation

Date: 2026-12-27 | Mode: RESEARCH / ANALYSIS / VISUALIZATION ONLY (live, paper, ML, execution disabled)
Authorization: Stage 8 Phase C.3.1-R1.2 minimal production remediation in `analysis/state.py`, requested after
R1.1 reproduction (`data/stage8_phase_c3_1_r1_reproduction.md`).

## 1. Defect addressed

Confirmation-time leakage and misuse of `PENDING` evidence in `analysis/state.py`:

- Eligibility ignored `confirmed_at_ts`/`confirmation_state`, so events confirmed after `structure.last_ts`
  (cutoff) counted as confirmed evidence (BOS/CHoCH/sweep/FAILED_BREAKOUT/breakout).
- `PENDING` breakouts counted as `BREAKOUT` structural evidence and could bypass hysteresis.
- Historical prefixes re-evaluated with later-resolved events (same `ts`) gained future confirmation.

## 2. Production changes (only `analysis/state.py`)

- New predicate `_confirmed_evidence(event, cutoff)`:
  - `PENDING` → not confirmed evidence;
  - `INVALIDATED` only accepted for `FAILED_BREAKOUT`;
  - `CONFIRMED`/legacy (no `confirmation_state`) eligible only if `confirmed_at_ts` is absent or `<= cutoff`.
- `_recent_events(..., confirmed_only=True)`: window filter unchanged (`start_ts <= ts <= last_ts`), plus
  confirmed-evidence eligibility at `cutoff = structure.last_ts` by default.
- `candidate_state`:
  - CHoCH+sweep, FAILED_BREAKOUT, sweeps and `_trend_result` BOS/CHoCH evidence use confirmed-only events;
  - breakout branch selects the latest confirmed breakout (`confirmation_state != "INVALIDATED"`); only if no
    confirmed breakout exists, a `PENDING` breakout is retained as pending annotation
    (`"breakout <dir> (PENDING)"`) — never mixed/selected over a confirmed one.
- `evaluate_state`: `structural_recent` uses confirmed-only evidence; a `BREAKOUT` candidate supported only by
  `PENDING` evidence (`pending_breakout`) does not bypass hysteresis (held at `prev_state`, `cooldown_applied=True`).
- Contract notes: cutoff anchor remains `structure.last_ts` (no end-of-bar offset); confirmation exactly at cutoff
  (`confirmed_at_ts == last_ts`) is eligible.

## 3. Tests (`tests/test_stage8_state.py`)

- Two old-contract subtests intentionally revised to the remediated contract:
  - `test_event_window_boundaries_and_timestamp_semantics`: "eligibility uses ts, not confirmed_at_ts" →
    "confirmed after last_ts excluded despite ts in window" (expects `TREND_UP`, `event_ids=[]`);
  - `test_multi_event_selection_and_ordering`: "latest eligible BREAKOUT wins" (PENDING) → "confirmed BREAKOUT
    wins over newer PENDING".
- Retained: future-dated-event fix (`ts <= last_ts` inclusive), all 5 R1.1 temporal regression methods unchanged
  in intent (`Stage8StateConfirmationTemporalTests`), 20 pre-existing tests.
- Results: `.venv/bin/python -m unittest tests.test_stage8_state -v` → `Ran 25 tests in 0.108s`, **OK**;
  full suite `.venv/bin/python -m unittest discover -s tests -t .` → `Ran 485 tests in 9.445s`, **OK**
  (0 failures/errors/expected failures).

## 4. Files / hashes / backups

- `analysis/state.py`: `82f8e360…d435` → `2af705735b14055fd31e6e966a902e82a572e79744b55ee8611e55efbd52ac93`
  (pre-R1.2 backup `data/backups/phase_c3_20261224/analysis_state.py.r1_2.bak` = `82f8e360…d435`;
  baseline `analysis_state.py.sha256` refreshed to pre-R1.2 hash `82f8e360…d435` is superseded by noted new hash
  in this report).
- `tests/test_stage8_state.py`: `12021fd0…b035` → `b75a1186767f7a68b8ad0e8752f92f12e25141e983c58d440b4ab4fb78fdfea0`
  (pre-R1.2 backup `data/backups/phase_c3_20261224/test_stage8_state.py.r1_2.bak` = `12021fd0…b035`).
- `data/development_state.md`, `data/stage8_phase_c3_scope.md` updated; pre-edit backups
  `data/backups/phase_c3_20261224/development_state.md.r1_2.bak` and
  `data/backups/phase_c3_20261224/stage8_phase_c3_scope.md.r1_2.bak`.
- Protected hashes verified: `data/backups/phase_c3_20261224/protected_hashes.sha256` → 16/16 OK.
- No dataset/metadata/forward data/Stage 4/7 artifacts touched; no network/trading/AI/ML actions.

## 5. Remaining known limitations (not fixed in R1.2)

- `last_ts` is the final bar open timestamp; engine has no close-availability offset (`last_ts + step`).
- Candidate `BREAKOUT` from `PENDING` still shown as pending annotation in `candidate_state`; only
  `evaluate_state` hysteresis holds it. Downstream snapshot/opportunity consume `evaluate_state`.
- `_trend_result` may cite stale all-time confirmed BOS/CHoCH outside the cooldown window.
- No persistent cross-call cooldown counter; `bias` uses candidate direction; held states keep candidate `since_ts`.
- PENDING sweep/RETEST contract and availability for events without `confirmed_at_ts` rely on structure fields.
