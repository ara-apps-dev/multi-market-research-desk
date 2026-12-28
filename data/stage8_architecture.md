# STAGE 8 — PHASE A: AUDIT & ARSITEKTUR

**Mode: RESEARCH / ANALYSIS / VISUALIZATION ONLY — NOT VALIDATED FOR LIVE TRADING**
Tanggal audit: 2026-12-14 · Baseline test: **270 tests OK** · Live/paper/ML: **disabled**

Dokumen ini adalah hasil Phase A (read-only). Belum ada implementasi Stage 8.
Tidak ada file produksi yang diubah saat audit.

---

## 1. Ringkasan audit repository

| Area | Kondisi terverifikasi |
|---|---|
| Struktur | `core/`, `market_data/`, `strategies/`, `execution/`, `backtest/`, `risk/`, `validation/`, `research/`, `paper/`, `live/`, `ml_filter/`, `tests/`, `data/` |
| CLI | `main.py` (808 baris), subcommand: `check/collect/backtest/paper/train-ml/live/risk/walk-forward/robustness/research/edge-isolation/multi-timeframe/research-walk-forward/stage5/stage6/stage7` |
| Dataset | hanya `data/ohlcv_BTCUSDT_1h.csv` — **1h, 43.799 bar**, 2021-12-12 → 2026-12-11 UTC |
| Metadata | `ohlcv_BTCUSDT_1h.csv.meta.json` (sha256 konten `e2d32dd6…`, `validation.complete=false`, **1 gap**: 2023-03-24 12:00 UTC, 1 bar hilang) |
| Storage | CSV + metadata JSON di samping file; `market_data/storage.py` (atomic write, dedupe, `dataset_hash` kanonik) |
| Kolektor | `market_data/collector.py` CCXT publik (binance + fallback kraken), `fetch_limit=1000`, retry, metadata otomatis |
| Resample | `market_data/resample.py`; bucket parsial dibuang; hanya ke atas (1h→4h/1d) |
| Holdout | `data/final_holdout_ledger.json` 1 entri (8.760 bar, sha `5c1d64d8…`); guard `ensure_not_holdout()` di `research/research_walk_forward.py:124` |
| Freeze Stage 7 | `data/stage7_experiment_ledger.json` (H7-1/2/3 v1 + `spec_sha256`), laporan & confirmation report |
| Test | 270 (unittest), termasuk proteksi holdout, live guard, isolation produksi |
| Dependency | `ccxt 4.5.96`, `pandas 3.1.2`, `numpy 2.5.5`, `ta 0.11.0`, `scipy 1.9?`, `lightgbm 4.7.0`, `scikit-learn`; **tanpa matplotlib/plotly** |

### Temuan penting

1. **Tidak ada data intraday di bawah 1h.** H1 adalah satu-satunya timeframe tersimpan. M15/M5/M1 **wajib dikumpulkan** sebelum Track A dapat menganalisisnya. Data 1h tidak boleh di-upsample (tidak ada informasi).
2. Ketersediaan sumber publik sudah diverifikasi (bukan asumsi) pada 2026-12-14:
   - `ccxt:binance` dan `ccxt:kraken` sama-sama mengembalikan candle 1m/5m/15m/1h untuk `BTC/USDT` (uji 3 candle terakhir per timeframe).
3. Dev 1h sudah terpakai Stage 6/7 → **bukan periode independen** (M9 audit Stage 7). Data M1 yang diunduh sekarang untuk analisis *tidak* menjadi bukti konfirmasi apa pun, meskipun timeframenya baru.
4. Holdout Stage 4 tetap tersegel. Track B **tidak boleh** menulis ke dataset dev/holdout, dan tidak boleh dipakai menjalankan ulang H7-1..H7-3.
5. MT5 **sudah terpasang** di mesin ini (lihat §4) sehingga integrasi tidak memerlukan instalasi baru.

---

## 2. Arsitektur yang diusulkan

Dua track terisolasi, tanpa menyentuh modul produksi:

```
analysis/                      TRACK A — MTF Market Analyst (read-only)
├── mtf.py           load + sinkronisasi H1/M15/M5/M1, as-of alignment, staleness
├── swings.py        pivot/swing deterministik, HH/HL/LH/LL, equal highs/lows
├── structure.py     BOS, CHoCH, breakout, failed breakout, retest, sweep, pullback
├── aoi.py           supply/demand, S/R, retest zone, liquidity zone, dedupe + scoring
├── state.py         state machine 11 state + hysteresis/konfirmasi
├── continuation.py  analisis kontinuasi (HTF alignment → LTF konfirmasi)
├── reversal.py      peringatan reversal bertingkat (early → HTF confirm)
├── transition.py    deteksi transisi state + level konfirmasi/invalidasi
├── opportunity.py   opportunity engine + skor kualitas + status (tanpa BUY/SELL)
├── warnings.py      peringatan countertrend / konflik TF / RR buruk / entry telat
├── snapshot.py      skema snapshot kanonik (JSON) + renderer format MQL5
├── svgchart.py      visualisasi contoh deterministik (SVG, tanpa dependency baru)
└── stage8.py        orkestrasi + renderer laporan + diagnostic JSON

forward/                       TRACK B — Forward-only collector
├── collector.py     CCXT publik, hanya candle closed, partisi immutable
└── manifest.py      manifest per timeframe, hash chain, log gap/error

mt5/                           VISUALISASI
├── Stage8MTFVisualizer.mq5    indikator chart + panel (tanpa order)
├── install.sh                 salin + compile via Wine/MetaEditor
└── README_MT5.md              instruksi instalasi & troubleshooting

tests/
├── test_stage8_analysis.py    (struktur, AOI, state, opportunity, determinisme, lookahead)
├── test_stage8_mtf_sync.py    (sinkronisasi TF, stale data, konflik HTF/LTF)
└── test_stage8_forward.py     (gap, duplikat, in-progress, integritas, holdout, isolasi)
```

CLI baru di `main.py` (hanya menambah, tidak mengubah command lama):

- `stage8-analyze --symbol BTC/USDT --asof <iso|last> --export [--mt5-bridge]`
- `stage8-collect --timeframes 1m,5m,15m,1h --days N [--dry-run]`
- `stage8-mtf-report --export` (menghasilkan laporan + snapshot contoh)

### Aliran data Track A

```
data/mtf_history/ohlcv_BTCUSDT_{1m,5m,15m,1h}.csv   (immutable snapshot + meta)
        │  load, validasi, dedupe, cek kontinuitas (gap dilaporkan, bukan diinterpolasi)
        ▼
mtf.py  ──► frame per TF, hanya candle CLOSED (close_time <= asof)
        ▼
swings → structure → aoi → state → continuation/reversal/transition
        ▼
opportunity + warnings  ──►  snapshot kanonik (JSON)  ──►  MQL5 text snapshot
                                                        └─►  SVG example
```

### Aliran data Track B

```
ccxt public fetch (closed candles only)
   ▼
validasi OHLCV + timestamp + duplikat + gap + in-progress
   ▼
append ke partisi bulanan immutable  data/forward/{tf}/ohlcv_BTCUSDT_{tf}_{YYYYMM}.csv
   ▼
manifest.json (sha256 per partisi + hash chain) · gaps.log · collection_log.jsonl
```

---

## 3. Spesifikasi teknis Track A

### 3.1 Sinkronisasi multi-timeframe (`mtf.py`)

- Sumber H1: dataset 1h yang ada (atau `data/mtf_history/` bila sudah dikoleksi).
- Sumber M15/M5/M1: `data/mtf_history/` hasil Track B (history collection).
- **As-of cutoff**: `asof` default = close candle terakhir yang benar-benar closed di TF terkecil. Tidak ada bar in-progress.
- Validasi: bar terakhir tiap TF harus closed; jika `now - close_time < 0` → buang.
- Jika data TF lebih kecil tidak tersedia → status `PARTIAL_CONTEXT` dan analisis turun ke TF yang ada; tidak mengarang data.
- Staleness: `last_closed_utc` per TF + umur data; jika > ambang (default M1 10 menit, M5 30 menit, M15 60 menit, H1 150 menit) → `STALE`.
- Alignment: setiap sinyal LTF dipetakan ke bar H1 induk (`ts // 3600000 * 3600000`) untuk mengecek HTF context. Tidak ada pergeseran index yang tidakterdokumentasi.

