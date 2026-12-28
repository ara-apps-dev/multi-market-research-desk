# STAGE 6 — MARKET REGIME & GROSS EDGE DISCOVERY

**RESEARCH ONLY — NOT VALIDATED FOR LIVE TRADING**

- Timeframe: `1h`
- Dev bars: 35039
- Periode: 1639324800000 -> 1765465200000 (epoch ms)
- Dev sha256: `3daaddab1bd523481f4c3fd43b7bf73ae612cb0d9f700b97a9223930feabb09c`

## 1. Audit repositori

- Production files dimodifikasi: `[]`
- Perilaku produksi berubah: `False`

**File diperiksa:**
- `main.py`
- `core/config.py`
- `core/paths.py`
- `core/timeframes.py`
- `market_data/storage.py`
- `market_data/resample.py`
- `backtest/engine.py`
- `backtest/metrics.py`
- `execution/broker.py`
- `risk/manager.py`
- `strategies/*.py`
- `research/strategy_research.py`
- `research/research_backtest.py`
- `research/research_walk_forward.py`
- `research/edge_isolation.py`
- `research/timeframe_research.py`
- `research/stage5.py`
- `tests/*.py`
- `data/stage5_diagnostic_report.json`

**Risiko look-ahead yang ditinjau:**
- Sinyal close t -> eksekusi open t+1 (dipertahankan).
- Fitur regime hanya rolling historis; warm-up dibuang (187 bar untuk konfigurasi ini).
- Forward return memakai next_open (default) sehingga tidak memakai close t untuk entry.
- Regime trade dipetakan ke bar keputusan t = entry bar - 1.
- Overlapping forward returns ditangani block bootstrap + HAC (Newey-West).

## 2. Verifikasi integritas data & isolasi holdout

| check | hasil |
|---|---|
| dev_hash_not_in_holdout_ledger | PASS |
| dev_end_before_holdout_start | PASS |
| no_duplicate_timestamps | PASS |
| timestamps_monotonic | PASS |
| no_invalid_ohlcv | PASS |
| bars_match_meta_dev_plus_holdout | PASS |

- Holdout dibaca: `False`
- Holdout bars (dari ledger): 8760
- Holdout sha256: `5c1d64d8b86a08c9d29370c9e629d7c13d6ff75eacd57761c0171570e5bda84a`
- Checks passed: `True`

## 3. Distribusi regime

Total 35039 bar; valid 34852; warm-up 187 (0.5337%).

| regime_label | bars | pct |
|---|---|---|
| trending_high_vol | 5425 | 15.5658 |
| trending_normal_vol | 5548 | 15.9187 |
| trending_low_vol | 1644 | 4.7171 |
| ranging_high_vol | 1092 | 3.1332 |
| ranging_normal_vol | 4928 | 14.1398 |
| ranging_low_vol | 4934 | 14.1570 |
| neutral_high_vol | 2573 | 7.3826 |
| neutral_normal_vol | 5767 | 16.5471 |
| neutral_low_vol | 2941 | 8.4385 |

**Flag (tidak saling eksklusif):**

| flag | bars | pct |
|---|---|---|
| trending | 12617 | 36.2017 |
| ranging | 10954 | 31.4300 |
| high_vol | 9090 | 26.0817 |
| low_vol | 9519 | 27.3126 |

## 4. Statistik transisi regime

| regime_label | runs | mean_bars | median_bars | max_bars |
|---|---|---|---|---|
| neutral_high_vol | 481 | 5.35 | 4.00 | 57 |
| neutral_low_vol | 501 | 5.87 | 4.00 | 42 |
| neutral_normal_vol | 943 | 6.12 | 4.00 | 53 |
| ranging_high_vol | 208 | 5.25 | 3.00 | 24 |
| ranging_low_vol | 503 | 9.81 | 5.00 | 73 |
| ranging_normal_vol | 668 | 7.38 | 4.00 | 40 |
| trending_high_vol | 505 | 10.74 | 7.00 | 79 |
| trending_low_vol | 250 | 6.58 | 4.00 | 36 |
| trending_normal_vol | 713 | 7.78 | 5.00 | 50 |

