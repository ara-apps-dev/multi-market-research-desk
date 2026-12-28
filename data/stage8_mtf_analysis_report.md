# Stage 8 — Multi-Timeframe Market Analyst (Track A)

> Riset/analisis/visualisasi saja. Tidak ada order, tidak ada klaim profitabilitas atau akurasi prediktif. Live, paper, dan ML tetap disabled.

## 1. Ringkasan eksekutif

- Symbol: `BTC/USDT`
- As-of (UTC): `2026-12-14T14:22:00+00:00`
- Dibuat (UTC): `2026-12-14T14:27:45.749329+00:00`
- Pipeline: `stage8-analysis-1.0` · data: `OK`
- Market state (H1): **TRENDING_DOWN** (sebelumnya TRENDING_DOWN)
- Bias: H1 `DOWN` · M15 `DOWN` · M5 `NEUTRAL` · M1 `DOWN`
- Opportunity: **NO_TRADE** (setup `TREND_CONTINUATION`, skor 22)
- Countertrend risk: `MEDIUM` · HTF/LTF conflict: `False`

Tidak ada perintah BUY/SELL. Status hanya untuk observasi riset.

## 2. Metodologi & pemisahan kategori

**Algorithmically detected** (deterministik dari OHLCV, dapat diuji): swing pivot, HH/HL/LH/LL, BOS, CHoCH, breakout/failed breakout, retest, liquidity sweep, pullback, range, zona AOI, state, transisi, sinkronisasi timeframe.

**Heuristic** (aturan tetap, bukan hasil optimasi): skor kekuatan zona, skor kontinuasi/reversal, skor kualitas setup, peringatan risiko, pemetaan bias ke status opportunity.

**Unvalidated predictive interpretation**: setiap implikasi arah (POTENTIAL LONG/SHORT, CONTINUATION, REVERSAL WATCH) adalah hipotesis yang belum diuji pada periode independen. Tidak ada klaim profitabilitas atau akurasi prediktif. Holdout Stage 4 dan hipotesis Stage 7 tetap beku.

Presedensi keras HTF/LTF: H1 adalah konteks utama; sinyal M1/M5 tidak mengubah bias H1 tanpa `TRANSITION` terdokumentasi (H1 liquidity sweep + H1 CHoCH, atau H1 close menembus level invalidasi H1). M1 hanya untuk timing.

## 3. Data & provenance (closed candles only)

| TF | Bar | Close terakhir (UTC) | Umur (ms) | Stale | Sha256 (16) |
|---|---|---|---|---|---|
| H1 | 4319 | 2026-12-14T13:00:00+00:00 | 1320000 | False | `1dbf097707d49af4` |
| M15 | 17279 | 2026-12-14T14:00:00+00:00 | 420000 | False | `7401e8153215e650` |
| M5 | 25919 | 2026-12-14T14:15:00+00:00 | 120000 | False | `3ded2d86bfb51189` |
| M1 | 129601 | 2026-12-14T14:21:00+00:00 | 0 | False | `997a29ba47fff351` |

Hanya candle yang sudah closed dipakai. Data forward disimpan terpisah dari dataset development/holdout Stage 4.

## 4. Struktur pasar per timeframe

### H1

- Bar: 4319 · ATR14: 351.94 · swing: 878
- Tren struktural: `DOWN` (weakening=False) · bias: `BEARISH` · dominan: `DOWN`
- Event: BOS=151, BREAKOUT=238, CHoCH=154, FAILED_BREAKOUT=72, LIQUIDITY_SWEEP=366, MINOR_FLUCTUATION=141, RETEST=51

| Waktu (UTC) | Event | Arah | Harga | Konfirmasi | Invalidasi |
|---|---|---|---|---|---|
| 2026-12-13T16:00:00+00:00 | LIQUIDITY_SWEEP | BULLISH | 47,440.44 | CONFIRMED | 47,440.44 |
| 2026-12-14T01:00:00+00:00 | CHoCH | BEARISH | 47,160.76 | CONFIRMED | 48,164.16 |
| 2026-12-14T01:00:00+00:00 | BREAKOUT | BEARISH | 47,160.76 | INVALIDATED | 47,440.44 |
| 2026-12-14T02:00:00+00:00 | FAILED_BREAKOUT | BEARISH | 47,160.76 | INVALIDATED | 47,440.44 |
| 2026-12-14T08:00:00+00:00 | BOS | BEARISH | 47,044.04 | CONFIRMED | 48,164.16 |
| 2026-12-14T08:00:00+00:00 | MINOR_FLUCTUATION | BEARISH | 47,044.04 | CONFIRMED | N/A |

