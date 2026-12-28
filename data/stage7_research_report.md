# STAGE 7 — INDEPENDENT EDGE CONFIRMATION & MARKET HYPOTHESIS

**RESEARCH ONLY — NOT VALIDATED FOR LIVE TRADING**

- Timeframe: `1h`
- Dev bars: 35039
- Periode: 1639324800000 -> 1765465200000 (epoch ms)
- Dev sha256: `3daaddab1bd523481f4c3fd43b7bf73ae612cb0d9f700b97a9223930feabb09c`
- Design doc sha256: `654b2a7ab5bb556659522c59b91ca95dc35cb368ec0f9a8fa21a201c202652f9`
- Frozen at (deterministik): `2025-12-11T15:00:00+00:00`

## 1. Ringkasan verdict

- dev_overall: `INSUFFICIENT_EVIDENCE`
- live_status: `NOT_VALIDATED_FOR_LIVE`
- confirmation: `NOT_AVAILABLE`
| status | jumlah |
|---|---|
| INSUFFICIENT_EVIDENCE | 3 |

## 2. Integritas data & isolasi holdout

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

## 3. Hipotesis beku (experiment ledger)

| id | version | spec_sha256 |
|---|---|---|
| H7-1 | 1 | `6cd0b9d8b61768b7…` |
| H7-2 | 1 | `b46cae7a21059cd4…` |
| H7-3 | 1 | `68c829b4456ff430…` |

Ledger lengkap disimpan sebagai `stage7_experiment_ledger.json`.

## 4. Hasil per hipotesis

> Catatan integritas: angka *dev eksplorasi* pada `stage7_hypothesis_design.md` dihitung dengan estimator berbeda (return per bar/jam) dan hanya dipakai untuk menyusun hipotesis. Angka di bawah berasal dari definisi sinyal **beku** (return sesi/event/mingguan sesuai spec). Perbedaan angka bukan perubahan hipotesis; spec dan ambang tetap sama seperti di ledger.

### H7-1 — Intraday session drift (time-of-day risk premium)

- Null: `mu_asia - (mu_europe + mu_us)/2 <= 0`
- Alternatif: `mu_asia - (mu_europe + mu_us)/2 > 0`
- Horizon: 8 bar; min samples: 1000
- Observasi: 1458; n_effective: 1458.00

| metrik | nilai |
|---|---|
| effect | -0.0390 |
| hac_se | 0.0420 |
| t_stat | -0.928 |
| p_raw | 0.3533 |
| p_adjusted | 0.5300 |
| ci_low | -0.1241 |
| ci_high | 0.0430 |
| MDE | 0.1178 |

Segmen konsisten: 1/5 ([-0.01580358983037644, -0.018163889855359938, -0.11373871361990223, 0.008964672274853874, -0.05671256864737457])

| biaya | nilai |
|---|---|
| gross tradable % | 0.0000 |
| gross CI low % | -0.0638 |
| round-trip % | 0.3000 |
| net % | -0.3000 |
| net CI low % | -0.3638 |

| multiplier | net % | positif |
|---|---|---|
| 1x | -0.3000 | False |
| 1.5x | -0.4500 | False |
| 2x | -0.6000 | False |
| 3x | -0.9000 | False |

**Status:** `INSUFFICIENT_EVIDENCE` — efek teramati 0.0390 < MDE 0.1178; data belum cukup untuk menyimpulkan

### H7-2 — Overreaction reversal setelah pergerakan 24 jam ekstrem

- Null: `mu_down - mu_up <= 0`
- Alternatif: `mu_down - mu_up > 0`
- Horizon: 72 bar; min samples: 200
- Observasi: 656; n_effective: 235.61

| metrik | nilai |
|---|---|
| effect | -0.0575 |
| hac_se | 0.4478 |
| t_stat | -0.128 |
| p_raw | 0.8978 |
| p_adjusted | 0.8978 |
| ci_low | -0.9352 |
| ci_high | 0.8202 |
| MDE | 1.2546 |

Segmen konsisten: 2/5 ([-0.5319244374268275, -0.8330000298791029, 0.4485826638112985, 0.23296703303089106, -0.06543290758139705])

