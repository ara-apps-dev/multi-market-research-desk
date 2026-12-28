# STAGE 7 — PHASE B/C: DESAIN HIPOTESIS DAN EKSPERIMEN (UNTUK REVIEW)

Status: **RESEARCH ONLY — NOT VALIDATED FOR LIVE TRADING**
Bergantung pada: `data/stage7_phase_a_audit.md`
Semua angka dev di bawah berlabel **EXPLORATORY_ONLY** dan **tidak** merupakan konfirmasi.

---

## B0. Aturan desain

1. Maksimum 3 hipotesis; tidak ada strategi trading, hanya pengukuran *predictive value*.
2. Tidak ada parameter yang dioptimasi. Semua ambang ditetapkan sebelum eksekusi dan dibekukan (Phase D).
3. Satu uji primer per hipotesis. Uji sekunder hanya dilaporkan sebagai eksplorasi dan **tidak** dipakai untuk acceptance.
4. Family koreksi multiple testing = 3 uji primer; BH pada α = 0,05.
5. Tidak ada data konfirmasi independen saat ini (audit M9) → status maksimum tanpa data baru adalah `EXPLORATORY_ONLY`.

### Hipotesis yang ditolak sebelum diuji (data tidak tersedia)

| Kandidat | Alasan ditolak |
|---|---|
| Funding rate / basis / open interest | Butuh data futures; tidak tersedia |
| On-chain flow (exchange inflow, MVRV) | Butuh data on-chain; tidak tersedia |
| Order-book imbalance / spread capture | Butuh L2; tidak tersedia |
| ETF flow / macro surprise | Butuh data eksternal; tidak tersedia |
| Cross-asset (ETH/BTC, DXY) | Tidak ada dataset kedua; di luar lingkup |

---

## B1. H7-1 — Intraday session drift (time-of-day risk premium)

**Ekonomi:** BTC diperdagangkan 24/7, tetapi likuiditas dan atensi tidak merata. Jam Asia (00:00–08:00 UTC) memiliki order book lebih tipis dan komposisi pelaku berbeda dari jam Eropa/Amerika. Perbedaan kompensasi risiko menurut jam dapat muncul sebagai drift kondisional per sesi.

**Bukan pengulangan:** Stage 6 tidak menguji efek jam; tidak ada strategi produksi yang memakai jam.

**Sinyal (kalender murni, tanpa lookahead):**
- Sesi Asia: entry `open` pada bar 00:00 UTC, exit `close` pada bar 07:00 UTC.
- Sesi Eropa: 08:00 → 15:00 UTC. Sesi AS: 16:00 → 23:00 UTC.
- Satu observasi per sesi per hari; return 8 jam, non-overlap di dalam sesi.
- Tidak ada kondisi harga; keputusan hanya dari jam.

**Dev eksplorasi (EXPLORATORY_ONLY, n = 11.680 per bucket, seluruh dev):**

| Sesi | mean 8h | std | HAC SE (lag 8) | t | p |
|---|---|---|---|---|---|
| Asia | +0,0419% | 1,3207 | 0,0236 | +1,77 | 0,076 |
| Eropa | +0,0192% | 1,7817 | 0,0348 | +0,55 | 0,582 |
| AS | +0,0147% | 1,4875 | 0,0280 | +0,52 | 0,601 |

**Catatan penting:** efek 0,04%/sesi ≈ 7× lebih kecil dari round-trip cost 0,30%. Secara ekonomi hanya bisa dieksploitasi dengan eksposur kontinu, bukan dengan masuk-keluar harian.

---

## B2. H7-2 — Overreaction reversal setelah pergerakan 24 jam ekstrem

**Ekonomi:** Likuidasi berantai dan deleveraging paksa menghasilkan overshoot sementara. Setelah aliran paksa berhenti, harga sebagian kembali (premi likuiditas jangka pendek). Mekanisme ini *event-driven*, bukan regime-based.

**Bukan pengulangan:** Stage 6 H1–H5 menguji strategi di dalam regime; H7-2 menguji *kondisional return* setelah ekstrem 24h tanpa indikator tambahan dan tanpa filter regime.