Jumlah transisi antar regime valid: 4771.

## 5. Forward return

**Seluruh bar valid (next_open):**

| horizon | n | mean% | median% | pct_pos | ci_low | ci_high | evidence |
|---|---|---|---|---|---|---|---|
| 1 | 34851 | 0.0034 | 0.0044 | 50.64 | -0.0018 | 0.0090 | positive_not_significant |
| 3 | 34849 | 0.0103 | 0.0100 | 50.90 | -0.0034 | 0.0225 | positive_not_significant |
| 6 | 34846 | 0.0205 | 0.0151 | 50.94 | -0.0014 | 0.0500 | positive_not_significant |
| 12 | 34840 | 0.0408 | 0.0159 | 50.77 | -0.0043 | 0.1010 | positive_not_significant |
| 24 | 34828 | 0.0816 | 0.0428 | 51.15 | -0.0159 | 0.2018 | positive_not_significant |
| 48 | 34804 | 0.1607 | 0.0872 | 51.48 | -0.0599 | 0.3789 | positive_significant_in_sample |
| 72 | 34780 | 0.2425 | 0.1338 | 51.81 | -0.0747 | 0.5336 | positive_significant_in_sample |
| 168 | 34684 | 0.5596 | 0.2516 | 52.11 | -0.1743 | 1.2949 | positive_significant_in_sample |

**Per regime (horizon 24 & 72):**

| regime | h | n | mean% | ci_low | ci_high | evidence |
|---|---|---|---|---|---|---|
| neutral_high_vol | 24 | 2573 | 0.0358 | -0.2645 | 0.3877 | positive_not_significant |
| neutral_high_vol | 72 | 2562 | -0.0699 | -0.5661 | 0.5479 | negative_or_zero |
| neutral_low_vol | 24 | 2941 | 0.0816 | -0.1362 | 0.2786 | positive_not_significant |
| neutral_low_vol | 72 | 2940 | 0.3006 | -0.2531 | 0.9765 | positive_not_significant |
| neutral_normal_vol | 24 | 5766 | 0.1335 | -0.0549 | 0.3267 | positive_not_significant |
| neutral_normal_vol | 72 | 5764 | 0.3123 | -0.0768 | 0.7511 | positive_significant_in_sample |
| ranging_high_vol | 24 | 1092 | 0.0510 | -0.3426 | 0.5125 | positive_not_significant |
| ranging_high_vol | 72 | 1087 | -0.1093 | -0.7114 | 0.8048 | negative_or_zero |
| ranging_low_vol | 24 | 4925 | -0.0140 | -0.2232 | 0.2036 | negative_or_zero |
| ranging_low_vol | 72 | 4917 | 0.2125 | -0.2254 | 0.7628 | positive_not_significant |
| ranging_normal_vol | 24 | 4914 | 0.1212 | -0.1299 | 0.3319 | positive_not_significant |
| ranging_normal_vol | 72 | 4897 | 0.3214 | -0.1732 | 0.8161 | positive_not_significant |
| trending_high_vol | 24 | 5425 | 0.2659 | -0.0400 | 0.5540 | positive_significant_in_sample |
| trending_high_vol | 72 | 5421 | 0.6098 | -0.1715 | 1.3211 | positive_significant_in_sample |
| trending_low_vol | 24 | 1644 | -0.1974 | -0.5687 | 0.1384 | negative_or_zero |
| trending_low_vol | 72 | 1644 | -0.6094 | -1.5563 | 0.0443 | negative_or_zero |
| trending_normal_vol | 24 | 5548 | 0.0069 | -0.2197 | 0.2163 | positive_not_significant |
| trending_normal_vol | 72 | 5548 | 0.2027 | -0.4598 | 0.8061 | positive_not_significant |