### M15

- Bar: 17279 · ATR14: 177.40 · swing: 2643
- Tren struktural: `DOWN` (weakening=False) · bias: `BEARISH` · dominan: `DOWN`
- Event: BOS=463, BREAKOUT=1054, CHoCH=516, FAILED_BREAKOUT=380, LIQUIDITY_SWEEP=1038, MINOR_FLUCTUATION=546, RETEST=313
- Pullback: `BEARISH` ratio None

| Waktu (UTC) | Event | Arah | Harga | Konfirmasi | Invalidasi |
|---|---|---|---|---|---|
| 2026-12-14T08:15:00+00:00 | BREAKOUT | BEARISH | 47,092.78 | CONFIRMED | 47,150.40 |
| 2026-12-14T08:30:00+00:00 | BREAKOUT | BEARISH | 46,977.02 | CONFIRMED | 47,057.44 |
| 2026-12-14T08:45:00+00:00 | RETEST | BEARISH | 47,057.44 | CONFIRMED | 47,057.44 |
| 2026-12-14T11:30:00+00:00 | LIQUIDITY_SWEEP | BULLISH | 46,691.23 | CONFIRMED | 46,691.23 |
| 2026-12-14T13:00:00+00:00 | LIQUIDITY_SWEEP | BULLISH | 46,666.00 | CONFIRMED | 46,666.00 |
| 2026-12-14T13:45:00+00:00 | LIQUIDITY_SWEEP | BEARISH | 47,134.39 | CONFIRMED | 47,134.39 |

### M5

- Bar: 25919 · ATR14: 94.10 · swing: 3178
- Tren struktural: `MIXED` (weakening=False) · bias: `BULLISH` · dominan: `UP`
- Event: BOS=576, BREAKOUT=1832, CHoCH=669, FAILED_BREAKOUT=696, LIQUIDITY_SWEEP=1149, MINOR_FLUCTUATION=967, RETEST=509
- Pullback: `BULLISH` ratio None

| Waktu (UTC) | Event | Arah | Harga | Konfirmasi | Invalidasi |
|---|---|---|---|---|---|
| 2026-12-14T13:00:00+00:00 | LIQUIDITY_SWEEP | BULLISH | 46,732.37 | CONFIRMED | 46,732.37 |
| 2026-12-14T13:10:00+00:00 | LIQUIDITY_SWEEP | BULLISH | 46,666.00 | CONFIRMED | 46,666.00 |
| 2026-12-14T13:30:00+00:00 | LIQUIDITY_SWEEP | BEARISH | 46,994.18 | CONFIRMED | 46,994.18 |
| 2026-12-14T13:30:00+00:00 | CHoCH | BULLISH | 46,969.99 | CONFIRMED | 46,750.52 |
| 2026-12-14T13:50:00+00:00 | LIQUIDITY_SWEEP | BEARISH | 47,134.39 | CONFIRMED | 47,134.39 |
| 2026-12-14T13:50:00+00:00 | LIQUIDITY_SWEEP | BEARISH | 47,134.39 | CONFIRMED | 47,134.39 |

### M1

- Bar: 129601 · ATR14: 36.65 · swing: 11195
- Tren struktural: `DOWN` (weakening=False) · bias: `BEARISH` · dominan: `DOWN`
- Event: BOS=2307, BREAKOUT=13614, CHoCH=2578, FAILED_BREAKOUT=5758, LIQUIDITY_SWEEP=2927, MINOR_FLUCTUATION=5277, RETEST=2504
- Pullback: `BULLISH` ratio None

| Waktu (UTC) | Event | Arah | Harga | Konfirmasi | Invalidasi |
|---|---|---|---|---|---|
| 2026-12-14T13:51:00+00:00 | FAILED_BREAKOUT | BULLISH | 47,099.38 | INVALIDATED | 47,011.99 |
| 2026-12-14T13:59:00+00:00 | CHoCH | BEARISH | 46,888.01 | CONFIRMED | 47,134.39 |
| 2026-12-14T13:59:00+00:00 | BREAKOUT | BEARISH | 46,888.01 | CONFIRMED | 46,910.62 |
| 2026-12-14T14:00:00+00:00 | BREAKOUT | BEARISH | 46,863.53 | INVALIDATED | 46,888.01 |
| 2026-12-14T14:01:00+00:00 | MINOR_FLUCTUATION | BEARISH | 46,840.24 | CONFIRMED | N/A |
| 2026-12-14T14:05:00+00:00 | FAILED_BREAKOUT | BEARISH | 46,863.53 | INVALIDATED | 46,888.01 |

