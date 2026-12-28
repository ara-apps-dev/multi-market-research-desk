# Stage 8 Phase C.3 — Final acceptance

Date: 2026-12-27. Verdict: **C.3 COMPLETE** within the market-state engine scope.
C.3.7 reran acceptance checks with production and test sources read-only.

| Scope | Accepted behavior | Verification |
| --- | --- | --- |
| C.3.1 Market State | State precedence, emitted state and evidence, hysteresis and direct trend-flip guard | 25 state tests |
| C.3.2 Continuation | Scoring, direction and temporal eligibility | 26 continuation tests |
| C.3.3 Reversal | Tiers, H1/LTF scope, evidence and confirmation level | 10 reversal tests |
| C.3.4 Transition | Proposed H1 target, sweep/CHoCH or H1 close rule, confirmed evidence | 8 transition tests |
| C.3.5 Temporal and hysteresis | Closed-candle confirmation, consecutive candidates, rolling five-candle hold, eligible Warnings and Opportunity evidence | 10 temporal tests |
| C.3.6 MTF integration | H1 direction precedence, conflict capping, and snapshot propagation; M1-only input produces PARTIAL and NO_TRADE | 6 integration tests |
| Shared Stage 8 pipeline | Timestamp alignment, staleness, partial data and visualization-only safeguards | 46 MTF sync and 13 analysis tests |

The targeted run passed all **144** methods. The full run passed all **545**
methods in 9.840s with zero failures, errors, skips, expected failures or
unexpected successes. The same-cutoff in-memory replay used 80 closed bars
per timeframe (H1/M15/M5/M1). Appending 40 post-cutoff bars per timeframe
produced the exact same canonical snapshot with its generation timestamp
fixed. The snapshot contained no trade command.

All 16 checksums in the existing protected manifest matched. The 18 accepted
source and test paths are pinned in
`data/backups/phase_c3_20261224/c37_final_accepted_sources.sha256`. Documentation
was backed up using the suffix `.c37_final.bak`. The sealed holdout was not
opened and no historical, forward or frozen research artifact was changed.

Acceptance covers deterministic, synthetic validation of the scoped engines.
Explicit cross-timeframe AOI confluence remains Stage 9 scope. This milestone
does not validate trading profitability. Live trading, paper trading, ML and
order execution remain disabled.

The next incomplete roadmap phase is **Stage 8 Phase D — Forward collector
validation**. Phase C.3 closure does not close the rest of Stage 8.