**Sinyal (tanpa lookahead):**
- `r24(t) = close(t)/close(t−24) − 1`.
- `q10(t)`, `q90(t)` = kuantil 10%/90% dari `r24` pada 720 bar terakhir, **di-shift 1**.
- Event *down-tail*: `r24(t) < q10(t)`; *up-tail*: `r24(t) > q90(t)`.
- Jarak antar event ≥ 24 bar (non-overlap).
- Entry `open(t+1)`, exit `close(t+72)`; holding 72 jam, tanpa exit adaptif.

**Dev eksplorasi (EXPLORATORY_ONLY):**

| Kelompok | n | mean fwd72 | std | t (naif) |
|---|---|---|---|---|
| down-tail | 351 | +0,4526% | 5,2463 | +1,62 |
| up-tail | 340 | +0,5189% | 4,8558 | +1,97 |
| baseline (semua bar) | 34.967 | +0,2423% | 4,6797 | — |

**Observasi jujur:** kedua ekor positif (bukan pola reversal murni); kontras primer down − up = −0,066 pp. Ini indikasi awal **tidak mendukung** reversal. Tetap diuji formal karena desain sudah dibekukan.

---

## B3. H7-3 — Distorsi likuiditas akhir pekan dan reversion hari Senin

**Ekonomi:** Volume akhir pekan rendah; pergerakan harga terjadi pada aliran tipis dan cenderung tidak diikuti informasi baru. Saat likuiditas kembali hari Senin, sebagian pergerakan akhir pekan berbalik.

**Bukan pengulangan:** tidak diuji di Stage 5/6; tidak memakai indikator harga.

**Sinyal:**
- `W` = `close(Sun 23:00 UTC)/open(Sat 00:00 UTC) − 1` (return akhir pekan).
- `M` = `close(Mon 23:00 UTC)/open(Mon 00:00 UTC) − 1` (return Senin).
- Satu observasi per minggu; non-overlap by construction.
- Prediksi: slope β dari regresi `M = a + β·W` bernilai **negatif**.

**Dev eksplorasi (EXPLORATORY_ONLY, n = 208 minggu):** korelasi = −0,112, slope = −0,1615, t ≈ 1,62.

---

## C. Desain eksperimen per hipotesis

| Item | H7-1 Sesi | H7-2 Reversal | H7-3 Weekend |
|---|---|---|---|
| Null | μ_Asia − μ_(EU+US)/2 ≤ 0 | μ_down − μ_up ≤ 0 | β ≥ 0 |
| Alternatif | > 0 | > 0 | < 0 |
| Arah yang diharapkan | Asia positif | down-tail rebound lebih besar | reversal negatif |
| Observation window | dev 2021-12→2025-12 (eksplorasi); konfirmasi forward-only | idem | idem |
| Forward horizon | 8 jam | 72 jam | 24 jam (Senin) |
| Holding maksimum | 8 bar | 72 bar | 24 bar |
| Sinyal | kalender UTC | kuantil rolling 720, shift 1, jarak ≥ 24 | kalender mingguan |
| Minimum sample | 1.000 sesi/bucket (dev 1.460) | 200 event/ekor (dev 351/340) | 150 minggu (dev 208) |
| Uji statistik | HAC Newey–West lag 8 + block bootstrap block 8 | HAC lag 72 + block bootstrap block 72 | OLS slope + HAC lag 4 + block bootstrap pasangan block 4 |
| Koreksi multiple testing | BH family 3 uji primer | idem | idem |
| Gross metric | mean 8h (%) + CI 95% | mean fwd72 per ekor + kontras | slope, korelasi, mean Senin |
| Net metric | gross − 0,30% per round trip | mean down-tail − 0,30% | mean Senin − 0,30% per minggu |
| Fee | 0,10%/sisi | 0,10%/sisi | 0,10%/sisi |
| Slippage | 0,05%/sisi (sensitif 1,5×/2×/3×) | idem | idem |
| Risk/exposure | 33% waktu (8/24 jam) | event ≈ 85/tahun, eksposur ≈ 25% | 1 hari/minggu ≈ 14% |
| Acceptance prediktif | mean > 0, p_adj < 0,05, CI low > 0, konsisten ≥ 3/5 segmen | kontras > 0, p_adj < 0,05, down-tail mean > 0, ≥ 3/5 segmen | β < 0, p_adj < 0,05, ≥ 3/5 segmen |
| Acceptance net | mean − 0,30% > 0 dan CI net low > 0 | idem | idem |
| Rejection | p_adj ≥ 0,05 atau arah salah atau < 3/5 segmen | idem | idem |

