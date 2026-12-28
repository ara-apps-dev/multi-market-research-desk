# Stage 9 — BTC entry review

**Status: complete for research.** The Stage 8 analysis export now includes
the Stage 9 report under `entry_review` in `stage8_diagnostic_report.json`.
The canonical Stage 8 snapshot and the MT5 bridge retain their schemas.

## Decision rules

- Select the nearest active M5 zone matching the Stage 8 direction. Break
  ties by zone strength and ID. Compare positive-width intersections
  across timeframes using the full AOI reports. The diagnostic preserves
  source IDs, bias and bounds. Each aligned H1 or M15 frame contributes
  one point, and each conflicting frame subtracts one point. An overlapping
  opposing H1 or M15 zone blocks the candidate.
- Require valid zone geometry and a directional reference target. The
  least favorable entry edge must have gross R:R of at least 1.0 against
  the zone invalidation level. This is a research threshold. It uses the
  Stage 8 reference targets, which can include a heuristic fallback.
- Require a confirmed M5 BOS, CHoCH, breakout or retest whose candle range
  touched the candidate zone after creation. The newest qualifying M5
  event starts a 15-minute review window at confirmation.
- Require a later M1 BOS, CHoCH or breakout in the same direction, with
  explicit confirmation by the closed candle cutoff. An M1 trigger
  expires after three minutes. Require continuous M1 evidence from the
  setup confirmation and reject a close at or beyond invalidation.
- Emit `CANDIDATE` only if the latest closed M1 price is still in the zone.
  Emit `WAIT` for missing confirmation, a stale M1 trigger or a price outside
  the zone. Emit `SKIP` for missing or stale data, a data gap, no directional
  zone, invalidation, expiry, insufficient R:R, conflicting zones or a Stage
  8 no-trade verdict. Reason codes are stable, and the first applicable
  reason is reported.

The same symbol, zone geometry and M5 setup episode yield the same
`candidate_id` across refreshes and later M1 triggers. A consumer can
upsert on this ID to avoid treating each refresh as a new candidate.
A new M5 episode or revised zone geometry can produce a different ID.

## Qwen handoff

Use `entry_review` as the decision source and `aoi_confluence` for supporting
evidence. For each answer, cite the as-of time, report the decision and
reason codes, summarize the zone and invalidation when present, and
distinguish required triggers from observed events. Preserve null fields
when evidence is absent. Never interpret R:R or the confluence score as
a probability. Stage 11A will integrate Qwen and check its grounding
against this contract. This stage emits no order commands.

The existing research command is
`.venv/bin/python main.py stage8-analyze --symbol BTC/USDT --export`.
It uses the project's forward data and writes research reports. The
acceptance check used temporary synthetic partitions and a temporary
output folder.

## Acceptance

16 focused tests and 571 full regression tests passed. Coverage includes
long and short decisions, conflicting and aligned zones, same-ID refreshes,
future and pending triggers, missing candles, invalidation, expiry, and JSON
export. All 16 checksums in the protected manifest matched. No profitability
or predictive validation was performed.
