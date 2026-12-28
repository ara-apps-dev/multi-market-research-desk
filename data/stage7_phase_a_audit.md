# STAGE 7 — PHASE A: AUDIT SEBELUM IMPLEMENTASI

Status: **RESEARCH ONLY — NOT VALIDATED FOR LIVE TRADING**
Mode: read-only (tidak ada file produksi yang diubah)
Tanggal audit: 2026-12-13
Baseline test: `238 tests OK` (`.venv/bin/python -m unittest discover -s tests -t .`)

---

## A1. Lingkup dan bukti audit

Yang diperiksa pada Phase A:

| Artefak | Lokasi | Cara diperiksa |
|---|---|---|
| Laporan Stage 6 | `data/stage6_research_report.md` | dibaca penuh (268 baris) |
| Diagnostic Stage 6 | `data/stage6_diagnostic_report.json` | struktur + nilai kunci |
| Eksperimen Stage 6 | `data/stage6_experiments/` (27 file) | inventaris + isi |
| Laporan Stage 5 | `data/stage5_diagnostic_report.json` | `findings` (7 temuan) |
| Statistik | `research/edge_statistics.py` | dibaca penuh |
| Forward return | `research/forward_returns.py` | dibaca |
| Signal decay | `research/signal_decay.py` | dibaca |
| Regime | `research/market_regime.py` | dibaca penuh |
| Regime research | `research/regime_research.py` | H1–H5 dibaca |
| Walk-forward | `research/walk_forward.py` | dibaca penuh |
| Cost model | `research/cost_model.py` | dibaca penuh |
| Proteksi holdout | `research/research_walk_forward.py` | `ensure_not_holdout` |
| Metadata dataset | `data/ohlcv_BTCUSDT_1h.csv.meta.json` | dibaca |
| Holdout ledger | `data/final_holdout_ledger.json` | dibaca |
| Konfigurasi produksi | `config/settings.json` | hanya dibaca, tidak diubah |

Tidak ada file di `strategies/`, `risk/`, `core/`, `execution/`, `backtest/`, `config/` yang ditulis.

---

## A2. Inventaris hasil Stage 6

27 eksperimen, seluruhnya `seed = 7`:

| Kelompok | ID | Jumlah |
|---|---|---|
| Regime | `S6-REGIME` | 1 |
| Forward return | `S6-FORWARD` | 1 |
| Signal decay | `S6-DECAY-{strategi}` | 5 |
| Gross edge | `S6-EDGE-{strategi}` | 5 |
| Cost sensitivity | `S6-COST-{strategi}` | 5 |
| Hipotesis | `S6-HYP-H1..H5` | 5 |
| Timeframe | `S6-TF-1h/4h/1d` | 3 |
| Walk-forward | `S6-WALKFORWARD` | 1 |
| Benchmark | `S6-BENCHMARK` | 1 |

Setiap file memuat `id, hypothesis, dataset{sha256,bars,start_ts,end_ts}, config, execution_assumptions, seed, code_version{vcs,python,modules_sha256}, label, results`. Reproducibility metadata memadai (tanpa VCS, diganti hash modul).

---

## A3. Verifikasi dataset dan holdout

| Item | Nilai terverifikasi |
|---|---|
| Total bar | 43.799 (1h) |
| sha256 dataset penuh | `e2d32dd6…41414b` |
| Rentang | 1639324800000 → 1797001200000 |
| Dev | 35.039 bar, 1639324800000 → 1765465200000 |
| Dev sha256 | `3daaddab…0feabb09c` |
| Holdout | 8.760 bar, start 1765468800000, end 1797001200000 |
| Holdout sha256 | `5c1d64d8…5e0bda84a` |
| Holdout ledger | 1 entri, `evaluated_at_utc 2026-12-11T15:38:46Z`, 6 strategi |
| Konsistensi | 35.039 + 8.760 = 43.799 ✓ |
| Batas | dev end 2025-12-11 15:00 UTC < holdout start 2025-12-12 00:00 UTC ✓ |
| Dev hash di ledger | tidak ada ✓ |
| Integritas | `duplicates 0`, `non_monotonic 0`, `invalid_ohlcv 0` |
| **Gap** | **1 gap, 1 missing bar, max_gap 7.200.000 ms (2 jam)** |
| `validation.complete` | **false** |