## 6. Signal decay

| strategy | n_events | classification | best_h | explanation |
|---|---|---|---|---|
| trend_breakout | 399 | not_significant | 72 | tidak ada horizon dengan rata-rata forward return positif dan p terkoreksi < alpha |
| ema_trend | 17919 | improves_with_longer_holding | 168 | rata-rata forward return memuncak di 168 bar dan tetap lebih baik daripada horizon terpendek |
| donchian_breakout | 1517 | not_significant | 168 | tidak ada horizon dengan rata-rata forward return positif dan p terkoreksi < alpha |
| momentum | 13864 | improves_with_longer_holding | 168 | rata-rata forward return memuncak di 168 bar dan tetap lebih baik daripada horizon terpendek |
| mean_reversion | 840 | not_significant | 72 | tidak ada horizon dengan rata-rata forward return positif dan p terkoreksi < alpha |

## 7. Gross edge statistics

| strategy | n | win% | PF_net | exp_gross | exp_net | ci_low | ci_high | evidence |
|---|---|---|---|---|---|---|---|---|
| trend_breakout | 247 | 33.60 | 0.684 | -0.00308 | -0.02176 | -0.03864 | -0.00481 | negative_or_zero |
| ema_trend | 1058 | 30.72 | 0.649 | -0.00193 | -0.00897 | -0.01292 | -0.00494 | negative_or_zero |
| donchian_breakout | 697 | 33.57 | 0.675 | -0.00237 | -0.01289 | -0.01906 | -0.00577 | negative_or_zero |
| momentum | 2579 | 20.16 | 0.461 | -0.00076 | -0.00387 | -0.00503 | -0.00267 | negative_or_zero |
| mean_reversion | 459 | 49.46 | 0.584 | -0.00094 | -0.01581 | -0.02246 | -0.00901 | negative_or_zero |

## 8. Sensitivitas biaya

| strategy | gross% | net% | cost/gross | net% (2x biaya) |
|---|---|---|---|---|
| trend_breakout | -7.6187 | -53.7445 | - | -99.8703 |
| ema_trend | -20.3637 | -94.9000 | - | -169.4363 |
| donchian_breakout | -16.5246 | -89.8226 | - | -163.1206 |
| momentum | -19.7055 | -99.9208 | - | -180.1360 |
| mean_reversion | -4.3335 | -72.5598 | - | -140.7860 |

## 9. Hasil riset berbasis regime (hipotesis pra-registrasi)

| id | status | p | p_adj | sampel | mean_in% | mean_out% |
|---|---|---|---|---|---|---|
| H1_breakout_trending_high_vol | insufficient_evidence | 0.5625 | 0.5625 | 28 | -0.0010 | -0.0034 |
| H2_momentum_persistent_direction | not_supported | 0.2895 | 0.3619 | 459 | -0.0023 | -0.0030 |
| H3_mean_reversion_ranging | not_supported | 0.1908 | 0.3458 | 189 | -0.0039 | -0.0022 |
| H4_longer_holding_cost | not_supported | 0.0000 | 0.0000 | 5040 | - | - |
| H5_regime_transition_avoid | not_supported | 0.2075 | 0.3458 | 1184 | - | - |

## 10. Perbandingan timeframe