## 5. Area of interest (AOI) aktif

### H1

| ID | Tipe | Bias | Lower | Upper | Skor | Status | Touch |
|---|---|---|---|---|---|---|---|
| `1h-RESISTANCE-1796569200000-0` | RESISTANCE | BEARISH | 47,220.89 | 47,291.28 | 100 | USED | 35 |
| `1h-RESISTANCE-1796695200000-1` | RESISTANCE | BEARISH | 48,109.50 | 48,179.89 | 92 | USED | 20 |
| `1h-RESISTANCE-1796767200000-2` | RESISTANCE | BEARISH | 47,826.27 | 47,896.65 | 84 | USED | 34 |
| `1h-RESISTANCE-1796644800000-3` | RESISTANCE | BEARISH | 48,743.35 | 48,813.74 | 84 | USED | 11 |
| `1h-LIQUIDITY-1788080400000-5` | LIQUIDITY | BEARISH | 78,288.38 | 78,358.76 | 83 | USED | 69 |

### M15

| ID | Tipe | Bias | Lower | Upper | Skor | Status | Touch |
|---|---|---|---|---|---|---|---|
| `15m-RESISTANCE-1797069600000-0` | RESISTANCE | BEARISH | 47,861.81 | 47,897.30 | 100 | USED | 47 |
| `15m-RESISTANCE-1796922000000-1` | RESISTANCE | BEARISH | 47,119.74 | 47,155.22 | 100 | USED | 22 |
| `15m-RESISTANCE-1797173100000-2` | RESISTANCE | BEARISH | 48,038.60 | 48,074.08 | 95 | USED | 6 |
| `15m-RESISTANCE-1796955300000-3` | RESISTANCE | BEARISH | 47,406.68 | 47,442.16 | 95 | USED | 29 |
| `15m-RESISTANCE-1796936400000-4` | RESISTANCE | BEARISH | 47,628.16 | 47,663.64 | 95 | USED | 51 |

### M5

| ID | Tipe | Bias | Lower | Upper | Skor | Status | Touch |
|---|---|---|---|---|---|---|---|
| `5m-RESISTANCE-1797122400000-0` | RESISTANCE | BEARISH | 47,873.22 | 47,892.04 | 100 | USED | 51 |
| `5m-RESISTANCE-1797128400000-1` | RESISTANCE | BEARISH | 47,955.75 | 47,974.57 | 82 | USED | 71 |
| `5m-RESISTANCE-1797215400000-4` | RESISTANCE | BEARISH | 47,128.00 | 47,146.82 | 74 | USED | 3 |
| `5m-RESISTANCE-1797197700000-5` | RESISTANCE | BEARISH | 48,018.89 | 48,037.71 | 74 | TESTED | 2 |
| `5m-RESISTANCE-1797171000000-6` | RESISTANCE | BEARISH | 48,063.05 | 48,081.87 | 74 | USED | 8 |

### M1

| ID | Tipe | Bias | Lower | Upper | Skor | Status | Touch |
|---|---|---|---|---|---|---|---|
| `1m-RESISTANCE-1797242820000-0` | RESISTANCE | BEARISH | 46,955.24 | 46,962.58 | 100 | USED | 32 |
| `1m-SUPPORT-1797239520000-1` | SUPPORT | BULLISH | 46,799.55 | 46,806.88 | 93 | USED | 39 |
| `1m-RESISTANCE-1797223500000-2` | RESISTANCE | BEARISH | 47,297.98 | 47,305.31 | 85 | USED | 32 |
| `1m-RESISTANCE-1797224820000-3` | RESISTANCE | BEARISH | 47,405.63 | 47,412.96 | 77 | USED | 8 |
| `1m-RESISTANCE-1797249720000-4` | RESISTANCE | BEARISH | 46,990.07 | 46,997.41 | 69 | USED | 5 |

Zona diturunkan dari price structure OHLCV saja. Tidak ada klaim order institusional, footprint, atau order book.

## 6. State & transisi

- State saat ini: **TRENDING_DOWN** (arah `DOWN`)
- State sebelumnya: `TRENDING_DOWN` · cooldown: `False`
- Sejak (UTC): `2026-12-14T08:00:00+00:00`
- Alasan: struktur LH + LL

