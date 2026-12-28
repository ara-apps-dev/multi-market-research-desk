# Development Roadmap

Status reflects verified repository state on 2026-12-27. No stage beyond Stage 8 is authorized.

## Stage 8 — Market Intelligence Foundation (complete)
| Phase | Scope | Status |
|---|---|---|
| A | Repository audit | COMPLETE (`data/stage8_resume_audit.md`) |
| B | MTF synchronization tests (`tests/test_stage8_mtf_sync.py`, 46 tests) | COMPLETE (`data/stage8_phase_b_report.md`) |
| B.1 | Defect remediation B1 (`normalize_ohlcv`) and B2 (`_resolve_breakout`) | COMPLETE (`data/stage8_phase_b1_remediation_report.md`) |
| C.1 | Market-structure validation (`tests/test_stage8_structure.py`, 61 tests) | COMPLETE — accepted in final Phase C review; all 15 areas pass |
| C.2 | Multi-timeframe AOI mapping validation (`tests/test_stage8_aoi.py`, 70 tests) | COMPLETE (`data/stage8_phase_c2_report.md`); Areas A–H validated, F (explicit cross-TF confluence) NOT_IMPLEMENTED — Stage 9 scope |
| C.3.1 | Market State Engine (`tests/test_stage8_state.py`, 25 tests; `analysis/state.py` `2af70573…ac93`) | COMPLETE — R1.3 final acceptance 2026-12-27 (`data/stage8_phase_c3_1_final_report.md`); batches 1–4, R1.1 reproduction, R1.2 temporal remediation; no blocking temporal defect |
| C.3.2 | Continuation Engine (`tests/test_stage8_continuation.py`, 26 tests; `analysis/continuation.py` `f146c5d0…15086`) | COMPLETE — final acceptance 2026-12-27 (`data/stage8_phase_c3_2_final_report.md`); batches 1–5, R1 temporal remediation; targeted 26 tests OK, full suite 511 tests OK |
| C.3.3 | Reversal Engine | COMPLETE — final acceptance 2026-12-27; 10 reversal tests, 521 full regression. Report `data/stage8_phase_c3_3_final_report.md` |
| C.3.4 | Transition Engine | COMPLETE — H1 confirmation and temporal contract, 8 targeted tests and 529 regression tests OK |
| C.3.5 | Hysteresis and temporal correctness | COMPLETE — Batches 1–3 and scoped acceptance, 539 full regression tests OK. |
| C.3.6 | Multi-timeframe integration | COMPLETE — H1 direction, confirmed transition, conflict capping and snapshot propagation; 545 full tests OK |
| C.3.7 | Phase C.3 final regression and acceptance | COMPLETE — 144 targeted, 545 full, 16/16 protected; report `data/stage8_phase_c3_final_report.md` |
| C (overall) | Market analysis validation and integration | COMPLETE — C.1/C.2/C.3 accepted; 275 targeted and 545 full tests OK. Report `data/stage8_phase_c_final_report.md` |
| D | Forward collector validation (`tests/test_stage8_forward.py`) | COMPLETE — 16 forward tests and 561 full regression OK. Report `data/stage8_phase_d_validation.md` |
| E | Consolidated Stage 8 regression (`data/stage8_test_report.md`) | COMPLETE — 291 offline Stage 8 tests, 561 full and 16/16 protected OK |
| F | MT5 documentation and installation (`mt5/README_MT5.md`, `mt5/install.sh`) | COMPLETE — native compile 0 errors/0 warnings; isolated install verified. Report `data/stage8_phase_f_validation.md` |
| G | End-to-end verification | COMPLETE — synthetic CLI-to-bridge, native chart rendering, and automatic snapshot refresh verified. Report `data/stage8_phase_g_validation.md` |

### Stage 9 requirements surfaced by Phase C.2
- Explicit cross-timeframe AOI confluence: overlap detection, multi-TF alignment/confluence scoring, cross-TF conflict detection, aggregation output for setup validation.
- Snapshot `aois` cap (10/TF) is display/serialization truncation; confluence consumers must read full `AOIReport` maps (or accept the cap).