### 3.2 Deteksi struktur (`swings.py`, `structure.py`)

Aturan deterministik, tanpa parameter yang dioptimasi:

- **Swing**: pivot kiri/kanan `k` bar (H1 `k=3`, M15 `k=4`, M5 `k=5`, M1 `k=6`), dihitung dari high/low; tie-break: bar lebih awal menang; hanya bar yang sudah closed.
- **HH/HL/LH/LL**: perbandingan pivot berurutan; minimal 2 pivot per arah.
- **Equal highs/lows**: selisih ≤ `0.10 × ATR14` pada TF tersebut.
- **BOS**: close menembus swing high/low terakhir yang valid; arah dan TF dicatat.
- **CHoCH**: BOS berlawanan arah dengan struktur dominan.
- **Breakout / failed breakout**: close di luar level → `PENDING`, konfirmasi bila ada retest yang bertahan dalam `N` bar (H1 `N=3`, LTF `N=5`) atau dibatalkan bila close kembali ke dalam level.
- **Retest**: sentuhan wick ke level setelah breakout, dengan close tetap di sisi breakout.
- **Liquidity sweep**: wick menembus swing high/low lalu close kembali di sisi semula dalam ≤2 bar.
- **Pullback**: retracement 23.6–78.6% dari leg impulsif terakhir tanpa BOS berlawanan.
- **Range/consolidation**: ≥ `m` swing berurutan dalam rentang ≤ `1.5 × ATR` (H1 `m=4`).

Setiap event memiliki: `event_id, timeframe, type, ts, price, direction, confirmation_state (PENDING/CONFIRMED/INVALIDATED), confirmed_at_ts, invalidation_price, reason`.

Aturan anti-noise: perubahan struktur hanya dicatat bila memenuhi salah satu dari (a) BOS pada swing yang valid, (b) CHoCH dengan sweep likuiditas, (c) breakout dengan close di luar level ≥ `0.25 × ATR`. Fluktuasi di bawah itu hanya `MINOR_FLUCTUATION` dan tidak memicu state.

### 3.3 AOI engine (`aoi.py`)

Zona diturunkan dari price structure OHLCV:
- **Demand/Supply**: base 2–4 candle sebelum leg impulsif (leg ≥ `1.2 × ATR`, body dominan).
- **Support/Resistance**: pivot berulang dalam jarak ≤ `0.25 × ATR`.
- **Breakout retest zone**: boundary level breakout ± `0.15 × ATR`.
- **Liquidity area**: area equal highs/lows dan swing yang belum di-sweep.
- **Pullback continuation zone**: 50–61.8% leg impulsif yang searah tren HTF.
- **Potential reversal zone**: AOI HTF fresh + kondisi trend weakening.

Field wajib per zona: `id, timeframe, type, upper, lower, mid, created_at, source_event, reason, strength_score (0–100), freshness, touch_count, status (FRESH/TESTED/USED/INVALIDATED), invalidation`.

Anti-duplikasi/anti-lebar:
- lebar minimum `0.10 × ATR`, maksimum `2.5 × ATR` (di luar itu dipecah/ditolak);
- merge bila overlap > 60% dan tipe sama (pertahankan skor tertinggi);
- zona invalid bila close menembus sisi berlawanan ≥ `0.20 × ATR`.

**Batasan yang dinyatakan eksplisit**: hanya price structure OHLCV. Tidak ada klaim order institusional, footprint, atau order book.

### 3.4 State machine (`state.py`)

State: `TRENDING_UP, TRENDING_DOWN, TREND_WEAKENING, PULLBACK, RANGE, BREAKOUT, BREAKOUT_FAILURE, POTENTIAL_REVERSAL, STRUCTURAL_REVERSAL, TRANSITION, UNCERTAIN`.

