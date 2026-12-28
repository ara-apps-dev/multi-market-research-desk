# Stage 8 — Phase C.2 Checkpoint 3 Validation Report (AOI Areas E/F/G/H)

Date: 2026-12-24
Scope: Validation of `analysis/aoi.py` (and its MTF/snapshot/opportunity consumers) for Areas E, F, G, H
Status: **Checkpoint 3 COMPLETE** (Checkpoint 4 pending)
Mode: research / analysis / visualization only (live, paper, ML, execution disabled); production code unchanged (read-only)

## 1. Summary

| Item | Result |
|---|---|
| Test module | `tests/test_stage8_aoi.py` |
| Tests before Checkpoint 3 | 46 (Checkpoints 1–2) |
| Tests after Checkpoint 3 | 70 (+24 new: 5 classes) |
| Targeted run | `.venv/bin/python -m unittest tests.test_stage8_aoi` → **70 tests OK** |
| Full suite | `.venv/bin/python -m unittest discover -s tests -t .` → **460 tests OK**, 0 failures, 0 errors |
| Production code | Unchanged — `analysis/aoi.py` `33917fb7…c62a`, `analysis/structure.py` `fe08a422…3dd2`, `analysis/swings.py` `2e0c77c5…d52cf` verified |
| Protected files | Verified unchanged (see `data/development_state.md` baselines) |
| Blocking defects | None |

## 2. Area E — Multi-timeframe mapping (6 new tests)

Classes: `AOIMultiTimeframeMappingTests` (2), `AOIMultiTimeframePipelineTests` (4).

- **Independent per-TF map, TF-scoped identity:** the same OHLCV rescaled onto each `MTF_TIMEFRAMES` grid (`1h`, `15m`, `5m`, `1m`) yields `report.timeframe == tf`; zone geometry (`lower`/`upper`/`mid`/`status`/`touch_count`/`freshness`) is identical across TFs, while identity is TF-scoped (`<tf>-<TYPE>-<created_at>-<index>`) and `strength_score` differs by `TF_WEIGHT` (85/80/75/70 for the demand fixture — strictly decreasing in `MTF_TIMEFRAMES` order).
- **Pipeline independence:** `run_analysis` on a 300-bar synthetic multi-TF forward dataset builds an independent `AOIReport` per TF with `set(result.aois) == set(MTF_TIMEFRAMES)`. Zone totals 23/14/15/8; active totals 16/12/11/6; active counts by type:
  - `1h`: BREAKOUT_RETEST 4, LIQUIDITY 2, POTENTIAL_REVERSAL 1, RESISTANCE 8, SUPPORT 1
  - `15m`: BREAKOUT_RETEST 3, LIQUIDITY 2, PULLBACK_CONTINUATION 1, RESISTANCE 3, SUPPORT 3
  - `5m`: BREAKOUT_RETEST 2, PULLBACK_CONTINUATION 1, RESISTANCE 3, SUPPORT 5
  - `1m`: BREAKOUT_RETEST 5, RESISTANCE 1
- **IDs unique and TF-scoped:** all zone IDs are globally unique, 4 `-`-separated parts `(tf, type, created_at, enumeration index)`.
- **Snapshot mapping:** `MAX_AOIS_PER_TF == 10`; snapshot layout is `[1h]*10 + [15m]*10 + [5m]*10 + [1m]*6`; each TF projection equals `report.active()[:cap]` in order; compact zone keys are exactly `{timeframe,id,type,bias,lower,upper,mid,strength_score,status,touch_count}`; no `INVALIDATED` zones are emitted.
- **Diagnostic consistency:** `diagnostic["aoi_counts"][tf]` equals per-TF active type counts; snapshot count per TF equals `min(len(active), 10)`; snapshot `timeframes` covers all four TFs.

## 3. Area F — Multi-timeframe confluence capability inspection (6 new tests)

Class: `AOIConfluenceCapabilityTests`.

- **No dedicated confluence module exists:** `importlib.util.find_spec("analysis.confluence") is None`; no `*confluence*` file in `analysis/`; `analysis/aoi.py` exposes no confluence attribute. No confluence score/aggregation is implemented or implied.
- **Existing cross-TF behavior is per-TF `nearest()` scans only:** `opportunity` and `warnings` both import/use `.nearest(` with `MAX_AOI_DISTANCE_ATR == 2.5`. Other consumers use the same primitive with narrower limits (`warnings` HTF check 0.75 ATR, `reversal` 1.0 ATR, `continuation` 2.5 ATR).
- **Selection contract:** `opportunity._select_zone` scans `15m → 5m → 1h` and picks the strictly smaller `_distance`; a nearer lower-TF zone beats a farther higher-TF zone regardless of `strength_score`; ties keep the first scanned TF (strict `<`); unknown direction or out-of-range distance returns `None`; `_distance` is 0 inside `[lower, upper]` else the gap to the nearest edge.
- **Target contract:** `_target_zones` uses opposite-bias zone edges (`lower` for UP, `upper` for DOWN), rounds to 8 decimals, dedupes, and returns at most 2 targets; empty map returns `[]`.
- **Assessment:** the only existing "confluence" is positional convergence across per-TF maps in downstream selection (`opportunity`/`warnings`/`reversal`/`continuation`). No multi-TF agreement, score, or confirmation layer exists. Tests lock the current capability; they do not add algorithms.

