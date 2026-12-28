# Stage 8 — Forward Data Collection (Track B)

> Riset/analisis/visualisasi saja. Tidak ada order, tidak ada klaim profitabilitas atau akurasi prediktif. Live, paper, dan ML tetap disabled.

## 1. Ringkasan

- Schema: `stage8-forward-1.0`
- Symbol: `BTC/USDT`
- Manifest diperbarui (UTC): `2026-12-14T14:22:49.906023+00:00`
- Hash chain: OK (22 entri, root `1f23940a0bc8cfa7`)
- Timeframe tersedia: 15m, 1h, 1m, 5m

## 2. Status per timeframe

| TF | Partisi | Bar | Mulai (UTC) | Terakhir (UTC) | Sumber |
|---|---|---|---|---|---|
| 1h | 7 | 4319 | 2026-06-17T15:00:00+00:00 | 2026-12-14T13:00:00+00:00 | ccxt:binance |
| 15m | 7 | 17279 | 2026-06-17T14:30:00+00:00 | 2026-12-14T14:00:00+00:00 | ccxt:binance |
| 5m | 4 | 25919 | 2026-09-15T14:25:00+00:00 | 2026-12-14T14:15:00+00:00 | ccxt:binance |
| 1m | 4 | 129601 | 2026-09-15T14:21:00+00:00 | 2026-12-14T14:21:00+00:00 | ccxt:binance |

## 3. Verifikasi integritas file

- File diperiksa: 22
- Mismatch sha256: 0
- File hilang: 0
- Hasil: OK

## 5. Aturan & batasan

- Hanya candle **closed** disimpan (`timestamp + timeframe_ms <= now`).
- Partisi bulanan immutable di `data/forward/{tf}/`; append-only untuk timestamp yang lebih besar dari bar terakhir.
- Nilai OHLCV yang berbeda untuk timestamp tersimpan dicatat sebagai anomali dan **tidak** menimpa data lama.
- Gap dicatat ke `gaps.log`; setiap run ke `collection_log.jsonl`.
- Hash chain manifest (`sha256(prev + file_sha256)`) mendeteksi perubahan file di luar collector.
- Data forward terpisah dari dataset development/holdout Stage 4; proteksi holdout tetap aktif.
- Hanya public API CCXT tanpa API key. Tidak ada order execution.

## 6. Reproduksi

```bash
.venv/bin/python main.py stage8-collect
.venv/bin/python main.py stage8-collect --verify
.venv/bin/python main.py stage8-collect --export
```