Hysteresis & konfirmasi:
- tren butuh ≥2 HH+HL (atau LH+LL) berurutan pada H1;
- `TREND_WEAKENING` butuh ≥2 kondisi: momentum menurun, gagal membuat HH baru, sweep berulang;
- perpindahan state butuh **N candle closed** (H1 `N=2`, M15 `N=3`) atau event struktural terkonfirmasi (BOS/CHoCH);
- `TRANSITION` adalah state sementara wajib sebelum flip arah tren H1;
- flipping state dua kali dalam ≤5 candle H1 tanpa event baru diblokir (cooldown) → tetap `UNCERTAIN`/state sebelumnya.
- Setiap state menyimpan `reason[]` + `supporting_event_ids[]` + `since_ts`.

### 3.5 Presedensi HTF/LTF

Aturan keras (diuji):
1. H1 structure adalah konteks utama.
2. Sinyal M1/M5 **tidak boleh** mengubah bias H1 tanpa `TRANSITION` terdokumentasi: minimal H1 sweep likuiditas + H1 CHoCH **atau** H1 close menembus invalidation level H1.
3. Konflik → `htf_ltf_conflict=true`, opportunity maksimum `REVERSAL WATCH`/`WAIT`, dengan alasan eksplisit.
4. M1 hanya untuk timing; tidak boleh menjadi dasar arah.

### 3.6 Opportunity engine (`opportunity.py`)

Status (tanpa perintah beli/jual): `WAIT, POTENTIAL_LONG, POTENTIAL_SHORT, CONTINUATION, REVERSAL_WATCH, TRANSITION, NO_TRADE, INVALIDATED`.

Output wajib: bias, setup type, AOI, entry area, invalidation, stop, target[], R:R, quality score, countertrend risk, HTF/LTF conflict, reasons_for[], reasons_against[], confirmation_required, expires_at.

Skor 0–100 = bobot tetap (tertulis di kode): HTF alignment 25, struktur LTF 20, AOI quality 15, momentum 10, R:R 15, freshness 10, volatilitas 5. Ambang: `<40 NO_TRADE`, `40–59 WAIT`, `60–79 REVERSAL_WATCH/TRANSITION`, `≥80` baru boleh label `CONTINUATION`/`POTENTIAL_*`. R:R dihitung ke target AOI lawan terdekat; `<1.5` → penalti + alasan.

### 3.7 Peringatan (`warnings.py`)

`COUNTER_TREND, INTO_HTF_LEVEL, TOO_FAR_FROM_AOI, WEAK_CONFIRMATION, POOR_RR, UNCONFIRMED_BREAKOUT, HIGH_VOLATILITY, TF_CONFLICT, LATE_ENTRY`. Setiap peringatan punya kode, severity, penjelasan, dan mempengaruhi skor. Risk manager produksi **tidak** disentuh.

### 3.8 Snapshot (`snapshot.py`)

Skema kanonik (JSON di `data/`):
```
schema_version, generated_at_utc, asof_utc, symbol, data_status, timeframes{...},
market_state{state, prev, reason[], since}, bias{h1,m15,m5,m1},
events[], aois[], opportunity{}, warnings[], staleness{}, provenance{sha256 per dataset}
```
Untuk MT5 dibuat format baris `section|key|value` (mudah diparse MQL5, tanpa JSON parser rapuh, tetap deterministik). Snapshot ditulis atomik lalu **disalin** ke folder `MQL5/Files`; tidak menimpa file MT5 lain.

### 3.9 Visualisasi contoh (`svgchart.py`)

SVG mandiri (tanpa matplotlib/plotly): candle terakhir N bar + rectangle AOI per TF + label BOS/CHoCH/sweep + panel teks state/bias. Deterministik, ukuran < 200 KB. Menjadi "visualization example" yang reproducible.

---

## 4. Integrasi MT5 di macOS (hasil verifikasi)

