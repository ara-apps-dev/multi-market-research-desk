# Stage 13 DEMO diagnostic pilot

## Purpose

Run a short, tightly capped MT5 DEMO pilot to test real broker request handling before the longer strategy-validation window finishes. This pilot is for order-lifecycle and operational learning. It does not establish strategy profitability, does not pass Stage 12, and cannot authorize REAL trading.

## Minimum start gate

All items must pass before an adapter can submit an order:

1. MT5 account mode is DEMO; exact FBS server, currency, account identity, and symbol are positively verified against a local allowlist.
2. Symbol is exactly BTCUSD or XAUUSD. No BTCUSDT alias is accepted.
3. Profile, broker quote, and latest closed M1 candle are fresh; candle history is continuous for the plan's evidence window.
4. Contract size, tick size/value, volume min/step, stop distance, order/fill modes, commission, spread, and slippage assumptions are recorded for that symbol.
5. Deterministic Stage 8/9 evidence creates a valid Stage 10 plan. Qwen can advise but cannot invent or override the plan.
6. Broker-rounded minimum volume fits risk and margin limits including the structural stop and estimated costs. If not, skip. Effective risk is the lower of 10% requested per trade and remaining daily loss budget.
7. At most one pilot position is open. Existing positions, duplicate intents, stale signals, unknown order state, partial/rejected fills, or lost connection fail closed.
8. Daily-loss/drawdown limit and kill switch are enforced by the adapter. Audit journal is writable before submission.
9. The DEMO adapter has been reviewed and passes its acceptance checks, including a fail-closed check that proves the audit journal is writable before any broker request; a separate activation file names only the intended account/server/symbol/mode. No toggle can route to REAL.

## Pilot record

The deterministic journal is authoritative and append-only. For each candidate/order it stores UTC times, exact account mode/server and symbol, evidence hash, strategy/config version, intent ID, requested size/side/SL/TP, broker request/response code, accepted/rejected state, fill price/volume, spread/slippage, commissions, exit reason, realized P&L, and risk-limit state. Secrets and credentials are never recorded.

After a position is closed, local Qwen/Ollama may append a separate annotation with model/version, supporting journal IDs, likely success/failure category, execution issue, and a proposed question for review. It cannot edit broker facts, label an open trade as a final win/loss, update the strategy, or change risk configuration. Strategy revisions require human review, a new immutable version, and fresh validation.

## Implementation and current blockers

`mt5/DemoPilotEA.mq5` is installed in MQL5/Experts and compiled with MetaEditor (0 errors, 0 warnings). Its two input switches default to execution disabled and kill switch active. `demo_pilot_activation.csv` is installed with enabled=0. The EA has a single-instance lock, exact demo login/server/mode guard, one-position cap, no daily order-count cap, broker min/step/max and stop checks, zone/price-drift checks, a $5 USD daily-loss stop, cost allowance, margin guard, and append-only event CSV.

`execution/demo_pilot.py` builds closed-candle Stage 8/9 evidence and a cost-aware Stage 10 plan from exact broker BTCUSD/XAUUSD, publishes one intent at a time, and never submits an order. Candidate sizing requires an explicitly verified, finite, nonnegative `commission_per_lot_round_trip`; the isolated DEMO profile now records `0.0` verified from FBS's published no-commission conditions. `execution/demo_journal.py` stores intent evidence and ingests EA events; ticketless pre-submit, block, and request events are retained with stable row-hash deduplication. Fill and close events still require broker tickets, and Qwen annotation remains limited to `CLOSED` events. Intent and journal LaunchAgents are active and producing fresh output. On 2026-12-29 the live profile confirmed exact DEMO/FBS-Demo/USD account identity and terminal Algo Trading enabled for both symbols. The user supplied MT5 Specification screenshots: BTCUSD reports Market execution, Fill or Kill, contract size 1, stop level 1000, volume 0.01–500 step 0.01; XAUUSD reports Market execution, Fill or Kill/Immediate or Cancel, contract size 100, stop level 0, volume 0.01–500 step 0.01. The UI displays tick size/value as `0.00`/`0` for BTCUSD and `0.01`/`0` for XAUUSD, while the live exporter reports BTCUSD `0.01`/`0.01` and XAUUSD `0.01`/`1.0`; this presentation/value discrepancy remains unresolved. Maximum deviation is 100 points in the EA, but the broker screenshots do not establish a slippage outcome or a suitable cap. Broker validation remains `OBSERVED_REVIEW_REQUIRED` for this reason. The latest intent is `WAIT`, with no candidate/plan; profile pilot, order submission, and the account-scoped activation file remain OFF. No order has been sent.

The user set per-trade risk to 10% ($1 at $10 equity) and clarified that the daily-loss stop should be a fixed $5 USD. The profile records $5 and a 50% reference percentage; the EA compares daily net loss against the fixed $5 amount and blocks further entries after reaching it. Minimum-lot stop risk plus costs must fit both the per-trade budget and remaining daily budget. Order submission and pilot activation remain disabled.

Latest read-only refresh (2026-12-28 22:48 UTC+8): account profile/feed files are fresh for the allowlisted DEMO/FBS-Demo/USD login; equity/free margin $10.75 and leverage 1:500. Account-level trading is allowed, terminal Algo Trading is false. Intent remains `WAIT`/`STAGE8_NO_TRADE`; no candidate, plan, or order exists. Activation remains disabled. The updated EA is installed with the $5 fixed daily-loss input default, but should only be attached in locked mode for input/runtime confirmation.

**Current state after explicit user activation (2026-12-29):** `config/mt5_demo_profile.json` has `pilot_enabled=true`, `order_submission_enabled=true`, and the one-spread round-trip slippage assumption recorded. The exact account-scoped `demo_pilot_activation.csv` is `enabled=1` for DEMO/FBS-Demo. Algo Trading is on and the feed is fresh. The current published intent remains WAIT with no entry plan, so no order was sent. The latest EA load recorded in the MT5 Experts log (23:19 local) used `Enabled=false` and `KillSwitch=true`, matching safe source defaults. The active chart must have execution enabled and the kill switch cleared in EA Properties before an order can be sent; desktop control could not reach that MT5 window. Market execution ignores request deviation, so the one-spread cost assumption is not a hard fill cap. Backup: `data/backups/demo_profile_activation_20261229/`.

**EA input activation verified (2026-12-29 00:52 WITA):** A fresh MT5 Experts log line confirms `Enabled=true KillSwitch=false` on the loaded EA instance. The platform log confirms terminal Algo Trading enabled. Dashboard and intent file still report WAIT with no candidate/plan; no order was sent. The EA can process valid intents for either allowlisted symbol (BTCUSD or XAUUSD) from its single chart instance.