### Phase C.3 readiness
- Phase C.2 COMPLETE; full suite 460 tests OK; protected/production hashes verified.
- Phase C.3.1 (Market State Engine) COMPLETE — R1.3 final acceptance 2026-12-27: targeted 25 state tests OK,
  full suite 485 tests OK, protected hashes 16/16 OK; `analysis/state.py` `2af70573…ac93`,
  `tests/test_stage8_state.py` `b75a1186…fea0`; report `data/stage8_phase_c3_1_final_report.md`; scope
  `data/stage8_phase_c3_scope.md`.
- Phase C.3.2 (Continuation Engine) COMPLETE — final acceptance 2026-12-27: targeted 26 continuation tests OK,
  full suite 511 tests OK, protected hashes 16/16 OK; `analysis/continuation.py` `f146c5d0…15086`,
  `tests/test_stage8_continuation.py` `b263e25e…c8ef`; report `data/stage8_phase_c3_2_final_report.md`; scope
  `data/stage8_phase_c3_scope.md`.
- Phase C.3.3 (Reversal Engine) COMPLETE — Batches 1–2, R1 and acceptance. Targeted 10 OK, full suite 521 OK, protected 16/16 OK.
- Phase C.3.4 (Transition Engine) COMPLETE — targeted 8 OK, full suite 529 OK, protected 16/16 OK.
- Phase C.3.5 Batch 1 complete — warning/opportunity temporal evidence, 533 full regression tests OK. Batch 2 validated closed-candle evidence and consecutive-candle hysteresis (536 full regression). Batch 3 validated rolling H1 cooldown (539 full regression); C.3.5 COMPLETE.
- Phase C.3.6 COMPLETE — multi-timeframe integration, 83 targeted tests and 545 full regression tests OK.
- Phase C.3.7 COMPLETE — final acceptance closed Phase C.3. Stage 8 Phase D is next.

### Stage 8 acceptance criteria (global)
- All Stage 8 tests deterministic, synthetic fixtures, no network.
- Full suite passes with no unexpected failures, no errors, no expected failures.
- Protected files and historical data unchanged (SHA-256).
- Live/paper/ML/execution remain disabled.

## Stage 9 — Multi-Timeframe Sniper Engine (complete, research)
AOI confluence, M5 setup validation, M1 trigger detection, entry quality, invalidation, expiration and candidate identity are exported as research evidence. See [Stage 9 entry review](stage9_entry_review.md).

## Stage 10 — Trade Planning Engine (complete, research)
Dynamic risk sizing, one to three allocations, structural SL, TP1–TP3, break-even and explicit broker constraints are available through the read-only research CLI. See [Stage 10 and Qwen handoff](stage10_11a_research.md).

## Stage 11 — Position Management Simulation (research simulator implemented)
Hypothetical position lifecycle, partial exits, TP/BE/stop management, execution cost modeling. Depends on Stage 10.

## Stage 11A — Local AI Integration and Benchmarking (in progress)
Local inference without mandatory paid API usage; Ollama as initial runtime candidate; runtime-independent provider abstraction; optional llama.cpp/acceleration; hardware detection; configurable model selection (no permanent hardcoded default); pinned versions and integrity checks; local cache; download resume; configurable timeouts; structured validated outputs; CPU fallback. Benchmark accuracy, latency, memory, reliability against deterministic baseline. AI never bypasses deterministic intelligence/risk/execution gates and never submits broker orders. The read-only Q&A slice uses Stages 9 and 10 directly; position lifecycle explanations depend on Stage 11. Local protocol tests and real Qwen3 4B inference passed. Initial 6-question check covered expected topics; broader benchmarking remains open.

## Stage 11B — Cross-Platform Runtime and Dashboard (local workspace available)
Cross-platform core (macOS ARM64/x86_64, Windows x86_64, Linux x86_64/ARM64 where supported); execution adapter isolation; portable paths/config/logging/data formats; cross-platform tests. Local browser dashboard: robot status, MTF charts/AOIs, market state, setup status, AI analysis, model management, risk config, SL/TP/BE and position monitoring, logs/diagnostics, hardware monitoring; secure local access. Depends on Stage 11A.

## Stage 12 — Independent Research Validation (broker-specific cohort required)
The previously frozen public BTC/USDT Kraken cohort is preserved as historical research and is not evidence for this user's MT5 BTCUSD. Its observer is stopped. BTCUSD and XAUUSD require separate prospective cohorts using the exact broker feed, strategy, contract, and execution-cost assumptions before either symbol can clear the research gate. Broker validation and permission gates remain separate. See [Stage 11 and 12 validation](stage11_12_forward_validation.md) for the archived BTC/USDT protocol only.

