# Stage 8 — Phase C.2 Multi-Timeframe AOI Mapping Validation — Final Report

Date: 2026-12-24
Scope: Phase C.2 validation of `analysis/aoi.py` and its MTF/snapshot/opportunity consumers (Areas A–H)
Status: **COMPLETE** — all implemented in-scope contracts validated, no blocking defects
Mode: research / analysis / visualization only (live, paper, ML, execution disabled); production code unchanged (read-only)

## 1. Summary

| Item | Result |
|---|---|
| Test module | `tests/test_stage8_aoi.py` (70 tests, 11 classes) |
| Checkpoints | 1–3 COMPLETE; Checkpoint 4 (final verification) COMPLETE |
| Targeted run | `.venv/bin/python -m unittest tests.test_stage8_aoi -v` → **70 tests OK** |
| Full suite | `.venv/bin/python -m unittest discover -s tests -t .` → **460 tests OK**, 0 failures, 0 errors, 0 expected failures (reused — no test or implementation changes after Checkpoint 3) |
| Production code | Unchanged (all recorded SHA-256 baselines match) |
| Protected files | Unchanged (SHA-256 + no files modified on 2026-12-24) |
| Blocking defects | None |
| Explicit cross-TF AOI confluence | **NOT_IMPLEMENTED** (future Stage 9 requirement) |

Related reports: `data/stage8_phase_c2_ckpt3_report.md` (Areas E–H detail), `data/stage8_phase_c1_report.md`.

## 2. Coverage matrix (Areas A–H)

| Area | Scope | Status | Evidence |
|---|---|---|---|
| A | AOI detection | **PASS** | `AOIDetectionTests` (10), `AOIFixtureValidityTests` (1): all 8 implemented zone types generated (`DEMAND`, `SUPPLY`, `SUPPORT`, `RESISTANCE`, `LIQUIDITY`, `PULLBACK_CONTINUATION`, `POTENTIAL_REVERSAL`, `BREAKOUT_RETEST`); bias contract; no fabrication on flat/zero-ATR/short/single-pivot/empty frames; liquidity from equal OHLCV levels only; potential reversal requires trend weakening |
| B | Geometry and identity | **PASS** | `AOIGeometryIdentityTests` (12): width clamp `0.10–2.5` ATR, SR cluster `0.25` ATR, retest band `0.15` ATR, liquidity band `0.10` ATR, merge rule (same type + overlap > 60%, keep higher score), zone sorting `(-strength_score, -created_at)`, 4-part ID format `{tf}-{type}-{created_at}-{index}`, optional fields contract |
| C | Lifecycle | **PASS** | `AOILifecycleTests` (10): `FRESH`(0) → `TESTED`(1–2) → `USED`(>2) → `INVALIDATED` on strict final-close breach (`close < lower - 0.20 ATR` for BULLISH / `close > upper + 0.20 ATR` for BEARISH); boundary strictness; touch counting only from `created_at`; evaluated on final close, not historical path |
| D | Nearest AOI contract | **PASS** | `AOINearestContractTests` (13): bias filter, predikat BULLISH `lower <= price` / BEARISH `upper >= price`, `max_distance_atr` inclusive boundary, skipped when ATR == 0, excludes INVALIDATED, minimum distance, tie-break to first active order, `_distance` helper |
| E | Independent multi-timeframe mapping | **PASS** | `AOIMultiTimeframeMappingTests` (2), `AOIMultiTimeframePipelineTests` (4): independent report per TF, TF-scoped identity, `TF_WEIGHT` strength (1h 20 / 15m 15 / 5m 10 / 1m 5), pipeline totals 23/14/15/8 zones and 16/12/11/6 active, snapshot cap 10/TF, diagnostic `aoi_counts` matches active maps |
| F | Multi-timeframe confluence | **NOT_IMPLEMENTED** (explicit cross-TF confluence) | `AOIConfluenceCapabilityTests` (6): no `analysis.confluence` module; the only existing cross-TF capability is per-TF `nearest()` scans (contract validation PASS; see §4) |
| G | Temporal correctness | **PASS** | `AOITemporalCorrectnessTests` (6): first-visible latency per fixture, pullback/potential-reversal prefix evolution, causal & incremental invariant (0 violations over 9 fixtures × all prefixes), time-shift invariance (all fixtures at 1h and demand fixture on all 4 TFs) |
| H | Determinism and edge cases | **PASS** | `AOIDeterminismEdgeCaseTests` (6): volume independence, documented `open` influence on leg zones, empty frame, 6-bar short history, deterministic interleaved calls, ID format across fixtures/TFs |

Classifications: PASS = implemented behavior validated; NOT_IMPLEMENTED = feature not present in production (not a defect).

