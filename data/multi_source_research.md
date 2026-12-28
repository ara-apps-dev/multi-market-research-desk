# BTCUSD and XAUUSD multi-source research plan

## Goal

Add read-only research coverage for BTC/USD and XAU/USD with two independently
labelled feeds per instrument. This work is separate from the frozen Stage 12
BTC/USDT cohort and must not write into its SQLite archive or existing forward
partitions.

## Source map

| Instrument | Broker reference | Independent public reference |
| --- | --- | --- |
| BTC/USD | Configured MT5 broker chart feed (currently FBS Demo) | Kraken BTC/USD spot OHLC |
| XAU/USD | Configured MT5 broker chart feed (currently FBS Demo) | Gold API public XAU/USD spot price |

Kraken documents public OHLC endpoints for market data without authentication.
Gold API currently provides XAU/USD spot prices without a key and refreshes
them every 30 seconds; its OHLC/history endpoints require a key. Therefore the
current XAU check is one timestamped spot-price comparison against the MT5 M1
close, not a four-timeframe candle comparison. Dukascopy's public data tooling
documents XAUUSD intraday candles and remains an option for a future OHLC
cross-check. These public feeds are not replicas of the broker quote. See the
provider links below.

## Comparison rules

- Keep each source's raw candles separate and tag every record with provider,
  broker label, exact broker symbol, symbol mapping, collection time, and
  candle close time in UTC. Never store account IDs or credentials.
- Compare only fully closed candles on aligned timeframes. Record gaps and
  stale observations instead of filling them from the other feed.
- For a public spot-price-only reference, compare only against the latest
  closed broker candle and show both timestamps; label it as a spot check rather
  than candle alignment.
- Show close-price difference in price units and basis points, plus OHLC range
  differences. Do not average sources into one synthetic candle.
- Treat a disagreement as a data-quality/context warning. Do not let one source
  override the other automatically, and do not emit a trade decision from this
  comparison alone.
- Keep feed-specific contract details visible: FBS symbol suffix, bid/ask side,
  session breaks, and point size may differ from the public source.
- Store comparison observations under a new research archive, never in the
  Stage 12 archive or historical datasets.

## Implementation sequence

1. **Complete:** Inspected current MT5 BTCUSD/XAUUSD availability and added the
   read-only exporter with editable broker label. A broker change can update
   the label and symbol alias without touching the analysis core.
2. **Complete:** Added a source-neutral CLI outside the Stage 12 frozen source
   set. It normalizes broker timestamps and detects stale timeframes.
3. **Complete for current scope:** Uses Kraken closed OHLC for BTC/USD and Gold
   API timestamped spot for XAU/USD. Dukascopy remains a future option if
   multi-timeframe XAU/USD public candles are required.
4. **In progress:** Validate additional broker aliases, UTC/DST transitions,
   session gaps, and price divergence over repeated observations before treating
   the feeds as stable. The current FBS sample identifies `BTCUSD` and `XAUUSD`,
   uses source label `MT5_BROKER`, and reports a +02:00 server offset.
5. **Complete:** Added a dashboard panel showing BTCUSD versus Kraken BTC/USD
   closed candles across M1/M5/M15/H1 and XAUUSD versus timestamped public
   XAU/USD spot. The workspace observer refreshes the comparison once per
   minute and appends successful samples to
   `data/research/multi_source_observations.sqlite`, keeping it separate from
   Stage 12. Each JSON payload records comparator and exporter source hashes.
   The panel keeps the two sources separate and adds no order route.

## Boundaries

Stage 12 remains frozen to BTC/USDT. BTC/USD and XAU/USD observations belong to
a separate research cohort with its own source hashes and acceptance rules.
No live or demo order is enabled by this plan.

## Provider references

- [Kraken public historical market data](https://docs.kraken.com/exchange/guides/general/historical-data)
- [Dukascopy real-time rate documentation](https://www.dukascopy-node.app/downloading-real-time-data)
- [Dukascopy historical forex and gold data](https://www.dukascopy-node.app/download-free-forex-tick-data)
- [Gold API documentation](https://gold-api.com/docs) and [XAU price freshness and access FAQ](https://gold-api.com/faqs)

## First live read-only comparison sample

At 2026-12-27 23:51 UTC, BTCUSD bar opens aligned between MT5 and Kraken for
M1/M5/M15/H1. Close differences (MT5 relative to Kraken) were -0.91, +0.93,
+3.03 and +3.45 bps respectively. XAUUSD M1 close was 3625.94 against Gold
API's 3626.139893 spot, -0.55 bps, with timestamps 47 seconds apart. MT5
XAUUSD M1/M5/M15 were current, while H1 was stale from 2026-12-24 18:00 UTC.
These are one-time feed checks, not strategy evidence or execution validation.

## Dashboard comparison sample

At 2026-12-28 00:37 UTC, the live panel reported BTCUSD bars aligned to Kraken
BTC/USD on M1/M5/M15/H1 with close differences +1.00/+2.10/+0.39/+1.14 bps.
The broker's XAUUSD timeframes were current; XAUUSD M1 versus Gold API spot was
-2.10 bps with the public spot 20.8 seconds old. These are display/source
checks only. Repeated-session, DST, and broker-change validation remain open.

At 2026-12-28 00:42:01 and 00:43:16 UTC, the workspace observer archived two
samples 75 seconds apart. BTCUSD was aligned to Kraken on all four timeframes
both times; broker-minus-Kraken deltas were -0.47/+3.56/+0.39/+1.14 bps and
-0.14/+3.56/+0.39/+1.14 bps (M1/M5/M15/H1). XAUUSD versus Gold API spot moved
from -3.15 to -0.64 bps; public quote ages were 14.8 and 29.4 seconds. Both
samples' comparator and exporter hashes match the current source files. This
is an initial repeat check; validation across additional sessions, DST changes
and broker changes remains open.