Implikasi gap: terdapat satu lubang 2 jam di dev (2023-03-24 12:00 UTC). Tidak material untuk statistik agregat, tetapi setiap uji 1h yang mengasumsikan kontinuitas bar harus menangani gap secara eksplisit (dokumentasikan, jangan diinterpolasi diam-diam).

---

## A4. Yang sudah benar (jangan diubah tanpa alasan)

1. Anti-lookahead: sinyal close `t` → eksekusi open `t+1`; Donchian `rolling().max().shift(1)`; regime dipetakan ke bar keputusan `t = entry bar − 1`.
2. Fill konservatif: buy `price*(1+slip)`, sell `price*(1−slip)`; SL dicek sebelum TP; gap SL `min(open, stop)`, gap TP `max(open, tp)`.
3. Inferensi: Newey–West HAC (Bartlett) + moving-block bootstrap + BH — bukan asumsi IID.
4. Walk-forward: purge default `max_holding_bars` (240 bar), embargo 0, test window kontigu non-overlap.
5. Proteksi holdout: `ensure_not_holdout()` membandingkan `dataset_hash` terhadap seluruh hash di ledger; CLI hanya memuat dev frame.
6. Integritas Stage 6: 6/6 check PASS (hash dev bukan holdout, batas waktu, duplikat, monotonisitas, OHLCV valid, jumlah bar).

---

## A5. Kelemahan metodologi yang teridentifikasi

| ID | Temuan | Bukti | Dampak pada Stage 7 |
|---|---|---|---|
| M1 | **HAC lag tidak diskalakan ke horizon.** `forward_return_stats` memakai `block_size=horizon` tetapi tidak meneruskan `max_lag`, sehingga lag HAC = `bartlett_max_lag(n)` ≈ 7. | `research/forward_returns.py:79-91`, `research/edge_statistics.py:165-207` | p-value untuk horizon ≥ 24 under-corrected. Stage 7 wajib `max_lag = max(bartlett_max_lag(n), horizon)`. |
| M2 | **Koreksi multiple testing hanya per modul.** 27 eksperimen menghasilkan p-value yang tidak sebanding lintas bagian. | `research/edge_statistics.py:355`, `research/signal_decay.py:178-215` | Stage 7 wajib mendefinisikan *family* uji primer sebelum eksekusi dan mengoreksi dalam family tersebut. |
| M3 | **H4 adalah artefak definisi.** Kriteria butuh `cost_to_gross_edge`, yang `None` ketika gross ≤ 0 → otomatis `not_supported`. | `research/cost_model.py:223-243`, `research/regime_research.py` (H4) | Penolakan H4 bukan bukti negatif bersih. Stage 7 tidak boleh mengulang format ini. |
| M4 | **H1 underpowered.** Hanya 28 trade < `DEFAULT_MIN_SAMPLES=30` → `insufficient_evidence`. | laporan Stage 6, H1 | Status H1 adalah bukti tak cukup, bukan negatif. |
| M5 | **Inkonsistensi fold.** `_fold_metrics` menghitung equity dari bar test pertama, tetapi trade difilter `entry_ts >= test_start_ts`; posisi lintas batas fold tidak terhitung sebagai trade. | `research/walk_forward.py:212`, `:446` | Selisih kecil; Stage 7 tidak memakai ulang walk-forward strategi. |
| M6 | **Sensitivitas biaya = overlay.** Kuantitas dan harga referensi tetap; hanya tarif fee/slippage diskalakan; turnover konstan. | `research/cost_model.py:244` | Bukan re-simulasi. Stage 7 harus menyatakan ini eksplisit. |
| M7 | **Artefak 1d.** 1d berasal dari resampling 1h (partial bucket dibuang): 1.458 bar, 14–109 trade per strategi. | `research/timeframe_research.py`, `data/stage6_research_report.md` | Hasil 1d tidak boleh dipakai sebagai bukti apa pun. |
| M8 | **Tidak ada spread/order book/funding.** Slippage murni asumsi; `volatility_scaled_slippage_pct` ada tetapi tidak dipakai di pipeline. | `research/cost_model.py:67-97` | Stage 7 tidak boleh mengklaim model likuiditas lengkap. |
| M9 | **Dev tidak lagi independen.** Seluruh dev (2021-12→2025-12) sudah dipakai Stage 6 dan skrip eksplorasi Stage 7. Tidak ada periode "belum dilihat" di dalam dev. | riwayat sesi | Konfirmasi independen tidak tersedia; holdout tetap tersegel → status maksimum `EXPLORATORY_ONLY` kecuali ada data forward baru. |