## 3. Technical observations

### 3.1 M1 pivot confirmation latency (`PIVOT_K["1m"] == 6`)

`analysis/swings.py::detect_swings(df, k)`:
- requires `len(df) >= 2k + 1`;
- scans candidate pivot `i` in `[k, len(df) - k - 1]`;
- HIGH pivot requires `highs[i] == max(highs[i-k : i+k+1])` and strictly `> highs[i-1]` and `> highs[i+1]` (LOW symmetric);
- `confirmed_index = i + k`, `confirmed_ts = ts[i + k]`.

Therefore `PIVOT_K["1m"] == 6` means a 1m pivot requires **6 left-side and 6 right-side candles** (13-bar window). It cannot be emitted for bar indices `< 6`, and becomes causally available only at the close of bar `i + 6` — i.e. **6 candles of confirmation latency after the pivot bar**; earliest possible confirmation is bar index 12 (13th candle), minimum history 13 bars. Per-TF latency: `1h` 3 (min 7 bars), `15m` 4 (min 9), `5m` 5 (min 11), `1m` 6 (min 13). Test evidence: 6-bar frame yields no swings/zones on every TF; on `1m`, equal-highs/equal-lows fixtures produce no zone because only one swing is confirmed. Pivot parameters are unchanged.

### 3.2 Snapshot cap of 10 AOIs per timeframe

`analysis/snapshot.py:81` — `report.active()[:MAX_AOIS_PER_TF]` with `MAX_AOIS_PER_TF = 10`, in report order (strength then recency).

| Consumer | Affected by cap? | Detail |
|---|---|---|
| Visualization (`analysis/svgchart.py`) | No | renders `aoi.active()` from the full report |
| Snapshot serialization (`snapshot["aois"]`, `render_lines`) | **Yes** | serializes only top-10 active zones per TF; zones beyond the cap are omitted from the snapshot JSON/text |
| Diagnostic counts (`build_diagnostic` → `aoi_counts`) | No | computed from full `report.active()` per TF |
| Opportunity Engine inputs | No | `evaluate_opportunity` / warnings / continuation / reversal / transition receive the full `AOIReport` map before snapshot construction |
| Future analytical consumers reading `snapshot["aois"]` | **Yes** | would only see the truncated list unless they use `AnalysisResult.aois` |

Observed 300-bar synthetic pipeline: active 1h 16 → 10 serialized; 15m 12 → 10; 5m 11 → 10; 1m 6 → 6. This is **display/serialization truncation**, not analytical data loss: full reports remain available to all analysis modules and diagnostics. Snapshot-based consumers in Stage 9+ must read `AnalysisResult.aois` or accept the cap as a documented limitation.

### 3.3 AOI confluence — existing capability vs Stage 9 requirements

Currently supported (validated in `AOIConfluenceCapabilityTests`):
- Per-TF independent AOI maps.
- `opportunity._select_zone`: scans `15m → 5m → 1h` via `report.nearest(price, bias, max_distance_atr=2.5)`, picks strictly smallest `_distance`; tie keeps first scanned TF; `None` for unknown direction / no match.
- `opportunity._target_zones`: opposite-bias zone edges (`lower` for UP, `upper` for DOWN), rounded 8 decimals, deduped, max 2.
- Other per-TF `nearest()` scans: `warnings` HTF check 0.75 ATR, `reversal` 1.0 ATR, `continuation` 2.5 ATR.
- HTF alignment/conflict in `opportunity`/`continuation`/`warnings` uses `state.direction` and `state.bias` (H1/M15/M5), not AOI geometry.

Missing — **Stage 9 requirements** (future features, not defects):
1. Explicit cross-timeframe AOI **overlap** detection (geometric intersection of zones across TFs).
2. Multi-TF AOI **alignment/confluence scoring** (agreement of zone bias/structure across timeframes).
3. Cross-TF AOI **conflict** detection between opposing zones.
4. Confluence aggregation/output contract consumed by setup validation.

### 3.4 Fixture validity

- Existing test `AOIFixtureValidityTests.test_fixtures_have_valid_ohlcv_envelope_and_spacing` validates all 9 `_FIXTURES`: finite OHLCV, `high >= max(open, close)`, `low <= min(open, close)`, `high >= low`, `volume >= 0`, strictly increasing 1h spacing.
- Final verification additionally checked the 9 fixtures rescaled onto each TF grid (36 frames) plus 4 `make_ohlcv(300)` MTF synthetic frames (49 frames total): **0 violations** (geometry, finite values, non-negative volume, chronological ordering, uniform TF spacing).
- `_rescaled` only rewrites `timestamp`; geometry is inherited unchanged.

### 3.5 Other documented behaviors (not defects)