| tf | strategy | bars | net% | trades | exposure% | turnover | avg_hold | pos_seg |
|---|---|---|---|---|---|---|---|---|
| 1h | trend_breakout | 35039 | -53.74 | 247 | 11.96 | 228.51 | 17.0 | 1/4 |
| 1h | ema_trend | 35039 | -94.90 | 1058 | 49.07 | 935.26 | 16.3 | 0/4 |
| 1h | donchian_breakout | 35039 | -89.82 | 697 | 32.84 | 627.95 | 16.5 | 0/4 |
| 1h | momentum | 35039 | -99.92 | 2579 | 39.29 | 2401.11 | 5.3 | 0/4 |
| 1h | mean_reversion | 35039 | -72.52 | 459 | 10.17 | 434.26 | 7.8 | 0/4 |
| 4h | trend_breakout | 8759 | -30.68 | 64 | 13.71 | 60.91 | 18.8 | 1/4 |
| 4h | ema_trend | 8759 | -17.39 | 279 | 48.98 | 269.79 | 15.4 | 2/4 |
| 4h | donchian_breakout | 8759 | 20.34 | 182 | 34.34 | 173.64 | 16.5 | 2/4 |
| 4h | momentum | 8759 | -78.04 | 567 | 38.10 | 514.75 | 5.9 | 1/4 |
| 4h | mean_reversion | 8759 | -52.41 | 111 | 9.99 | 104.45 | 7.9 | 1/4 |
| 1d | trend_breakout | 1458 | -13.76 | 14 | 6.31 | 13.26 | 6.6 | 1/4 |
| 1d | ema_trend | 1458 | 2.89 | 90 | 47.46 | 89.10 | 7.7 | 2/4 |
| 1d | donchian_breakout | 1458 | 40.73 | 43 | 21.06 | 41.52 | 7.1 | 2/4 |
| 1d | momentum | 1458 | 6.98 | 109 | 36.35 | 103.99 | 4.9 | 2/4 |
| 1d | mean_reversion | 1458 | 14.85 | 15 | 7.20 | 14.11 | 7.0 | 2/4 |

**Forward return per timeframe (h=24):**

- `1h`: n=35015 mean=0.0784% CI=[-0.0340, 0.1895] evidence=positive_not_significant
- `4h`: n=8735 mean=0.3252% CI=[-0.1127, 0.7979] evidence=positive_not_significant
- `1d`: n=1434 mean=1.9622% CI=[-0.6505, 4.9263] evidence=positive_significant_in_sample

## 11. Walk-forward kronologis

| strategy | folds | mean_net% | positive_folds | gross% | trades | verdict |
|---|---|---|---|---|---|---|
| trend_breakout | 5 | -7.38 | 0/5 | 2.23 | 176 | no_positive_fold |
| ema_trend | 5 | -24.97 | 1/5 | 8.57 | 696 | single_period_dependence |
| donchian_breakout | 5 | -24.22 | 0/5 | -1.59 | 469 | no_positive_fold |
| momentum | 5 | -55.51 | 0/5 | 6.55 | 1640 | no_positive_fold |
| mean_reversion | 5 | -12.47 | 0/5 | 3.19 | 292 | no_positive_fold |

## 12. Benchmark

| benchmark | net% |
|---|---|
| buy_and_hold | 80.84 |
| cash | 0.00 |
| matched_exposure:trend_breakout | 9.68 |
| matched_exposure:ema_trend | 39.71 |
| matched_exposure:donchian_breakout | 26.58 |
| matched_exposure:momentum | 31.79 |
| matched_exposure:mean_reversion | 8.23 |

## 13. Keterbatasan statistik

- Seluruh hasil berasal dari development data tunggal (satu aset, satu periode); tidak ada validasi out-of-sample di luar walk-forward kronologis.
- Forward return overlapping dikoreksi dengan block bootstrap & HAC, tetapi observasi tetap tidak sepenuhnya independen.
- Koreksi multiple testing dilakukan per modul (BH); koreksi gabungan lintas modul tidak diterapkan sehingga p-value antar bagian tidak sebanding langsung.
- Ambang regime ditetapkan a priori dan tidak dioptimasi; ambang lain dapat mengubah klasifikasi dan hasil per regime.
- Asumsi biaya konstan (fee 0.10%/sisi, slippage 0.05%/sisi); dampak likuiditas nyata hanya didekati lewat sensitivitas 1.5x/2x.
- Timeframe 4h/1d dibentuk lewat resampling 1h (bucket parsial dibuang) sehingga jumlah observasi lebih sedikit dan batas bar tidak identik dengan data native.
- Win rate dilaporkan tetapi tidak dipakai sebagai dasar kesimpulan.
- Gross return sebelum fee/slippage bukan return yang dapat direalisasikan.
- Final holdout Tahap 4 tetap tersegel dan tidak dipakai untuk memilih apa pun.
- Dev data memiliki 1 gap; gap tidak diinterpolasi.
- Bar valid untuk analisis regime: 34852 dari 35039.

