# Stage 10 planning and local Qwen

## Stage 10 acceptance

The planner produces a hypothetical plan only when Stage 9 reports a
candidate and explicit account and linear instrument inputs are provided.
It rounds stops outward to the tick, sizes the entire plan using the least
favorable tradable entry in the zone, deducts spread, slippage and commission,
and applies the smaller volume allowed by risk budget, margin and broker
maximum. It rounds volume down and blocks a plan if the minimum lot would
break a limit.

Targets are the closest opposing active AOIs outside the entry zone. The
nearest target must meet the minimum stop distance and net R:R of 1.
Available volume and targets determine one to three allocations; the sum
uses one risk budget. Netting describes partial exits and hedging describes
separate allocations. The break-even level after TP1 covers estimated
round-trip costs and is reported only when it fits the minimum distance.
Realized losses and fills can differ from this model.

Run from the repository root:

```shell
.venv/bin/python -m analysis.research_cli --inputs /path/to/hypothetical-inputs.json plan
```

Required JSON fields:

| Fields | Units and meaning |
| --- | --- |
| `equity`, `free_margin`, `margin_per_lot` | Account currency. Margin per lot is a conservative supplied input. |
| `risk_pct` | Percent of equity, e.g. a value of 1 means 1%, not a recommended allocation. |
| `min_lots`, `max_lots`, `lot_step` | Broker volume limits for the intended instrument. Minimum volume must be a multiple of the step. |
| `tick_size`, `tick_value_per_lot` | Price increment and corresponding cash value for one lot in account currency. Tick value must be linear over the plan. |
| `spread_price`, `round_trip_slippage_price` | Total adverse spread and slippage allowance in price units. |
| `round_trip_commission_per_lot` | Account currency per lot for both sides combined. |
| `min_stop_distance_price` | Broker minimum distance in price units. |
| `account_currency`, `account_mode` | Currency label and `HEDGING` or `NETTING`. |

## Stage 11A read-only Q&A

The CLI computes a fresh research report from the latest available local
closed candles for each question. Use `--asof` before the subcommand to
replay a historical cutoff. The answer identifies historical or
out-of-window data. Each question is independent.

With an installed local Ollama and a downloaded Qwen model:

```shell
.venv/bin/python -m analysis.research_cli ask --model qwen3:4b
.venv/bin/python -m analysis.research_cli ask --model qwen3:4b "Apa zona, pemicu, dan kapan skip?"
```

Immediate baseline:

```shell
.venv/bin/python -m analysis.research_cli ask --baseline
```

Qwen reads the Stage 9 evidence and selects relevant details using structured
JSON. The application renders the explanatory text and values from the
deterministic evidence. The model cannot write files, call tools, set
prices, change the verdict or send orders. The CLI connects directly to
loopback Ollama, checks the installed model list and rejects cloud tags.
The model name, port and timeout are selectable.

## Local acceptance (2026-12-28 WITA)

Ollama 0.40.25 is running on 127.0.0.1:11434 with cloud disabled. The
authorized local Qwen3 4B download is 2,497,293,931 bytes, digest
`359d7dd4bcdab3d86b87d73ac27966f4dbb9f5efdfcc75d34a8764a09474fae7`.
Ollama reported 100% GPU and about 3.2 GB in its running-model listing.
A smoke test through the launch command returned the actual research
report: BTC/USDT at 2026-12-14 14:22 UTC, SKIP / STAGE8_NO_TRADE, with the
M5 zone, invalidation, missing M1 trigger, and a historical-data label.

A small local check matched the expected topic in 6/6 questions after
clarifying the prompt's plan mapping. Median warm topic-selection latency
was 1.31 seconds, excluding market analysis. One zone-only question also
returned other valid topics. The check included an order request and
retained the deterministic SKIP and execution-off state. This measures
topic coverage and grounding on one snapshot. Broader benchmarking
across synthetic and forward scenarios remains open.

The `Tanya BTC.command` launcher in the conversation's outputs folder
opens an interactive session and starts Ollama if the local server is
unavailable. It starts Ollama with loopback binding and cloud disabled.
If the server is already running, it reuses that local instance.

580 regression tests passed. All 16 protected-file checksums matched.
Live, paper, project ML and order execution are disabled.

## Fresh public BTC mode

The `Tanya BTC.command` launcher uses `--fresh` by default. From the
repository root, the same mode is available via:

```shell
.venv/bin/python -m analysis.research_cli --fresh ask --model qwen3:4b
```

Default source is Kraken BTC/USDT spot; use `--symbol BTC/USD` before
`ask` for Kraken BTC/USD spot. These prices can differ from MT5 broker
quotes. Each settled minute, the first question fetches H1/M15/M5/M1
from the Kraken public OHLC API. All frames use a common cutoff with a
five-second settlement buffer. Each frame must contain the expected latest
closed candle and contiguous valid data. The current candle is excluded.
The session can reuse that batch within the same settled minute. A fetch
or validation failure emits SKIP and bypasses Qwen for that question.
No old snapshot is substituted. The fresh data stays in memory and
does not touch repository datasets or the MT5 bridge. Omit `--fresh` to
read the existing local store; use `--asof` for a historical replay.

End-to-end acceptance: the actual launcher with local Qwen used Kraken
BTC/USDT through 2026-12-27 16:37 UTC, returning SKIP for the M5 versus
higher-timeframe conflict. 583 regression tests passed, including fresh
batch caching, open-candle exclusion, malformed/gapped candle rejection
and no historical fallback. The 16-file protected manifest matched.

[Kraken spot OHLC documentation](https://docs.kraken.com/exchange/guides/general/historical-data)
