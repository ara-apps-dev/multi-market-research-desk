# Multi-Market Research Desk

Local research workspace for BTC/USD and XAU/USD source comparison. The live
dashboard analysis uses Kraken BTC/USD; its read-only multi-source comparison
checks broker BTCUSD against Kraken BTC/USD and broker XAUUSD against public
XAU/USD spot. Stage 12 remains a separate, frozen BTC/USDT validation cohort.

Current mode is research, analysis, and visualization only. Live trading,
paper trading, project ML, and all order execution are disabled. Public data
is read without exchange credentials. The physical workspace directory keeps
the `multi-market-research-desk` path used by Stage 12 LaunchAgents.

The root `main.py` commands and the BTC-specific strategy tree below are legacy
project components. They are documented for traceability and are not the
current dashboard workflow.

---

## Fitur

| Tahap | Perintah | Keterangan |
|---|---|---|
| Cek environment | `check` | Versi paket, direktori writable, data, status live, disk |
| Ambil data | `collect` | OHLCV via CCXT public API, incremental, tanpa API key |
| Backtest | `backtest` | Fee, slippage, stop loss, take profit, tanpa lookahead |
| Walk-forward | `walk-forward` | Validasi kronologis out-of-sample (train/valid/test) |
| Robustness | `robustness` | Sensitivity fee/slippage/parameter + regime pasar |
| Paper trading | `paper` | Eksekusi virtual dengan state persisten + file lock |
| Latih ML | `train-ml` | Filter LightGBM lokal (opsional) |
| Kontrol risiko | `risk` | Status, emergency stop, reset halt |
| Live | `live` | Selalu ditolak (guard) |

---

## Struktur Project

```
multi-market-research-desk/
├── main.py                   # CLI utama
├── config/settings.json      # Semua parameter
├── core/                     # Config, paths, logging
├── market_data/              # Collector CCXT + storage CSV
├── strategies/               # Indikator + strategi trend/breakout
├── execution/                # Broker simulasi + aturan exit
├── backtest/                 # Engine + metrics
├── risk/                     # Risk manager (terpisah dari strategi/AI)
├── paper/                    # Paper trading persisten + file lock
├── validation/               # Walk-forward & robustness testing
├── ml_filter/                # Dataset + LightGBM filter
├── live/                     # Guard live trading (selalu menolak)
├── tests/                    # Unit tests (unittest)
├── data/                     # Runtime: CSV, model, state (dibuat otomatis)
└── logs/                     # Runtime: log (dibuat otomatis)
```

---

## Instalasi

Prasyarat: Python 3.14 (diuji di macOS arm64 / Apple Silicon M2 Pro), koneksi internet untuk `collect`.

```bash
cd multi-market-research-desk

python3 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -r requirements.txt

python main.py check
```

### Profil MT5 DEMO lokal

Salin `config/mt5_demo_profile.example.json` menjadi
`config/mt5_demo_profile.json` jika ingin menyiapkan pilot DEMO. Contoh profil
dimulai dalam keadaan nonaktif dengan login `0`. Atur akun DEMO yang diizinkan
secara lokal pada profil dan input EA, lalu ikuti pemeriksaan di
[panduan pilot DEMO](data/stage13_demo_pilot.md). Data broker, jurnal, dan
konfigurasi per akun disimpan secara lokal.

Jika `check` menampilkan `missing_packages` kosong, environment siap.

Catatan storage: proyek ini ringan. Data 180 hari BTC/USDT 1h (4320 bar) berukuran < 1 MB. Tidak ada dependency LLM atau GPU.

---

## 1. Cek Environment

```bash
python main.py check
```

Melaporkan:

- versi Python dan platform,
- versi `ccxt`, `pandas`, `numpy`, `ta`, `lightgbm`, `scikit-learn`, `scipy`,
- direktori `data/` dan `logs/` writable,
- keberadaan dan rentang data OHLCV lokal,
- status live trading dan alasan blokirnya,
- sisa disk.