## 14. Hipotesis yang gagal

- `H1_breakout_trending_high_vol` — insufficient_evidence: Sampel in-scope 28 trade, out-of-scope 219 trade. Mean net return/trade in-scope -0.0010% vs out-of-scope -0.0034% (diff 0.0024 pp, p=0.5625). Status sementara: insufficient_evidence. Setelah koreksi BH, p=0.5625; status: insufficient_evidence.
- `H2_momentum_persistent_direction` — not_supported: Sampel in-scope 459 trade, out-of-scope 2112 trade. Mean net return/trade in-scope -0.0023% vs out-of-scope -0.0030% (diff 0.0007 pp, p=0.2895). Status sementara: not_supported. Setelah koreksi BH, p=0.3619; status: not_supported.
- `H3_mean_reversion_ranging` — not_supported: Sampel in-scope 189 trade, out-of-scope 268 trade. Mean net return/trade in-scope -0.0039% vs out-of-scope -0.0022% (diff -0.0017 pp, p=0.1908). Status sementara: not_supported. Setelah koreksi BH, p=0.3458; status: not_supported.
- `H4_longer_holding_cost` — not_supported: Bucket holding terpendek (mean 1.2803571428571427 bar): mean net return -0.0068%, cost/edge -. Bucket terpanjang (mean 23.525 bar): mean net return 0.0006%, cost/edge 1.3740. Diff 0.0074 pp, p=0.0000. Status sementara: not_supported. Setelah koreksi BH, p=0.0000; status: not_supported.
- `H5_regime_transition_avoid` — not_supported: Trade pada bar transisi 1184, stabil 3839. Mean net return/trade transisi -0.0024% vs stabil -0.0031% (diff 0.0007 pp, p=0.2075). Status sementara: not_supported. Setelah koreksi BH, p=0.3458; status: not_supported.

## 15. Pertanyaan riset tersisa

- Apakah ambang regime yang sama tetap menghasilkan klasifikasi serupa pada periode baru yang belum dipakai?
- Apakah gross edge (bila ada) bertahan setelah biaya 2x dan pada pasar bear panjang?
- Apakah transisi regime memiliki nilai prediktif out-of-sample, bukan hanya in-sample?
- Apakah horizon holding optimal stabil antar fold walk-forward?
- Apakah edge muncul pada aset lain atau hanya artefak periode BTC ini?
- Apakah filter likuiditas/volatilitas (tanpa future info) memperbaiki net expectancy?

## 16. Rekomendasi Stage 7

- Tidak ada hipotesis regime yang didukung dan tidak ada strategi dengan net return positif setelah biaya. Hentikan penambahan kompleksitas strategi; fokus pada validasi data, model eksekusi, dan desain edge yang berbeda.
- Tidak ada strategi dengan walk-forward yang konsisten positif; bukti edge out-of-sample belum ada.
- Stage 7 sebaiknya fokus pada: (a) confirmation period independen, (b) analisis biaya/likuiditas lebih realistis, (c) uji robustness ambang regime, tanpa ML/RL dan tanpa menaikkan risiko produksi. Live tetap disabled.
- Final holdout Tahap 4 tetap tersegel; jangan dipakai sampai ada hipotesis yang lolos confirmation period dan disetujui untuk evaluasi sekali pakai.

## Warnings

- RESEARCH ONLY: hasil tidak valid untuk klaim keamanan atau profit live.
- Final holdout Tahap 4 tidak dipakai; seluruh angka berasal dari dev data.
- Bar valid regime: 34852 (warm-up/gap dibuang).
