# Stage 8 — Phase E consolidated regression report

**Date:** 2026-12-27. **Verdict:** Phase E complete. Review and report only.

| Run | Result | Duration |
| --- | --- | --- |
| Stage 8 targeted discovery, 11 modules | 291 passed | 4.733 s |
| Full local unittest discovery | 561 passed | 9.994 s |
| Protected SHA-256 manifest | 16/16 matched before and after | — |

Both suites had zero failures, errors, skips, expected failures and unexpected
successes. Network connections and DNS resolution were blocked in the
targeted run. Its tests use synthetic data and temporary stores. The full
suite includes the Stage 8 tests and earlier repository coverage. It emitted
a LightGBM deprecation warning from existing legacy tests; all tests passed.

## Architecture test scope

| Area | Regression evidence |
| --- | --- |
| 1. Structure | Swing, HH/HL/LH/LL, BOS, CHoCH and equal-level contracts in `tests/test_stage8_structure.py`. |
| 2. AOI | Zone geometry, deduplication, lifecycle and invalidation in `tests/test_stage8_aoi.py`. |
| 3. Continuation | Trend context, pullback, momentum and continuation score in `tests/test_stage8_continuation.py`. |
| 4. Reversal | H1 confirmation tiers and LTF-only early warning in `tests/test_stage8_reversal.py`. |
| 5. Transition and cooldown | H1 evidence, consecutive candles, five-candle cooldown and blocked direct flips in the state, transition and temporal modules. |
| 6. MTF synchronization | Closed-frame alignment, missing H1 and PARTIAL snapshot handling in the MTF sync and integration modules. |
| 7. No lookahead | Prefix, future append and confirmation-cutoff checks in the MTF sync, structure and temporal modules. |
| 8. Closed candles | Exact close boundary and in-progress bar exclusion in the MTF sync, temporal and forward modules. |
| 9. HTF/LTF conflict | Direction confirmation, opportunity status cap and exported explanation in the MTF integration module. |
| 10. Opportunity scoring | Integration and temporal coverage plus the independent threshold probe below. |
| 11. Risk/reward | Continuation geometry tests plus the independent Opportunity risk/reward probe below. |
| 12. Determinism | Repeated snapshot and as-of replay tests in the analysis, structure and MTF sync modules. |
| 13. Stale data | Inclusive staleness thresholds and unavailable timeframe handling in the MTF sync module. |
| 14. Gap handling | Recorded gaps at month boundaries, no gap filling and idempotent replay in the forward module. |
| 15. Forward-only | Stored OHLCV kept on overlap, no backfill before the watermark, and restart recovery in the forward module. |
| 16. Holdout isolation | Synthetic ledger rejection on incoming OHLCV in the forward module; sealed holdout stayed closed. |
| 17. No order output | Static MQL5 no-order checks and pipeline `open_trade_command: false` assertions. |
| 18. Protected baseline | Manifest 16/16 verified, live trading and ML configuration remain disabled; paper trading and execution were not enabled. |

The Opportunity probe used an aligned synthetic long setup. Total weights
were 100. Scores of 39, 40, 59, 60, 79, 80 and 100 produced the expected
status for that setup. R:R was 2.0 with an invalidation price of 97, and all
cases preserved `open_trade_command: false`.

## Integrity and handoff

The consolidated source and test checksums are in
`data/backups/stage8_phase_e_20261227/phase_e_accepted_sources.sha256`.
Production sources, the indicator, tests, historical/forward datasets and
frozen research artifacts were not modified in Phase E. The tests and
probes did not contact an exchange or a broker. The regression validates
software contracts using synthetic data. Profitability validation is a
later research milestone.

**Next:** Phase F covers MT5 installation documentation and validation.
Static indicator safety passed in Phase E; native compilation and chart
installation are outside this report. Phase G end-to-end verification
remains open.