---

## 2. Ambil Data Market (Public API)

```bash
# Unduh/refresh 180 hari (default config history_days)
python main.py collect

# Ubah jumlah hari
python main.py collect --days 365

# Unduh ulang seluruh riwayat dari nol
python main.py collect --full-refresh
```

- Exchange utama: `binance`, fallback: `kraken` (diatur di `config/settings.json`).
- Hanya endpoint publik; **tidak ada API key**.
- Data disimpan di `data/ohlcv_BTCUSDT_1h.csv` (kolom: `timestamp, open, high, low, close, volume`).
- Mode incremental membuang candle yang belum closed sehingga tidak ada data setengah jadi.

---

## 3. Backtest

```bash
python main.py backtest
python main.py backtest --export
python main.py backtest --data path/ke/ohlcv.csv
```

Asumsi eksekusi (konservatif, anti-lookahead):

- Sinyal dihitung dari harga **close bar `t`**, eksekusi di **open bar `t+1`**.
- Donchian high/low memakai `shift(1)` sehingga tidak melihat bar saat ini.
- Buy fill: `price * (1 + slippage)`; sell fill: `price * (1 - slippage)`.
- Fee entry dan exit keduanya dihitung.
- Stop loss dicek sebelum take profit; gap fill memakai harga yang lebih buruk.
- Posisi dipaksa tutup di akhir data (`end_of_data`).

Parameter utama di `config/settings.json`:

- `backtest.initial_cash` (default 10.0)
- `backtest.fee_pct` (0.001 = 0.1%)
- `backtest.slippage_pct` (0.0005 = 0.05%)
- `backtest.stop_loss_atr` (2.0 ATR)
- `backtest.take_profit_atr` (4.0 ATR)

`--export` menulis `data/backtest_trades.csv` dan `data/backtest_equity.csv`.

---

## 4. Paper Trading

Paper trading memakai uang virtual, bukan dana sungguhan.

```bash
# State baru: tunggu bar baru (tidak langsung eksekusi)
python main.py paper

# Replay N bar terakhir untuk mengisi state (simulasi ulang)
python main.py paper --replay 1000

# Update data dari exchange lalu proses bar baru
python main.py paper --fetch

# Loop tiap 3600 detik
python main.py paper --fetch --loop --interval 3600
```

- State: `data/paper_state.json` (broker, risk, trade terakhir, `last_processed_ts`).
- Risk state terpisah: `data/paper_risk_state.json` (sumber kebenaran bila berbeda dari snapshot).
- File lock eksklusif: `data/paper_state.lock` mencegah dua proses memproses state yang sama.
- Bar yang sudah diproses tidak dieksekusi ulang saat resume; trade tidak tercatat ganda.
- Semua keputusan entry/exit memakai logika yang sama dengan backtest.
- Emergency stop berbasis file tetap aktif setelah restart dan tidak ikut ter-reset oleh `risk --reset`.

---

## 5. Walk-Forward Validation

```bash
python main.py walk-forward
python main.py walk-forward --export
```

- Pembagian **kronologis** (tidak diacak): default train 60% / valid 20% / test 20%.
- Mode `expanding` (default) atau `rolling`; tersedia `purge_bars` / `embargo_bars`.
- Indikator dihitung ulang per potongan data; sinyal di close `t`, eksekusi open `t+1`.
- Test period tidak dipakai untuk tuning apa pun.
- Output per fold: return, equity akhir, max drawdown, profit factor, win rate, jumlah trade,
  avg win/loss, expectancy, exposure, fee, buy-and-hold benchmark, dan selisih IS vs OOS.
- Peringatan otomatis bila jumlah trade terlalu kecil (`min_trades_warning`).
- `--export` menulis `data/walk_forward_report.json`.

---

## 6. Robustness / Sensitivity Testing

```bash
python main.py robustness
python main.py robustness --export
```