| biaya | nilai |
|---|---|
| gross tradable % | 0.4399 |
| gross CI low % | 0.0455 |
| round-trip % | 0.3000 |
| net % | 0.1399 |
| net CI low % | -0.2545 |

| multiplier | net % | positif |
|---|---|---|
| 1x | 0.1399 | True |
| 1.5x | -0.0101 | False |
| 2x | -0.1601 | False |
| 3x | -0.4601 | False |

**Status:** `INSUFFICIENT_EVIDENCE` — efek teramati 0.0575 < MDE 1.2546; data belum cukup untuk menyimpulkan

### H7-3 — Distorsi likuiditas akhir pekan & reversion hari Senin

- Null: `beta >= 0 pada regresi M = a + beta*W`
- Alternatif: `beta < 0`
- Horizon: 24 bar; min samples: 150
- Observasi: 208; n_effective: 208.00

| metrik | nilai |
|---|---|
| effect | 0.2736 |
| hac_se | 0.1851 |
| t_stat | 1.478 |
| p_raw | 0.1395 |
| p_adjusted | 0.4186 |
| ci_low | -0.0657 |
| ci_high | 0.6530 |
| MDE | 0.5187 |

Segmen konsisten: 1/5 ([0.38623106406964763, 0.45462722262707006, 0.5908463364501404, 0.5512562455141888, -0.23039045569749467])

| biaya | nilai |
|---|---|
| gross tradable % | 0.2820 |
| gross CI low % | -0.0943 |
| round-trip % | 0.3000 |
| net % | -0.0180 |
| net CI low % | -0.3943 |

| multiplier | net % | positif |
|---|---|---|
| 1x | -0.0180 | False |
| 1.5x | -0.1680 | False |
| 2x | -0.3180 | False |
| 3x | -0.6180 | False |

**Status:** `INSUFFICIENT_EVIDENCE` — efek teramati 0.2736 < MDE 0.5187; data belum cukup untuk menyimpulkan

## 5. Koreksi multiple testing

- Metode: `bh`; alpha: 0.05; jumlah uji: 3

| id | p_raw | p_adjusted | rejected |
|---|---|---|---|
| H7-1 | 0.3533 | 0.5300 | False |
| H7-2 | 0.8978 | 0.8978 | False |
| H7-3 | 0.1395 | 0.4186 | False |

## 6. Realisme biaya & eksekusi

- Fee per sisi: 0.001 (0.100%)
- Slippage per sisi: 0.0005 (0.050%)
- Round-trip: 0.3%
- Basis: bar-level; tidak memakai candle masa depan
- Volatility-scaled slippage: `False`
- Spread tersedia: `False`; order book: `False`
- Market impact dimodelkan: `False`
- Sensitivitas: [1.0, 1.5, 2.0, 3.0]

- Spread bid/ask tidak tersedia pada data OHLCV; slippage diasumsikan konstan.
- Market impact / order book tidak dimodelkan.
- Slippage tidak diskalakan terhadap volatilitas pada uji primer.

## 7. Konfirmasi independen

- Status: `NOT_AVAILABLE`
- Data forward tersedia: `False`
- Holdout dibuka: `False`
- Catatan: Tidak ada periode independen di luar development data. Final holdout Tahap 4 tetap tersegel dan tidak dipakai. Klaim konfirmasi tidak dibuat.

## 8. Rencana data forward-only

| id | unit | dev obs | min samples | horizon | tambahan | proyeksi total |
|---|---|---|---|---|---|---|
| H7-1 | sesi harian | 1458 | 1000 | +365 hari | 365 | 1823 |
| H7-2 | event | 656 | 200 | +300 event (~3.5 tahun) | 300 | 956 |
| H7-3 | minggu | 208 | 150 | +150 minggu (~3 tahun) | 150 | 358 |

## 9. Sepuluh pertanyaan wajib

**1_hypothesis_supported_by_data**

Tidak ada hipotesis yang didukung data setelah koreksi multiple testing.

**2_predictive_value_on_independent_period**

Tidak dapat diuji: belum ada periode independen. Holdout tersegel=True.

**3_gross_edge_positive**