Catatan: "konsisten ≥ 3/5 segmen" memakai `chronological_segments` (5 segmen kronologis dev). Ini hanya untuk deteksi *single-period dependence*, bukan konfirmasi independen.

### Daya uji (dihitung sebelum eksekusi, agar tidak salah tafsir)

| Hipotesis | SE tipikal | MDE (80% power, α 0,05) | Kesimpulan daya |
|---|---|---|---|
| H7-1 | 0,0236%/sesi (n 11.680) | ±0,066% | Cukup untuk efek 0,07%; efek 0,30% butuh jauh lebih banyak data |
| H7-2 | 5,25/√351 = 0,280% | ±0,78 pp per 72 jam | **Underpowered** untuk efek sebesar biaya (0,30 pp). Butuh ±2.400 event (≈28 tahun) untuk MDE 0,30 pp |
| H7-3 | korelasi SE ≈ 1/√205 | \|r\| ≥ 0,14 | Observasi r = 0,112 → belum terbedakan dari nol. Butuh ±625 minggu (≈12 tahun) untuk mendeteksi r = 0,11 |

Implikasi yang harus dilaporkan di Phase H: untuk H7-2 dan H7-3, hasil negatif tidak otomatis berarti hipotesis salah; status yang benar adalah `INSUFFICIENT_EVIDENCE` bila efek yang teramati berada di bawah MDE.

---

## D. Freeze protocol dan konfirmasi independen

### D1. Isi freeze (experiment ledger)

```json
{
  "stage": 7,
  "frozen_at_utc": "<ISO8601>",
  "design_doc_sha256": "<sha256 stage7_hypothesis_design.md>",
  "seed": 7,
  "dataset": {"dev_sha256": "3daaddab…", "dev_bars": 35039},
  "holdout": {"sealed": true, "ledger": "data/final_holdout_ledger.json"},
  "hypotheses": [
    {"id": "H7-1", "version": 1, "spec_sha256": "<sha256 kanonik>",
     "params": {"sessions_utc": {"asia": [0,7], "europe": [8,15], "us": [16,23]},
                "horizon_bars": 8, "min_samples": 1000},
     "costs": {"fee_pct": 0.001, "slippage_pct": 0.0005},
     "acceptance": "...", "rejection": "..."}
  ]
}
```

Aturan freeze:
1. `spec_sha256` = sha256 dari JSON kanonik (kunci terurut, tanpa spasi) berisi seluruh parameter beku.
2. Setelah freeze, setiap perubahan parameter harus menaikkan `version` dan membatalkan status konfirmasi.
3. Test otomatis memastikan mengubah satu field beku mengubah hash dan memicu error.
4. Semua output eksperimen mencantumkan `experiment_id`, `spec_sha256`, `dataset_sha256`, `seed`, `modules_sha256`.

### D2. Status konfirmasi

| Kondisi | Status maksimum |
|---|---|
| Hasil dev saja, tanpa periode independen | `EXPLORATORY_ONLY` |
| Dev + forward period yang belum dipakai desain | `CONFIRMED_PREDICTIVE_VALUE` |
| Gross > 0 dan net > 0 di periode independen | `POTENTIAL_NET_EDGE` |
| Gross > 0, net ≤ 0 | `POTENTIAL_GROSS_EDGE` |
| Efek < MDE | `INSUFFICIENT_EVIDENCE` |
| Arah salah / p_adj ≥ 0,05 | `NOT_SUPPORTED` |

