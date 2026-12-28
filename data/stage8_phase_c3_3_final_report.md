# Stage 8 Phase C.3.3 — Reversal Engine final acceptance

Date: 2026-12-27. Verdict: **COMPLETE** for the scoped Reversal Engine contracts.
Acceptance was a documentation-only review of Batch 1, Batch 2 and R1.

| Area | Evidence | Result |
| --- | --- | --- |
| Reversal direction, emitted-state precedence and missing context | Batch 1 bullish, bearish, conflicting-context and empty-input fixtures | Pass |
| Scoring, tier precedence and outputs | Batch 1 tests plus synthetic acceptance checks for STRUCTURAL at 30, POTENTIAL at 35, EARLY at 30 without the structural pair, 12-bar boundary, and swing fallback | Pass |
| Event availability at each timeframe cutoff | Batch 2 reproductions and R1 controls for occurrence, confirmation, pending, invalidation, legacy metadata and cutoff equality | Pass |
| H1 confirmation level | Future BOS no longer overrides the eligible CHoCH level. Pending, invalidated or late-confirmed structural events are excluded. | Pass |
| Regression and integrity | 10 reversal tests passed in acceptance. R1 full suite 521 passed in 9.554s. Reversal implementation and tests match the R1 hashes. Protected checksums 16/16 match. | Pass |

The eight Batch 2 failing cases are resolved. The full regression was reused
from R1 because the reviewed production and test sources match; acceptance
reran only the reversal module (10 tests in 0.004s) and the synthetic
checks above. Reversal SHA-256:
`8cd8d773c2adda0770572bdc6ada771e41bcd3469acb0deaa2fab50e8c12dd3a`.
Reversal test SHA-256:
`bb6cf0741269ace39953b94ee1830c028f33afd3f538bf3cb9cfa319bc4f216e`.
Pre-edit documentation backups and hashes are in
`data/backups/phase_c3_20261224/` (suffix `.c33_final.bak`,
manifest `c33_final_pre_change.sha256`).

## Remaining scope

The cutoff is each report's `last_ts`. Completed-candle availability and
shared temporal policy belong to C.3.5/C.3.6. Freshness for historical
confirmation levels and explicit swing timestamp checks remain open review
items. The normal structure pipeline derives swings from the supplied frame.
No realized OHLCV replay was added in this phase. These results validate
the scoped signal contracts; profit validation is a separate milestone.

C.3.4 Transition Engine is the next incomplete phase. Acceptance did not
change production or tests. Live trading, paper trading, ML and order
execution remain disabled.