| Item | Temuan |
|---|---|
| Terminal | `/Applications/MetaTrader 5.app` (wrapper resmi MetaQuotes) |
| Prefix Wine | `~/Library/Application Support/net.metaquotes.wine.metatrader5` |
| Wine | `.../Contents/SharedSupport/wine/bin/wine` → **wine-11.1** (uji `--version` sukses) |
| Data folder MQL5 | `.../drive_c/Program Files/MetaTrader 5/MQL5/{Indicators,Experts,Files}` |
| Compiler | `.../MetaTrader 5/metaeditor64.exe` (tersedia) |
| Paket Python `MetaTrader5` | **tidak dipakai**: wheel resmi Windows-only, tidak tersedia untuk macOS |

**Metode integrasi: file bridge (tanpa DLL, tanpa socket, tanpa API key).**

1. Python menulis snapshot ke `MQL5/Files/stage8_mtf_snapshot.txt` (plus JSON kanonik di `data/`).
2. Indikator MQL5 membaca file dengan `FileOpen(..., FILE_READ|FILE_TXT|FILE_ANSI)`; tidak butuh izin DLL.
3. Compile: `WINEPREFIX=... wine ".../metaeditor64.exe" /compile:"...mq5" /log:"..."`; exit code diverifikasi dari log.
4. Tidak ada order, tidak ada `OrderSend`, tidak ada `CTrade`, tidak ada akses akun.

Risiko MT5: jam server broker biasanya UTC+2/+3 (panel menampilkan UTC + label "server time" terpisah), nama simbol broker bisa `BTCUSD` bukan `BTCUSDT` (panel agnostik simbol), dan Wine dapat mengubah perilaku dialog compile (didokumentasikan + fallback compile manual via MetaEditor GUI).

---

## 5. Track B — Forward data collector

Ketentuan desain:

- Hanya **public API** (CCXT, tanpa key), hanya candle **closed** (`open_time + tf <= now`).
- Timeframe: 1m/5m/15m/1h. default jalan manual idempoten (dapat dijadwalkan cron).
- **Immutable**: partisi bulanan; file yang sudah ada tidak ditulis ulang, hanya append candle baru dengan timestamp lebih besar; jika ada candle dengan timestamp sama tetapi OHLCV berbeda → dicatat sebagai **anomali** dan file baru tidak menimpa (menunggu review manual).
- Metadata per file: `sha256` konten, jumlah bar, rentang, sumber exchange, `collected_at_utc`.
- Manifest global: `hash_chain` (sha256(prev_hash + file_sha)) sehingga penghapusan/penyisipan terdeteksi.
- Log: `gaps.log` (bar hilang), `collection_log.jsonl` (run, request, error).
- Lokasi terpisah dari dev/holdout: `data/forward/{tf}/...`; guard menolak menulis path dataset dev/holdout.
- Tidak dipakai untuk menguji H7-1..H7-3; tidak menyentuh ledger Stage 7.

Estimasi storage:

| Data | Bar (perkiraan) | Ukuran CSV |
|---|---|---|
| M1 5 tahun | ~2.630.000 | ~180 MB |
| M5 5 tahun | ~526.000 | ~36 MB |
| M15 5 tahun | ~175.000 | ~12 MB |
| H1 (sudah ada) | 43.799 | 2,5 MB |
| Forward M1 1 tahun | ~525.000 | ~37 MB |
| Snapshot MT5 | — | < 200 KB |

---

## 6. Dependency & storage requirement

- **Tidak ada dependency baru.** Semua memakai `ccxt`, `pandas`, `numpy` yang sudah ada; JSON/SVG memakai stdlib.
- Tidak memakai `MetaTrader5` PyPI, tidak menambah matplotlib/plotly/TensorFlow.
- Disk tambahan Track A (bila M1 90 hari, M5 1 tahun, M15 5 tahun): < 25 MB + history pilihan.
- Disk Track B: lihat tabel §5.

---

## 7. Risiko & konflik