## 4. Area G — Temporal correctness / as-of reproducibility (6 new tests)

Class: `AOITemporalCorrectnessTests`.

- **Documented first-visible latency (fixtures):** first prefix length with ≥1 zone = `equal_highs 19`, `equal_lows 19`, `demand 24`, `supply 24`, `breakout_retest 26`, `pullback 21`, `potential_reversal 16`, `used_support 19`, `invalidated_demand 24`; prefix `first-1` is empty.
- **Pullback lifecycle:** pullback appears transiently at L=21 as `BREAKOUT_RETEST`, disappears L=22–23 (prefix-tail recomputation), then a single `PULLBACK_CONTINUATION` exists for L=24..40 with `created_at == ts[L-1]`, freshness 0, band 99.584–101.0, touch 1/`TESTED` for L≤30 and touch 0/`FRESH` for L≥31.
- **Potential reversal evolution:** no zone at L=38; one zone L=39..45 with `created_at == ts[38]`, freshness `L-1-38` (0..6), touch 0/`FRESH`, `width_atr == 0.30`; bounds drift slightly as causal ATR changes (lower non-decreasing, upper non-increasing).
- **Causality and incrementality:** across all 9 fixtures and every prefix, per `(type, bias, created_at)`: `created_at <= ts[L-1]`; `freshness == (L-1) - created_index`; `touch_count` increments iff the new bar intersects the band and `L-1 >= created_index`; status follows the touch/close-breach formula. 0 violations.
- **Time-shift invariance:** a uniform +3-day shift leaves ATR and all geometry, strength, status, and touch counts unchanged; `created_at` shifts by exactly 3 days; only `created_at_utc`, `id`, and timestamps embedded in `source_event` change accordingly. Holds for all 9 fixtures at 1h and for the rescaled demand fixture on all four TFs.

## 5. Area H — Determinism & edge cases (6 new tests)

Class: `AOIDeterminismEdgeCaseTests`.

- **Volume independence:** alternating NaN/9999 volume produces byte-identical zones JSON for all 9 fixtures.
- **Open-column non-independence (documented observation, not a defect):** `open` affects leg zones (`analysis/aoi.py::_leg_zones` uses the first-bar `open`; observed for `potential_reversal`). Tests document this so future changes are noticed.
- **Empty frame:** for each TF, empty OHLCV yields `structure.atr == 0.0`, empty report (`zones == []`, `active() == []`), `nearest(...) is None`, and summary `{timeframe, display_timeframe, atr: 0.0, zones: 0, active: 0, counts: {}}`.
- **Short history:** 6 bars yield `atr == 0.0`, no swings, and no zones on every TF (no fabricated zones).
- **Determinism under interleaving:** repeated calls in reversed TF order reproduce identical per-TF zones JSON.
- **ID format across fixtures/TFs:** 4-part IDs align with TF, type, `created_at`, and zone enumeration index. On `1m`, equal-highs/equal-lows fixtures produce no zones because `PIVOT_K["1m"] == 6` leaves only one confirmed swing (documented in test; `potential_reversal` still produces zones on all four TFs).

## 6. Observations (no production change)

1. **Prefix-tail recomputation** of pullback and potential-reversal zones changes `(type, bias, created_at)` across prefixes; this is accepted behavior from Phase C.1 and handled in tests by keying on `(type, bias, created_at)` and asserting causality rather than constancy.
2. **ATR drift** across prefixes slightly moves ATR-derived zone bounds; tests assert monotonic edges and exact values at measured prefixes.
3. **No confluence module** — Area F confirms capability is per-TF `nearest()`. Any future confluence layer would be new functionality requiring separate authorization.
4. **`open` dependence in leg zones** — documented; `volume` is independent.

## 7. Files changed

- `tests/test_stage8_aoi.py` — 46 → 70 tests (SHA-256 `e202ab71c1a7604442918adedbf11656238226c5ab3c3c0a098f0d6524a5b539`); backup snapshot at `data/backups/phase_c2_20261224/test_stage8_aoi.py.bak` with matching `.sha256`.
- `data/stage8_phase_c2_ckpt3_report.md` (this report, new).
- `data/development_state.md`, `data/development_roadmap.md`.
- Production files: **none modified**.

## 8. Next

Checkpoint 4 — full regression, protected/production hash verification, and Phase C.2 final summary.