Point estimate gross pada dev: H7-1 +0.0000%; H7-2 +0.4399%; H7-3 +0.2820%. CI 95% gross low > 0 (indikasi edge): H7-2. Tidak ada gross edge yang terkonfirmasi (lihat status per hipotesis).

**4_net_edge_positive_after_costs**

Point estimate net setelah round-trip 0.3%: H7-1 -0.3000%; H7-2 +0.1399%; H7-3 -0.0180%. Namun net CI low <= 0 untuk semua hipotesis, sehingga tidak ada net edge yang terkonfirmasi. Status akhir tetap mengikuti uji prediktif, bukan point estimate.

**5_edge_consistent_across_periods**

Segmen kronologis konsisten (arah benar): H7-1=1/5, H7-2=2/5, H7-3=1/5. Tidak ada hipotesis yang memenuhi >= 3/5 segmen.

**6_samples_and_trades**

Observasi per hipotesis: H7-1=1458, H7-2=656, H7-3=208. Tidak ada eksekusi order; hitungan 'trade' setara jumlah observasi round-trip.

**7_dependent_on_single_regime**

Segmen kronologis konsisten (arah benar): H7-1=1/5, H7-2=2/5, H7-3=1/5. Tidak ada hipotesis yang memenuhi >= 3/5, sehingga hasil tampak bergantung pada periode/segmen. Tidak ada analisis regime tambahan yang dipakai untuk menerima/menolak hipotesis.

**8_strong_enough_for_paper_trading**

Tidak. Status akhir NOT_VALIDATED_FOR_LIVE; paper/live tetap disabled.

**9_remaining_limitations**

Spread/order book/market impact tidak tersedia; slippage konstan; tidak ada data forward independen; sampel per ekor H7-2 kecil; angka eksplorasi Phase B dihitung dengan estimator berbeda dan digantikan oleh implementasi beku.

**10_additional_data_needed**

H7-1: +365 hari (sesi harian); H7-2: +300 event (~3.5 tahun) (event); H7-3: +150 minggu (~3 tahun) (minggu)

## 10. Keterbatasan

- Spread bid/ask dan order book tidak tersedia pada dataset OHLCV.
- Slippage diasumsikan konstan; tidak diskalakan terhadap volatilitas pada uji primer.
- Tidak ada data forward independen; konfirmasi belum dapat dilakukan.
- Sampel H7-2 per ekor terbatas pada dev data.
- Dev data sudah dipakai pada Tahap 6 sehingga bukan periode independen (M9 audit).
- Angka dev eksplorasi Phase B dihitung dengan estimator berbeda (per bar/jam); hasil final memakai definisi sinyal beku dan menggantikannya.

## 11. Pertanyaan tersisa & rekomendasi

**Pertanyaan tersisa:**
- Apakah efek sesi/drift bertahan pada data forward-only?
- Apakah overshoot 24 jam reversibel setelah biaya pada sampel lebih besar?
- Apakah distorsi akhir pekan bertahan lintas rezim volatilitas?

**Rekomendasi:**
- Kumpulkan data forward-only sesuai rencana Phase D sebelum klaim konfirmasi.
- Jangan membuka final holdout Tahap 4 untuk tuning hipotesis.
- Tetap RESEARCH ONLY; paper/live trading disabled.
- Bila data forward tidak konvergen, hentikan pencarian edge sampai ada hipotesis/data baru.

## 12. Indeks eksperimen

| id | hypothesis | seed |
|---|---|---|
| stage7_H7-1 | Intraday session drift (time-of-day risk premium) | 7 |
| stage7_H7-2 | Overreaction reversal setelah pergerakan 24 jam ekstrem | 7 |
| stage7_H7-3 | Distorsi likuiditas akhir pekan & reversion hari Senin | 7 |

## 13. Peringatan & keamanan final

- RESEARCH ONLY: hasil tidak valid untuk live trading.
- Final holdout Tahap 4 tetap tersegel dan tidak dibaca.
- Tidak ada klaim profitable berdasarkan hasil in-sample/dev.
- Tidak ada periode independen; status maksimum EXPLORATORY_ONLY.

Tidak ada perubahan pada `strategies/*`, `risk/manager.py`, `core/config.py`, `config/settings.json`, `execution/*`, `backtest/*`. Live/paper/ML tetap disabled.