## Stage 12A — Automated Installation and Deployment Testing (future)
Native automated installers for macOS/Windows/Linux: hardware/OS detection, Python environment, pinned dependencies, AI runtime install/verify, model download, config init, diagnostics, start/stop commands; optional OS-native service deployment; Docker not required. Cross-platform automated deployment tests. Depends on Stage 11B.

## Stage 13 — MT5 DEMO Diagnostic Pilot (in preparation)
The user has requested a direct, bounded DEMO trial before the long prospective strategy gate finishes. This is a diagnostic pilot, not a strategy pass, profit claim, or authorization for REAL trading. Historical tests and Stage 12 prospective validation continue in parallel and remain required for strategy acceptance and any future LIVE consideration.

The pilot can only submit a DEMO order after an isolated deterministic adapter is implemented and reviewed, the exact FBS-Demo account identity/mode and BTCUSD or XAUUSD contract are allowlisted, exporter and quote/candle freshness pass, the entry plan has valid broker-rounded SL/TP and cost-aware min-volume sizing, and all operational guards pass. Guards include one concurrent position, daily loss/drawdown caps, stale and duplicate rejection, idempotent submission, complete order lifecycle journal, reconnect protection, and a tested kill switch. If broker minimum volume, spread, SL distance, commission or slippage cannot fit the active risk budget, the pilot skips that setup. User activation applies to the reviewed DEMO profile only; REAL remains hard-disabled.

The user set per-trade risk to 10% ($1 at $10 equity) and the DEMO daily-loss stop to a fixed $5 USD. The EA blocks further entries once today's net loss reaches $5; minimum-lot stop risk plus costs must still fit the remaining daily budget. The pilot records deterministic signal, request, broker response, fills, costs, exits and P&L. After closure, local Qwen/Ollama may append an explanatory failure/success classification and lessons with model/version and evidence references. It cannot rewrite numeric facts or alter strategy parameters; any strategy change requires review and a new frozen version.

**Current status:** isolated `DemoPilotEA` and deterministic intent/journal services are implemented; Qwen post-close annotation runs only on closed pilot events. The EA has two disabled switches, a disabled local activation file, exact DEMO login/server/mode checks, one-instance locking, one open position, no daily order-count cap, a $5 USD daily-loss stop and 10% per-trade cap, stop/risk/margin/spread/freshness/idempotency checks, and no REAL route. Broker commission remains unverified, current intent is WAIT, terminal Algo Trading is false, and explicit pilot activation remains OFF. No order has been sent. See `data/stage13_demo_pilot.md`.

## Stage 14 — Controlled Real-Account Readiness (blocked)
Real-account orders remain hard-disabled until every applicable gate below is documented and accepted. Reaching this stage means readiness review, not automatic permission to trade.

- Stage 12 independent prospective validation passes for the exact strategy and instrument; the current BTC/USDT cohort does not qualify BTCUSD or XAUUSD.
- Stage 13 demo acceptance passes on the intended broker and exact account symbols, with enough observations to assess fills, rejects, spread, slippage, commissions, margin, reconnects, and order lifecycle.
- A deterministic risk/execution review confirms explicit limits for per-trade risk, exposure, positions, daily loss, and emergency stop; missing user risk parameters must be set before activation, never guessed by the model.
- Live account identity and REAL mode are positively verified against an allowlist; unknown, demo, changed, or mismatched accounts fail closed. Live mode defaults OFF and cannot be enabled by model output or a dashboard status label.
- Stale-data, duplicate/idempotency, partial-fill, reject, reconnect, clock, audit-log, and kill-switch behavior pass acceptance. Broker/account/symbol changes trigger revalidation.
- Qwen/Ollama only emits a schema-validated advisory intent. A deterministic adapter independently rechecks freshness, setup, sizing, risk, account, and authorization before any broker call.
- The user reviews the concrete broker/account/symbol/risk configuration and evidence, then provides distinct final authorization to activate live mode. No policy or code change alone is that activation.

## Stage 15 — Dedicated Mini PC Deployment and Monitoring (future)
Continuous operation on dedicated Mini PC, subject to independent validation and the same demo/live gates. Includes installation/update/migration path, health/resource monitoring, and safe startup/shutdown. Deployment does not relax account-mode checks or activation requirements. Depends on Stage 12A and the relevant Stage 13/14 acceptance for the chosen mode.