- Pullback and potential-reversal zones are recomputed from the prefix tail (keys change across prefixes); causal/incremental invariants hold with 0 violations.
- ATR drift across prefixes slightly moves ATR-derived bounds (monotonic edges verified).
- `open` affects leg zones (`analysis/aoi.py::_leg_zones` uses first-bar open); `volume` has no effect.
- `analysis/aoi.py::nearest()` predicate accepted and documented previously.

## 4. Validated vs unsupported capabilities

**Validated (implemented, in-scope):** AOI detection (8 zone types), geometry/clamp/merge, deterministic TF-scoped identity, lifecycle statuses and invalidations, `nearest()` contract, independent per-TF mapping, snapshot serialization/cap contract, diagnostic counts, per-TF selection/target behavior, causal/as-of prefix behavior, time-shift invariance, determinism, edge cases (empty/short frames), fixture validity.

**Unsupported / not implemented (explicit):** explicit cross-timeframe AOI confluence (overlap, alignment, conflict, scoring); no confluence module exists. Live/paper/ML/execution remain disabled. No sniper entries, position sizing, SL/TP/BE.

**Remaining limitations:** snapshot `aois` capped at 10/TF (display/serialization only); M1 pivot latency 6 bars; `open` column dependence in leg zones; no dedicated confluence layer.

## 5. Integrity verification

- Production/protected and test file hashes verified against recorded baselines (all match):
  - `analysis/aoi.py` `33917fb727f1f2f92bfdbe0c040422d85325bd436e9ce053c7d23181cc26c62a`
  - `analysis/structure.py` `fe08a422fcff07303be375a2b558de135aacac31983a30c98e73dfa3c9653dd2`
  - `analysis/swings.py` `2e0c77c5f0d07a4304176fe1c59dfce73591591f0ad331578cad9c96cd6d52cf`
  - `market_data/storage.py` `8fe9edcd4d7b7b5720b7089e824a1a11d5e99e9050f22ecd4e5948ac8f283a28`
  - `tests/test_stage8_analysis.py` `d2d31bfdb07df67e89c9c4d4cfd1073dd34e7c8ebac816d9e28030d2b70a1b99`
  - `tests/test_stage8_structure.py` `3d614231427e580b54511442d4381dad1fe51594518e30c24aeba76cc6d6be9b`
  - `tests/test_stage8_aoi.py` `e202ab71c1a7604442918adedbf11656238226c5ab3c3c0a098f0d6524a5b539` (matches backup snapshot in `data/backups/phase_c2_20261224/`)
  - Protected: `risk/manager.py` `b2d6ec58…bb06`, `core/config.py` `e1691434…30ad`, `config/settings.json` `caa974c8…a0e5`, `execution/broker.py` `702d88ef…86ab`
  - Backup baselines untouched: `data/backups/phase_c_20261222/aoi.py` `8229e175…756a`, `data/backups/phase_c1_20261224/test_stage8_structure.py.bak` `ceeb480b…7918`
- No files in `strategies/`, `backtest/`, `execution/`, `risk/`, `core/`, `config/`, `data/forward/` modified on 2026-12-24; historical dataset/meta, Stage 4/7 artifacts untouched (mtimes unchanged). Sealed holdout not accessed.
- New current baselines recorded for unchanged analysis modules: `continuation.py` `8a8191c8…6c72`, `mtf.py` `db75e0f3…b12`, `opportunity.py` `fa43e1ce…e8e98`, `reversal.py` `d8907818…e297`, `snapshot.py` `7aa7dfd7…caace`, `stage8.py` `6ea8f9a7…c9c1`, `state.py` `2e7972a1…4887`, `svgchart.py` `ec1bb112…0d8f`, `transition.py` `582c1d37…754d`, `warnings.py` `11ecd31f…846`.

## 6. Files changed in Phase C.2

- `tests/test_stage8_aoi.py` (new in Checkpoint 1; 70 tests; SHA-256 `e202ab71…b539`); backup snapshot `data/backups/phase_c2_20261224/test_stage8_aoi.py.bak` + `.sha256`.
- `data/stage8_phase_c2_ckpt3_report.md` (Checkpoint 3), `data/stage8_phase_c2_report.md` (this final report, new).
- `data/development_state.md`, `data/development_roadmap.md`.
- Production files: **none modified**.

## 7. Phase C.3 readiness

Phase C.2 is COMPLETE. All implemented in-scope contracts (Areas A–H) validated; explicit cross-TF confluence is confirmed NOT_IMPLEMENTED and recorded as Stage 9 scope, not a defect. Full suite 460 tests OK; protected/production hashes match. Ready to begin Phase C.3 upon explicit user authorization.