| ID | Risiko | Mitigasi |
|---|---|---|
| R1 | Menyentuh modul produksi | Track A/B hanya modul baru; `main.py` hanya ditambah subcommand; test hash produksi |
| R2 | Aksidental memakai holdout / dev sebagai "konfirmasi" | `ensure_not_holdout` untuk semua load; path forward terpisah; laporan menyatakan tidak ada klaim konfirmasi |
| R3 | Lookahead pada MTF | hanya closed candles; event `PENDING→CONFIRMED` setelah bar berikutnya; uji mutasi bar terakhir |
| R4 | State flip berlebihan | hysteresis + cooldown + minimal 2 candle konfirmasi (diuji) |
| R5 | AOI terlalu lebar/duplikat | batas lebar ATR, merge overlap, invalidasi eksplisit (diuji) |
| R6 | M1/M5 mengalahkan H1 | aturan presedensi + test khusus |
| R7 | Snapshot basi | `staleness` per TF + panel menampilkan STALE |
| R8 | MT5/Wine compile gagal | fallback compile manual; instruksi troubleshoot |
| R9 | Kolektor menimpa data lama | append-only + anomali dilaporkan, tidak menimpa |
| R10 | Klaim prediktif berlebihan | laporan memisahkan detected / heuristic / unvalidated |

---

## 8. Rencana testing (18 area wajib)

1. Struktur: swing, HH/HL/LH/LL, BOS, CHoCH, equal highs/lows.
2. AOI: pembentukan, field lengkap, dedupe, lebar, invalidasi.
3. Kontinuasi: H1 up + pullback + M5 CHoCH → `POTENTIAL_LONG`/`CONTINUATION`.
4. Peringatan reversal: M1 CHoCH tunggal ≠ reversal H1.
5. Transisi state: urutan legal + cooldown.
6. Sinkronisasi MTF: pemetaan LTF→H1, `PARTIAL_CONTEXT`.
7. No lookahead: mutasi bar terakhir tidak mengubah output sebelumnya.
8. No incomplete candle: bar in-progress tidak dipakai.
9. Konflik HTF/LTF: status dibatasi, alasan ada.
10. Opportunity scoring: bobot, ambang, R:R.
11. Risk/reward otomatis dari target AOI.
12. Determinisme: dua run identik byte-identik.
13. Stale data: ambang per TF.
14. Gap handling: gap tercatat, tidak diinterpolasi.
15. Forward-only: bar lama tidak ditulis ulang, anomali dilaporkan.
16. Holdout protection: hash ledger ditolak.
17. No real order: tidak ada `OrderSend`/`CTrade` di `.mq5`; tidak ada pemanggilan broker private.
18. Production unchanged: hash file produksi sebelum/sesudah run; live/paper/ML tetap false.

Seluruh 270 test lama tetap dijalankan.

---

## 9. Deliverable akhir Stage 8 (rencana)

`stage8_architecture.md` (dokumen ini), `stage8_mtf_analysis_report.md`, `stage8_data_collection_report.md`, `stage8_diagnostic_report.json`, `stage8_test_report.md`, `mt5/README_MT5.md` (instalasi), contoh visualisasi SVG, bagian "Known limitations" & "Methodology" di laporan MTF.

Pemisahan eksplisit yang akan dipakai di setiap laporan:
- **Algorithmically detected** (struktur/AOI/state/event),
- **Heuristic analysis** (skor, prioritas, kualitas setup),
- **Unvalidated predictive interpretation** (label POTENTIAL_*, tanpa klaim akurasi).

---

## 10. Keputusan yang menunggu persetujuan

1. **Kedalaman history M1** untuk Track A: 90 hari (cepat, cukup untuk konteks intraday) vs 12 bulan vs 5 tahun penuh (~180 MB, ~2.600 request CCXT).
2. **Metode visualisasi contoh**: SVG mandiri dari Python (tanpa dependency) vs menambah matplotlib.
3. **Paket MT5**: satu indikator (`Stage8MTFVisualizer.mq5`) yang menggambar level + panel (disarankan) vs indikator + EA panel terpisah (dua file).

Sampai keputusan diberikan, tidak ada implementasi Track A/B maupun MQL5.