**Transition analysis**

- Tidak ada transisi terdeteksi.

## 7. Kontinuasi & reversal

**Kontinuasi**: `CONTINUATION WATCH` · skor 60 · arah `BEARISH`
- (+ ) H1 struktur turun selaras
- (+ ) M15 pullback 67.09% searah
- (+ ) harga berada di dalam AOI PULLBACK_CONTINUATION (M15)
- (+ ) R:R 2.00

**Reversal**: `EARLY WARNING` · tier 1 · skor 25 · arah `UP`
- (+ ) failed breakout H1 BEARISH pada 2026-12-14T02:00:00+00:00
- (+ ) LTF menampilkan pergeseran momentum berlawanan
- (−) belum ada CHoCH H1 berlawanan tren

## 8. Opportunity engine

| Field | Nilai |
|---|---|
| Status | **NO_TRADE** |
| Bias | BEARISH |
| Setup type | TREND_CONTINUATION |
| Skor | 22 / 100 |
| Entry area | 46,845.03 |
| Invalidasi | 46,915.78 |
| Stop | 46,915.78 |
| Target | 46,859.28 |
| R:R | 0.2014 |
| Setup quality | 22 |
| Countertrend risk | MEDIUM |
| HTF/LTF conflict | False |
| Expiry (UTC) | 2026-12-14T14:45:00+00:00 |

Komponen skor: htf_alignment=25.0, ltf_structure=0.0, aoi_quality=10.5, momentum=0.0, rr=0.0, freshness=6.0, volatility=5.0

- Mendukung: H1 TRENDING_DOWN selaras BEARISH
- Mendukung: AOI PULLBACK_CONTINUATION M15 skor 70
- Menentang: R:R buruk (0.20)
- Konfirmasi yang dibutuhkan: M15/M5 CHoCH BEARISH terkonfirmasi; retest AOI dengan close menahan; close M1 searah trigger
- Tidak ada perintah eksekusi (`open_trade_command=false`).

## 9. Peringatan risiko

| Kode | Severity | Dampak skor | Penjelasan |
|---|---|---|---|
| WEAK_CONFIRMATION | MEDIUM | -10 | belum ada BOS/CHoCH searah di M15/M5 |
| POOR_RR | HIGH | -15 | R:R 0.20 < 1.5 |

Total penalti skor: -25

Risk manager produksi tidak disentuh oleh modul ini.

## 10. Panel MT5 (pratinjau)

| Section | Nilai |
|---|---|
| H1 Bias | DOWN |
| M15 Structure | BREAKOUT BEARISH |
| M5 Setup | LIQUIDITY_SWEEP BEARISH @2026-12-14T13:50:00+00:00 |
| M1 Trigger | FAILED_BREAKOUT BEARISH @2026-12-14T14:05:00+00:00 |
| Market State | TRENDING_DOWN |
| Current AOI | 15m-PULLBACK_CONTINUATION-1797256800000-601 PULLBACK_CONTINUATION 46839.38-46880.29768 |
| Potential Direction | BEARISH |
| Setup Type | TREND_CONTINUATION |
| Confirmation Status | UNCONFIRMED |
| Risk/Reward | 0.20 |
| Countertrend Risk | MEDIUM |
| HTF/LTF Conflict | NO |
| Invalidation Price | 46915.77774785 |
| Supporting Reasons | H1 TRENDING_DOWN selaras BEARISH; AOI PULLBACK_CONTINUATION M15 skor 70 |
| Warning Reasons | belum ada BOS/CHoCH searah di M15/M5; R:R 0.20 < 1.5 |

## 11. Known limitations

- Zona dan struktur hanya diturunkan dari OHLCV; tidak ada order book, footprint, atau data posisi institusional.
- Skor bersifat heuristic tetap (tidak dioptimasi); ambang tidak dikalibrasi pada periode independen.
- Data M1/M5/M15 forward terbatas pada yang sudah dikoleksi; jika ada TF stale, hasil berstatus `PARTIAL` dan tidak boleh dianggap lengkap.
- Tidak ada bukti profitabilitas; tidak ada klaim akurasi prediktif.
- MT5 menerima snapshot berkala; panel tidak real-time tick-by-tick.
- Jam server broker MT5 dapat berbeda dari UTC (label terpisah di panel).

## 12. Reproduksi

```bash
.venv/bin/python main.py stage8-mtf-report --export
```

_Snapshot schema: `stage8-snapshot-1.0`._
