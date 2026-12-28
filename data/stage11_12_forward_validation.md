# Position simulation and independent prospective validation

## Stage 11 simulator

Stage 10 plans remain hypothetical. A qualifying observation may reserve
one position. Entry is eligible only at a strictly later M1 open, inside
the zone, no worse than the entry used to size the plan, and before the
setup or M1 trigger expires. The replay uses closed candles and does not
infer a fill from an intrabar touch. It deduplicates candidate IDs and
prevents overlapping positions.

The next rules are modeled explicitly:

- A stop takes precedence if a candle could touch a stop and target. A
  stop gap is charged at the adverse candle open when worse than the stop.
- Targets can exit partial allocations. Break-even after TP1 becomes
  effective from the next candle. Remaining lots exit after 60 minutes.
- Spread, slippage allowance and commission are charged per closed lot.
  The stress result doubles these execution costs with the same position
  and fill rules.
- Missing candles block evidence rather than inventing fills. This
  uses OHLC assumptions and does not measure real fills, latency or rejections.

## Stage 12 cohort

The rules and analysis source hashes were frozen on **2026-12-27 at
17:00 UTC**. The observer collects public Kraken BTC/USDT data into a
new local SQLite archive. It does not edit historical or existing forward
partitions and does not read sealed holdout or frozen artifacts.

The evaluation window is fixed to **2026-12-28 00:00 UTC through
2027-01-27 00:00 UTC** (28 Dec 08:00 to 27 Jan 08:00 WITA). Earlier
observations after freeze are only warmup. No trades are opened during
warmup, and the final hour of the cohort does not accept new entries that
might still be open at the cutoff. Each observation is logged with its
collection time and reasons. Late observations do not count toward coverage.
The collector cannot backfill missed decisions while the Mac is offline.

These are predeclared research acceptance rules, not profitability claims:

| Gate | Requirement |
| --- | --- |
| Time and data | 30 complete UTC days, at least 95% timely minute observations, no unresolved position evidence gaps or recorded candle revisions |
| Sample | At least 100 closed hypothetical trades in complete cohort days |
| Base costs | Positive net R, profit factor at least 1.10, closed-trade drawdown no greater than 10R |
| Stress | Twice baseline costs, positive in each chronological half and positive lower 95% bound on daily stress returns with a three-day block bootstrap |

The synthetic account uses a linear instrument in USDT, a fixed sizing
reference of 10,000 USDT, 1% modeled risk, 8 bps round-trip price-cost
allowance and 20 bps round-trip commission. These are stress-test inputs,
not quotes or terms for FBS, Kraken, or any broker. The resulting profit
factor and confidence bound are limited by these assumptions and the sample.

## Operation and broker gate

Report from the repository root:

```sh
PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -m analysis.forward_validation report
```

A macOS user LaunchAgent, `local.btc-ai-trader.stage12-observer`, runs the
public-data observer while this session is available and restarts it on
login. It stops collecting at cohort end. It needs network access and an
awake Mac to capture observations. Stopping it does not delete data:

```sh
launchctl bootout "gui/$(id -u)/local.btc-ai-trader.stage12-observer"
```

The observer and simulator have no broker credential or order interface.
A passing prospective report would still require separate verification of
the actual demo instrument's contract, execution costs, order semantics
and gate behavior. Demo and real orders both remain OFF. A code or
protocol hash mismatch blocks reuse of the frozen cohort.