- Fee dan slippage: 0.5x, 1.0x (baseline), 2.0x.
- Parameter strategi: -10% dan +10% dari baseline (tanpa optimasi profit).
- Regime pasar: bullish, bearish, sideways, volatilitas tinggi/rendah.
- Melaporkan return, drawdown, profit factor, jumlah trade, dan delta terhadap baseline.
- Menandai parameter/skenario yang menggagalkan strategi dan risiko overfitting.
- Hasil adalah **diagnostik**, bukan rekomendasi untuk mengubah parameter demi profit.
- `--export` menulis `data/robustness_report.json`.

---

## 7. Risk Management (Terpisah dari Strategi/AI)

Diterapkan di dalam backtest dan paper trading:

- Risiko per trade: `max_risk_per_trade_pct` (default 1% equity).
- Position sizing berbasis jarak stop (ATR), dibatasi `max_position_pct` dan kas tersedia.
- Daily loss limit: `daily_loss_limit_pct` (default 3% dari equity awal hari, UTC).
- Max drawdown dari equity peak: `max_drawdown_pct` (default 10%), bersifat persisten.
- Consecutive losses: `max_consecutive_losses` (default 4).
- Minimum equity: `min_equity_usdt` (default 5 USDT).
- Minimum notional per order: `min_notional_usdt` (default 5 USDT).

Kontrol manual:

```bash
# Lihat status
python main.py risk

# Aktifkan emergency stop (memblokir semua entry baru)
python main.py risk --emergency-stop "manual alasan"

# Hapus emergency stop (perlu keputusan manual)
python main.py risk --clear-emergency

# Reset halt harian/drawdown/consecutive
python main.py risk --reset
```

Emergency stop juga dapat dipicu dengan membuat file `data/EMERGENCY_STOP`.

---

## 8. Filter ML (Opsional)

```bash
python main.py train-ml
python main.py backtest --ml-filter
```

- Model: LightGBM lokal, disimpan di `data/models/lightgbm_filter.txt` beserta laporan `*.report.json`.
- Dataset: fitur indikator + return masa lalu; label = return future > threshold.
- Split kronologis 60/20/20 (tidak acak) untuk mengurangi kebocoran data.
- Jika dependency atau data belum cukup, perintah gagal dengan pesan jelas.

Status saat ini: model dapat dilatih, tetapi metrik evaluasi berada di sekitar level acak (ROC-AUC ~0.52, precision 0 pada data test). **Filter ML belum layak dijadikan dasar keputusan trading.** Jangan mengaktifkannya sebagai "konfirmasi profit".

---

## 9. Live Trading

```bash
python main.py live
# -> Live trading dinonaktifkan: ...
```

Guard berlapis:

1. `runtime.live_trading_enabled` harus `true` (default `false`).
2. Env `BTC_TRADER_LIVE_CONFIRM` harus bernilai `I_UNDERSTAND_LIVE_RISK`.
3. Bahkan jika keduanya terpenuhi, `run_live()` tetap menolak karena eksekusi live belum diimplementasikan dan project tidak mendukung API key.

---

## 10. Menjalankan Tests

`pytest` tidak terpasang; tests memakai `unittest` bawaan Python.

```bash
.venv/bin/python -m unittest discover -s tests -t . -v
```

Cakupan: indikator (causal), strategi, broker, exit rules, backtest accounting, risk management, storage, paper trading, file lock & crash recovery, retry network, walk-forward (split/leakage/purge), robustness (fee/slippage/parameter/regime), live guard, dataset & ML.

Hasil terakhir: **112 tests, semua lulus**.

---

## Konfigurasi

Semua parameter ada di `config/settings.json` (tanpa PyYAML). Contoh bagian penting:

