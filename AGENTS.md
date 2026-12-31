# AGENTS.md

## Project purpose
Multi-Market Research Desk: multi-market analysis and visualization. Stage 12 prospective research validation is active. The future execution target is AI-assisted automatic order entry through MT5, progressing from demo to a separately gated real-account stage. Real-account order placement is not available until Stage 14 acceptance and a distinct final activation.

## Architecture boundaries
- `analysis/` — Track A multi-timeframe analyst (mtf, swings, structure, aoi, state, continuation, reversal, transition, warnings, opportunity, snapshot, svgchart, stage8).
- `forward/` — Track B forward OHLCV collector and manifest.
- `market_data/` — storage, loaders, dataset hashing/metadata.
- `tests/` — stdlib `unittest`.
- `mt5/` — MQL5 research visualization indicator and separately isolated execution components. Keep order functions out of the visualization indicator; demo and real-account modes must be independently gated.
- `execution/` — isolated order authorization and broker adapters. Demo and real-account modes remain independently disabled until their respective acceptance gates and activation.

## Safety restrictions
- No real-account order may be sent during research or demo stages. Real execution remains hard-disabled until Stage 14 acceptance is complete and the user has separately activated the reviewed live configuration.
- MT5 DEMO may begin with a separately labeled, bounded Stage 13 diagnostic pilot before the 30-day Stage 12 strategy gate finishes. The pilot is not a strategy pass and cannot qualify LIVE. Before any demo order, require exact DEMO mode/server/currency and an allowlisted account, exact BTCUSD/XAUUSD allowlist, fresh broker profile/closed candles/quote, validated contract and fill settings, deterministic entry/SL/TP plan, min-volume cost-aware sizing within risk and margin caps, one-position and daily-loss caps, duplicate/idempotency protection, audit journal, reconnect handling, and a working kill switch. If any check fails, no order is sent. Actual demo order submission remains disabled until the adapter is implemented and reviewed and the user explicitly activates the concrete DEMO profile.
- Demo execution must verify account mode is DEMO and fail closed on unknown or real mode. Live execution, when Stage 14 is reached, must independently verify REAL mode and exact account identity against an allowlist, and fail closed otherwise. Never let a mode toggle silently route between demo and real accounts.
- Both modes require strict broker-symbol and account allowlists, explicit risk/volume/position/daily-loss caps, stale-data and duplicate-order rejection, idempotent order handling, auditable decisions, reconnect safeguards, and an immediate kill switch. For the $10 FBS DEMO profile, the user set 10% per-trade risk ($1 at $10 equity) and, on 2026-12-30, raised the hard daily-loss cap to $10 USD (100% of the $10 reference balance) when enabling Sniper Scalper auto DEMO entry. The fixed-dollar cap is checked against the USD account's daily net loss, so reaching $10 blocks further entries for that day. Sniper Scalper XAUUSD 1.01 carries the same isolated DEMO auto-entry rules (own journal `sniper_xau_events.csv`, shared account-wide $10 daily cap). Sniper Zone Reaction 1.02 (BTCUSD/XAUUSD) applies the same DEMO-only gates with its own journal `sniper_zone_reaction_events.csv`, magic 20261232, fixed `InpRewardRisk=2.0` TP multiple, and the shared account-wide $10 daily cap. This is isolated to `config/mt5_demo_profile.json` and does not change generic research/paper defaults or grant order permission. Live mode defaults OFF and requires a distinct final activation after the complete configuration and validation evidence are presented. Broker or account changes require revalidation.
- Local Qwen/Ollama may analyze deterministic evidence and return a structured advisory/intent such as `WAIT`, `SKIP`, or `ENTRY_CANDIDATE`. It must never call broker order functions or bypass deterministic market intelligence, Stage 10 planning, risk management, or execution authorization. For the Stage 13 DEMO pilot it may add a post-trade annotation after closure; deterministic execution/fill/cost/P&L facts are the source of truth, annotations are append-only, and model output cannot change strategy or trade limits by itself. Only an isolated deterministic adapter may translate a fully validated intent into an order under the currently activated DEMO mode. No mandatory paid API usage; no model/runtime installation or downloads unless separately authorized.
- The current Stage 12 frozen BTC/USDT cohort does not establish readiness for broker BTCUSD or XAUUSD. Each exact broker symbol and strategy needs independent contract, feed freshness, cost, sizing, demo, and live-readiness validation; no claims of profitability may substitute for these gates.
- Do not modify frozen hypotheses or access sealed holdout data.
- Do not inspect `.screenshots/.tmp`.
- Do not regenerate or modify historical datasets/metadata or forward datasets.
- No Git repository: use SHA-256 checks and create backups before authorized changes.

## Future deployment direction
- Targets: macOS ARM64/x86_64, Windows x86_64, Linux x86_64, Linux ARM64 where supported; current dev macOS Apple Silicon M2 Pro; future dedicated Mini PC only after independent validation.
- Keep trading core OS-independent, isolate broker adapters, use portable paths/config/logging/formats, plan cross-platform automated tests; prefer native installation without Docker; local browser dashboard with secure local access.
- Planned milestones: Stage 11A (Local AI, read-only analysis), Stage 11B (Cross-platform runtime and dashboard), Stage 12A (automated installation), Stage 13 (gated MT5 DEMO automation), Stage 14 (separately gated MT5 real-account readiness and activation), Stage 15 (Mini PC deployment). Preserve independent validation; real-account execution stays disabled until Stage 14 and its distinct activation.

## Protected files (never modify without explicit approval)
`strategies/*`, `risk/manager.py`, `core/config.py`, `config/settings.json`, `execution/*`, `backtest/*`, Stage 4 holdout artifacts, Stage 7 frozen artifacts, historical datasets and metadata, existing forward datasets.

## Test commands
- Targeted: `.venv/bin/python -m unittest tests.<module> -v`
- Full suite: `.venv/bin/python -m unittest discover -s tests -t .`
- Baseline: 326 tests OK (270 original + 10 stage8 analysis + 46 stage8 mtf sync).

## Required development workflow
1. Read `data/development_state.md` first.
2. Read only relevant files.
3. Make small isolated changes; back up authorized implementation files.
4. Run targeted tests, then full suite.
5. Verify protected hashes.
6. Update `data/development_state.md` before stopping.

## Persistent context
- `data/project_vision.md` — final product vision vs implemented features.
- `data/development_roadmap.md` — stages, profiles, status.
- `data/development_state.md` — current state.
- `data/stage8_phase_b_report.md`, `data/stage8_phase_b1_remediation_report.md` — reports.
