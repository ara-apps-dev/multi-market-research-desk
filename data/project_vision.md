# Product Vision — Multi-Market Research Desk

This document describes the final product vision. It is NOT a description of implemented features. Everything below is a future requirement unless marked implemented.

## Final product
Intelligent multi-timeframe market analyst and sniper trading robot. It must prioritize selectivity and risk control over trade frequency and may wait without opening any position.

## Timeframe roles (future)
- **H1:** primary market context — trend, major structure, swing highs/lows, support/resistance, liquidity areas, trend strength/weakening, continuation/reversal context.
- **M15:** intermediate context — AOIs, pullbacks, continuation setups, reversal warnings, breakout/retest areas, liquidity areas.
- **M5:** setup validation — local structure, BOS/CHoCH, liquidity sweeps, rejection, setup confirmation/invalidation, refined AOIs.
- **M1:** sniper entry — microstructure, local AOIs, entry timing, trigger candles, micro BOS/CHoCH, liquidity sweeps, rejection, entry invalidation.
- All four timeframes maintain their own AOI maps. M1 noise must not override higher-timeframe context without an explicitly documented structural transition.

## Sniper engine (future, Stage 9)
AOI confluence, price proximity, continuation/reversal/pullback/breakout-retest setups, M5 validation, M1 confirmation, entry quality (not a calibrated probability), setup expiration/invalidation, duplicate signal prevention, timeframe conflict detection, late entry detection, spread/volatility warnings, risk-reward validation. Analytical states: WAIT, NO_TRADE, SETUP_DETECTED, WAIT_FOR_CONFIRMATION, ENTRY_READY, INVALIDATED. Not broker commands.

## Trade planning (future, Stage 10)
Dynamic position sizing with one to three position allocations depending on equity, margin, risk budget, SL distance, broker constraints (minimum volume, volume step, contract size, tick size/value, spread, commission, slippage, account currency/type). Never increase total setup risk for more positions; one aggregate risk budget per setup; NO_TRADE if minimum volume exceeds budget; never round volume upward violating risk budget.
- **SL:** structural invalidation, relevant swings, AOI invalidation, volatility/execution buffers. Never widen SL to avoid a loss.
- **TP:** single TP; TP1–TP2; TP1–TP3, based on structure, liquidity, opposing AOIs, R:R constraints.
- **BE:** configurable, based on actual entry price, spread, commission, estimated closing costs, broker constraints. Moving SL to entry does not guarantee zero net loss.
- **MT5 accounts:** distinguish hedging (separate positions) and netting (aggregated positions/partial exits).

## MT5 integration
MQL5 visualization indicator reading bridge files. Future position management must consider account type. No trading functions in the indicator.

## Research and execution safety gates
- Current mode: research/analysis/visualization only. Live, paper, ML, and order execution disabled.
- Stages 6–7 did not establish credible trading edge. The Sniper Engine is a new research hypothesis, not a proven strategy.
- Paper trading blocked until independent validation and explicit user approval. Live trading blocked until all safety gates and explicit user approval.
- Sealed Stage 4 holdout must remain sealed; frozen Stage 7 hypotheses must not be modified.

## Local AI (future; never bypasses safety)
- Local inference without mandatory paid API usage; Ollama as initial runtime candidate; runtime-independent provider abstraction.
- Optional llama.cpp and platform-specific acceleration; automatic hardware capability detection; CPU fallback where practical.
- Configurable model selection (no hardcoded permanent default), model version pinning and integrity verification, automatic download during authorized installation, persistent local cache, download resume/recovery, configurable inference timeouts.
- Structured and validated AI outputs; benchmark accuracy, latency, memory, reliability; evaluate AI-assisted decisions against a deterministic baseline. Do not claim profitability improvement without independent evidence.
- Local AI must not bypass deterministic market intelligence, trade planning, risk manager, or execution authorization. AI must never submit broker orders.

## Deployment and cross-platform (future)
- Easy install, configure, run, update, migrate. Current dev: macOS Apple Silicon M2 Pro; future dedicated Mini PC for continuous operation after successful independent validation.
- Targets: macOS ARM64/x86_64, Windows x86_64, Linux x86_64, Linux ARM64 where supported.
- Keep Python trading core independent of OS APIs; isolate broker integration behind execution adapters; do not assume identical MetaTrader 5 native support across platforms; use portable paths/config/logging/data formats; plan cross-platform automated tests.
- Automated installation for macOS/Windows/Linux: hardware/OS detection, Python environment, pinned dependencies, AI runtime install/verify, model download, config init, diagnostics, start/stop commands. Prefer native installation; Docker not required. Optional OS-native service deployment.

## Local dashboard (future)
Local browser-based dashboard: robot status; H1/M15/M5/M1 charts and AOIs; market state; sniper setup status; AI analysis/explanations; local model management; risk config; SL/TP1–TP3/BE monitoring; position monitoring; logs/diagnostics; hardware resource monitoring. Secure local access by default.

## Implemented today (Stage 8 scope only)
Track A analysis modules in `analysis/` (MTF sync, swings, structure, AOI, state, continuation, reversal, transition, warnings, opportunity, snapshot, SVG chart, orchestrator) and Track B forward collector/manifest in `forward/`. Tests: 460 passing. No execution, no ML, no live/paper trading. Local AI, cross-platform deployment, and dashboard above are future requirements, not implemented.