```json
{
  "market": { "exchange_id": "binance", "fallback_exchange_ids": ["kraken"], "symbol": "BTC/USDT", "timeframe": "1h", "history_days": 180 },
  "strategy": { "ema_fast": 20, "ema_slow": 50, "adx_min": 20.0, "donchian_window": 20, "rsi_max": 75.0 },
  "backtest": { "initial_cash": 10.0, "fee_pct": 0.001, "slippage_pct": 0.0005, "stop_loss_atr": 2.0, "take_profit_atr": 4.0 },
  "risk": { "max_risk_per_trade_pct": 0.01, "max_position_pct": 0.95, "daily_loss_limit_pct": 0.03, "max_drawdown_pct": 0.10 },
  "runtime": { "live_trading_enabled": false, "live_confirm_env": "BTC_TRADER_LIVE_CONFIRM" }
}
```

---

## Hasil Verifikasi Nyata (11 Des 2026)

Data: BTC/USDT 1h dari Binance public API, 4320 bar (13 Jun 2026 16:00 UTC - 10 Des 2026 15:00 UTC).

Backtest baseline `trend_breakout` (fee 0.1%, slippage 0.05%):

| Metrik | Nilai |
|---|---|
| Total return | **-4.75%** |
| Equity akhir | 9.52 USDT (dari 10.00) |
| Max drawdown | -7.21% |
| Jumlah trade | 22 |
| Win rate | 36.4% |
| Profit factor | 0.62 |
| Expectancy/trade | -0.0216 USDT |
| Fee dibayar | 0.3342 USDT |
| Exposure | 10.5% bar |

Walk-forward (60/20/20, expanding, 3 fold):

| Fold | IS return (valid) | OOS return (test) | Trade OOS | Buy & hold OOS |
|---|---|---|---|---|
| 0 | -4.34% | 0.00% | 0 | -19.95% |
| 1 | -3.37% | 0.00% | 0 | -8.36% |
| 2 | -0.41% | 0.00% | 0 | -20.35% |

Total trade out-of-sample = 0. **Tidak cukup bukti untuk menyimpulkan edge.** Peringatan
"statistik belum kuat" muncul untuk semua fold.

Robustness (ringkas):

- Fee 0.5x: -4.52%; baseline: -4.75%; fee 2x: -6.66%.
- Slippage 0.5x: -5.34%; baseline: -4.75%; slippage 2x: -10.02% (PF 0.27).
- Semua variasi parameter ±10% tetap negatif (return -0.30% s/d -6.15%).
- Regime: bullish positif pada dua window (+22.43%, +7.69%), bearish negatif
  (-2.20%, -12.75%, -34.88% dengan 0 trade), sideways +1.87% (2 trade).
- `slippage x2` menurunkan return -5.27% dari baseline; satu window bearish/volatilitas
  tinggi tidak menghasilkan trade sama sekali.

**Kesimpulan jujur: strategi baseline belum terbukti profitable maupun memiliki edge
out-of-sample. Tidak ada tuning yang dilakukan untuk memperbaiki angka ini.** Jangan
gunakan uang sungguhan berdasarkan hasil ini.

Catatan hasil ML: ROC-AUC test ~0.52 dengan precision/recall 0 pada threshold 0.55. Model belum memberi edge.

---

## Troubleshooting

| Masalah | Solusi |
|---|---|
| Exchange utama gagal (geo-block) | Collector otomatis pindah ke `kraken`; cek log |
| `FileNotFoundError` data belum ada | Jalankan `python main.py collect` |
| `pytest` tidak ditemukan | Gunakan `python -m unittest`, bukan pytest |
| Warning `eval_set` LightGBM | Deprecation warning dari library, tidak memengaruhi hasil |
| Emergency stop tidak hilang | `python main.py risk --clear-emergency` |
| Disk penuh | Hapus `data/backtest_*.csv` atau kurangi `history_days` |

---

## Keamanan & Batasan

- Spot long-only, tanpa leverage, tanpa short.
- Tidak ada API key, tidak ada withdrawal, tidak ada order nyata.
- Live trading selalu ditolak pada versi ini.
- Backtest memakai asumsi fill konservatif, tetapi tetap tidak memodelkan slippage ekstrem, likuiditas, atau downtime exchange.
- Performa historis bukan jaminan hasil masa depan.