Holdout Stage 4 **tidak dibuka**. Status akhir Stage 7 tanpa data forward: `NOT_VALIDATED_FOR_LIVE`.

### D3. Rencana pengumpulan data forward-only

| Hipotesis | Sampel diminta | Laju | Estimasi durasi | Catatan |
|---|---|---|---|---|
| H7-1 | +365 hari (menjadi ±1.825/sesi) | 1/hari | 12 bulan | 24 bulan lebih baik |
| H7-2 | +300 event | ±85/tahun | ±3,5 tahun | Tetap underpowered untuk efek 0,30 pp |
| H7-3 | +150 minggu | 1/minggu | ±3 tahun | — |

Aturan: data forward disimpan sebagai file baru dengan hash baru, tidak menimpa dataset dev, tidak boleh dipakai untuk mengubah hipotesis; bila dipakai mengubah, periode itu berubah status menjadi development.

---

## E. Realisme biaya dan eksekusi

| Komponen | Nilai | Justifikasi / batasan |
|---|---|---|
| Fee taker | 0,10%/sisi | Default retail Binance spot tanpa diskon; konservatif |
| Slippage | 0,05%/sisi | Asumsi; **bukan** model order book |
| Round trip | 0,30% | fee 0,20% + slippage 0,10% |
| Sensitivitas | 1,0× / 1,5× / 2,0× / 3,0× | fee dan slippage diskalakan bersamaan |
| Volatility-scaled slippage | tersedia (`volatility_scaled_slippage_pct`), laporan saja | tidak dipakai untuk acceptance, agar tetap sebanding dengan Stage 6 |
| Spread / order book | **tidak tersedia** | dinyatakan sebagai keterbatasan; tidak ada klaim likuiditas lengkap |
| Market impact | tidak dimodelkan | notional simulasi kecil ($10) |
| Funding | tidak relevan | spot long-only |

Aturan anti-lookahead biaya: biaya dihitung pada bar fill menggunakan harga bar tersebut; tidak ada parameter biaya dari candle masa depan. Slippage tidak pernah lebih kecil dari baseline.

Breakeven per hipotesis: gross minimal per event harus > 0,30%. Untuk H7-1 artinya drift 8 jam harus > 0,30% (7× di atas observasi); untuk H7-2 artinya rebound > 0,30% setelah biaya; untuk H7-3 artinya return Senin > 0,30%.

---

## F/G/H. Rencana implementasi setelah desain disetujui

| Fase | Deliverable | File |
|---|---|---|
| F | Modul sinyal + uji statistik terisolasi | `research/stage7_hypotheses.py` |
| F | Orkestrasi, ledger, report renderer | `research/stage7.py` |
| F | CLI riset | `main.py` (subcommand `stage7`, pola sama dengan `stage6`) |
| G | Test 13 area | `tests/test_stage7_hypotheses.py` + suite lama |
| H | Laporan | `data/stage7_research_report.md`, `data/stage7_diagnostic_report.json`, `data/stage7_experiment_ledger.json`, `data/stage7_experiments/` |

Tidak ada perubahan pada `strategies/*`, `risk/manager.py`, `core/config.py`, `config/settings.json`, `execution/*`, `backtest/*`. Live/paper/ML tetap disabled. Tidak ada akses holdout.

---

## Ringkasan keputusan yang perlu disetujui

1. Tiga hipotesis di atas (H7-1 sesi, H7-2 reversal 72 jam, H7-3 akhir pekan) — bukan varian ulang Stage 6.
2. Family = 3 uji primer, BH α = 0,05; uji sekunder tidak dipakai untuk acceptance.
3. Semua status dev dibatasi `EXPLORATORY_ONLY`; tidak ada klaim konfirmasi tanpa data forward.
4. Holdout Stage 4 tetap tersegel; rencana konfirmasi forward-only dengan target sampel di D3.
5. Ekspektasi jujur: berdasarkan eksplorasi dev, H7-2 dan H7-3 kemungkinan besar `INSUFFICIENT_EVIDENCE` (efek < MDE), H7-1 prediktif lemah tetapi tidak dapat menutup biaya (`NOT_SUPPORTED` untuk net).