Catatan tambahan: `describe_values` memakai `block_size=1` untuk return per-trade (`research/walk_forward.py:525`). Dapat diterima karena trade jarang overlap, tetapi harus dicatat dan tidak dipakai untuk horizon forward.

---

## A6. Hipotesis dan konfigurasi yang SUDAH diuji (larangan pengulangan)

### H1–H5 Stage 6

| ID | Cakupan | Hasil |
|---|---|---|
| H1 breakout di `trending_high_vol` | trend_breakout | `not_supported` (28 trade) |
| H2 momentum arah persisten | momentum, trending up | `not_supported` |
| H3 mean reversion di `ranging` | mean_reversion | `not_supported` |
| H4 holding lebih lama menurunkan biaya | semua strategi, bucket bars_held | `not_supported` (artefak M3) |
| H5 hindari bar transisi regime | semua strategi | `not_supported` |

### Konfigurasi lain yang sudah diuji
- 5 strategi produksi (trend_breakout, ema_trend, donchian_breakout, momentum, mean_reversion) + buy & hold; dev penuh; dengan dan tanpa regime filter.
- Timeframe 1h, 4h, 1d (resampling).
- Walk-forward 5 fold, ekspanding, purge 240.
- Sensitivitas biaya 1.0/1.5/2.0× (fee dan slippage).

### Yang DILARANG di Stage 7
1. Sweep parameter strategi produksi atau varian ambangnya untuk mencari hasil positif.
2. Mengulang uji regime-conditioned dengan ambang ADX/EMA/vol percentile berbeda.
3. Mengulang uji holding-period bucket.
4. Memakai hasil 1d (resampling) sebagai bukti.
5. Mengulang volume-confirmed breakout atau RSI mean-reversion pada 1h.
6. Menyebut hasil in-sample sebagai "profitable".

---

## A7. Kesimpulan audit

1. Stage 6 valid secara metodologi dasar (anti-lookahead, HAC, purge, proteksi holdout), tetapi memiliki celah koreksi statistik (M1, M2) dan artefak definisi (M3).
2. Tidak ada bukti gross edge maupun net edge yang kredibel; itu **temuan negatif yang harus dipertahankan**, bukan diasumsikan akan berubah.
3. **Tidak ada data konfirmasi independen saat ini.** Dev sudah terkontaminasi eksplorasi; holdout tersegel dan tidak boleh dibuka.
4. Karena itu, Stage 7 hanya boleh menghasilkan dua kemungkinan status yang jujur:
   - `EXPLORATORY_ONLY` — ada indikasi prediktif di dev, belum terkonfirmasi;
   - `INSUFFICIENT_EVIDENCE` / `NOT_SUPPORTED` — tidak ada indikasi yang bertahan.
   `CONFIRMED_PREDICTIVE_VALUE`, `POTENTIAL_GROSS_EDGE`, `POTENTIAL_NET_EDGE` hanya boleh diberikan bila ada periode independen. Tanpa data baru, status akhir Stage 7 tidak mungkin melampaui `EXPLORATORY_ONLY` + `NOT_VALIDATED_FOR_LIVE`.
5. Daya uji adalah kendala struktural: 4 tahun data 1h hanya mampu mendeteksi efek besar. Untuk efek sebesar biaya round-trip (0,3%), sebagian besar hipotesis akan `INSUFFICIENT_EVIDENCE` secara desain, bukan karena hipotesisnya salah. Ini harus dilaporkan apa adanya.

## A8. Batasan audit
- Tanpa repositori git; integritas kode diverifikasi lewat `modules_sha256`, bukan diff.
- Audit hanya membaca artefak lokal; tidak ada verifikasi independen eksternal.
- Statistik eksplorasi di Phase A (sesi UTC, weekday, reversal) bersifat indikatif dan **belum** merupakan eksperimen resmi.
