# Multi-Market Research Desk — indikator MT5

`Stage8MTFVisualizer` membaca snapshot riset BTC/USD atau XAU/USD dan menampilkan kondisi pasar, bias, zona, event struktur, serta peringatan dalam bahasa Indonesia. Jalankan sebagai **custom indicator** dari Navigator MT5. Biarkan Algo Trading dan izin DLL tetap nonaktif.

## Pilih folder terminal

Di terminal tujuan, buka **File → Open Data Folder**. Gunakan folder yang memuat subfolder `MQL5` sebagai `--data-dir`. Ini penting bila ada beberapa instalasi atau profil terminal. Source dan hasil kompilasi masuk ke `MQL5/Indicators`. Bridge masuk ke `MQL5/Files`. [Struktur folder MetaEditor](https://www.metatrader5.com/en/metaeditor/help/structure) · [File sandbox MQL5](https://www.mql5.com/en/docs/files/fileopen)

Pada paket resmi macOS, folder default biasanya berada di `~/Library/Application Support/net.metaquotes.wine.metatrader5/drive_c/Program Files/MetaTrader 5`. Konfirmasi lewat menu terminal sebelum menggunakan path ini. [Panduan MT5 untuk macOS](https://www.metatrader5.com/en/terminal/help/start_advanced/install_mac)

## Siapkan dan pasang

Jalankan dari root workspace Multi-Market Research Desk. Jika sudah ada data forward, perintah berikut menghasilkan laporan dan snapshot dalam `data/`.

```bash
.venv/bin/python main.py stage8-analyze --symbol BTC/USDT --asof last --export
```

Masukkan path folder terminal dari langkah sebelumnya, lalu preview pemasangan.

```bash
MT5_DATA_DIR='/path/to/terminal-data-folder'
bash mt5/install.sh --data-dir "$MT5_DATA_DIR" \
  --snapshot data/stage8_mtf_snapshot.txt --dry-run
```

Untuk pemasangan dengan kompilasi otomatis pada macOS/Wine yang sudah tersedia, jalankan:

```bash
bash mt5/install.sh --data-dir "$MT5_DATA_DIR" \
  --snapshot data/stage8_mtf_snapshot.txt --compile
```

Jika instalasi Wine khusus, atur `MT5_WINE` ke executable Wine, `MT5_WINEPREFIX` ke prefix, dan `MT5_METAEDITOR` ke `metaeditor64.exe`. Installer mengompilasi salinan sementara dan memeriksa hasil log serta file `.ex5` sebelum menyalinnya. Perubahan pada file yang sudah ada menghasilkan cadangan `.stage8-backup.*`. Secara manual, jalankan installer tanpa `--compile` atau salin source ke `MQL5/Indicators`, lalu buka `Stage8MTFVisualizer.mq5` di MetaEditor dan tekan **F7**. Periksa hasil kompilasi di Toolbox. [Kompilasi di MetaEditor](https://www.metatrader5.com/en/metaeditor/help/development/compile) · [Kompilasi melalui command line](https://www.metatrader5.com/en/metaeditor/help/beginning/integration_ide)

Di MT5, segarkan **Navigator → Indicators** lalu pasang `Stage8MTFVisualizer` pada chart BTCUSD atau XAUUSD. Kosongkan `InpBridgeFile` agar indikator memilih `stage8_mtf_snapshot.txt` untuk BTCUSD dan `stage8_xau_snapshot.txt` untuk XAUUSD. Dashboard lokal menulis kedua bridge dari data tertutup masing-masing; panel menampilkan waktu data dan tetap berstatus riset/order OFF. `InpRefreshSeconds` mengatur pembaruan, dengan default 30 detik. [Navigator MetaEditor](https://www.metatrader5.com/en/metaeditor/help/workspace/navigator)

Untuk memperbarui bridge tanpa memasang ulang indikator, jalankan:

```bash
.venv/bin/python main.py stage8-analyze --symbol BTC/USDT --asof last --export \
  --mt5-dir "$MT5_DATA_DIR/MQL5/Files"
```

## Pemeriksaan jika ada masalah

| Gejala | Pemeriksaan |
| --- | --- |
| Indikator belum muncul | Pastikan kompilasi menghasilkan `Stage8MTFVisualizer.ex5` di folder `MQL5/Indicators` milik terminal yang terbuka. Segarkan Navigator. |
| `FileOpen gagal` atau panel menunggu | Pastikan bridge ada di `MQL5/Files` terminal tersebut dan nama pada `InpBridgeFile` sama persis. Periksa tab Experts untuk pesan indikator. |
| Header tidak dikenali | Regenerasi `stage8_mtf_snapshot.txt` lewat perintah Python di atas. Baris pertama harus `STAGE8_SNAPSHOT\|stage8-snapshot-1.0`. |
| Karakter panel rusak | Kompilasi ulang source terbaru. Indikator membaca bridge sebagai UTF-8. |
| `PARTIAL`, timeframe stale, atau layer kosong | Periksa cutoff dan ketersediaan candle tertutup per timeframe. Untuk objek di luar area chart, periksa simbol, skala harga, dan `InpMaxDistancePct`. |
| Kompilasi otomatis gagal | Gunakan F7 di MetaEditor dari instalasi terminal tujuan dan periksa bahwa log menunjukkan nol error. |

Penerimaan Phase F mencakup kompilasi native dengan MetaEditor melalui Wine dan pemasangan ke folder terminal sementara. Pemasangan chart pada terminal aktif merupakan bagian dari verifikasi end-to-end Phase G.

### Panel dan agenda

Panel berada di kiri bawah secara default. Gunakan `InpPanelOnRight` dan
`InpPanelAtBottom` untuk memilih posisi. `InpShowAgenda` menampilkan agenda terdekat per kategori.
Salin `mt5/stage9_agenda.txt` ke `MQL5/Files`. Format UTF-8 per baris adalah
`epoch_detik_UTC|USD_atau_BTC|judul`. Jam pada panel menggunakan UTC.
File ini diperbarui manual. Indikator melewati acara lampau dan memilih acara
terdekat dari isi file. Jadwal awal USD berasal dari [Fed](https://www.federalreserve.gov/newsevents/2026-december.htm)
dan [BLS](https://www.bls.gov/schedule/2027/01_sched_list.htm), sedangkan expiry
BTC berasal dari [kalender CME](https://www.cmegroup.com/markets/cryptocurrencies/bitcoin/bitcoin/calendar)
dan [spesifikasi CME](https://www.cmegroup.com/markets/cryptocurrencies/bitcoin/bitcoin/specs).

## Read-only broker feed export

`ResearchFeedExporter` writes up to 300 closed M1, M5, M15 and H1 candles for
the chart's current symbol to `MQL5/Files/research_feed_<symbol>.csv`. It
includes a configurable broker label, exact symbol, collection time, server
UTC offset, OHLC, tick volume and spread points. It has no order functions.
Changing broker requires updating the label and checking that broker's symbol
alias and server offset, but does not require a code change.

To start a local read-only export, refresh **Navigator → Indicators**, then
reattach `ResearchFeedExporter` to both BTCUSD and XAUUSD so the updated
history setting loads. Set a clear source label such as `MT5_DEMO`. Files
appear separately by chart symbol. The XAU dashboard analysis needs at least
100 closed bars on each of M1/M5/M15/H1. It uses broker OHLC history; Gold API
spot is only a source-quality cross-check. XAU output is exploratory because
the current analysis thresholds have not been validated specifically for gold.
The exporter does not alter Stage 12 data. Check the Experts log if MT5 has not
loaded enough history.

The local read-only comparator accepts the terminal Files directory:

```bash
PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -m dashboard.multi_source \
  --mt5-files "$MT5_DATA_DIR/MQL5/Files"
```

It compares BTCUSD with Kraken closed OHLC candles and XAUUSD with the
timestamped public Gold API spot price. XAU is a price cross-check rather than
multi-timeframe OHLC alignment. A `STALE` or `PARTIAL` state means the broker
has not supplied a current closed bar for that timeframe.

## Read-only demo account and symbol profile

`ResearchFeedExporter` v1.20 also writes `broker_profile_BTCUSD.csv` and
`broker_profile_XAUUSD.csv` into the same `MQL5/Files` directory. Each file
contains the account mode/server/currency, balance/equity, leverage, and that
chart symbol's contract size, tick/volume constraints, execution/filling modes,
current bid/ask, and spread. It does not export the MT5 login number, credentials,
or call any trading function. The dashboard reads these files and marks them
stale after 20 seconds. Attach the exporter to both exact broker charts and
refresh Navigator after installation. A captured profile is evidence for review,
not a passed broker validation; account allowlisting and cost/fill validation
remain required.

### Export historis broker untuk replay riset

`ExportHistoryForReview` adalah script sekali jalan dan hanya membaca candle MT5. Jalankan dari Navigator → Scripts pada chart **BTCUSD**, lalu ulangi pada chart **XAUUSD**. Default `InpLookbackDays=30`; CSV ditulis ke `MQL5/Files/historical_review_30d_<SYMBOL>.csv`. Tidak ada fungsi order. Log Experts menampilkan jumlah bar dan rentang yang benar-benar tersedia; kekurangan history akan terlihat sebagai rentang/count yang lebih pendek.

Ekspor 90 hari juga tersedia, tetapi MT5 menyimpan waktu candle dalam waktu server broker. Dataset 90 hari ini mencakup perpindahan DST Eropa; konversi offset historis harus diverifikasi sebelum dipakai untuk replay UTC. Ekspor 30 hari saat ini tidak melintasi transisi DST terakhir dan menjadi langkah historis pertama.


### Sniper Scalper BTCUSD

Compile `SniperScalperBTCEA.mq5` in MetaEditor, then attach it to a BTCUSD chart. It replaces `SniperScalperEA` on that chart.
The EA evaluates M5 zones with M1 confirmation and M15/M30/H1 context.
Candle pattern boxes are shown on M1. Both Sniper panels show Break–Base–Retest as research, with status, invalidation and a dotted zone on the chart. This watch uses closed M5 and M1 candles and never supplies an order trigger. Both EA sources use `SniperWorkspace.mqh` and `SniperBreakBase.mqh` from the same directory.

Sniper Scalper 1.05 adds a DEMO-only auto-entry path. Inputs: `InpAutoTradeEnabled=true`, `InpKillSwitch=false`, hard daily net-loss cap `InpDailyLossLimitUSD=10`, per-trade equity cap `InpRiskPerTradePct=10`, allowlisted login `107098587` and server `FBS-Demo`. Each candidate is checked in order: signal bar, auto switch, kill switch, DEMO mode, login/server/USD/BTCUSD allowlist, terminal/account/MQL trade permission, no open position or order, one-entry-per-signal-bar (global variable), daily net loss from account deal history, fresh quote (<=10s), broker spec, spread, stop distance, min-lot cost-aware risk vs remaining daily budget and per-trade cap, net reward vs risk, free margin, FOK availability and `OrderCheck`. A failed check blocks the entry and is logged; any pass sends one market order with broker SL/TP from the nearest opposing zone via `CTrade`. Decisions append to `MQL5/Files/sniper_events.csv`. The panel shows the auto mode and last order status. Algo Trading must be ON in the terminal; set `InpKillSwitch=true` to block new entries. The EA never trades non-DEMO accounts.

With the dashboard pointed at the terminal's `MQL5/Files` directory, open
**Pemeriksa Entry** to see EA details, account metrics and the filterable
positions and pending orders list.

### Sniper Scalper XAUUSD

Compile `SniperScalperXAUEA.mq5` in MetaEditor, then attach it to an XAUUSD chart. It shares the M5 zones, M1 confirmation and M15/M30/H1 context of the BTC version but uses its own snapshot (`sniper_xau_workspace.csv`), journal (`sniper_xau_events.csv`) and spread input `InpMaxSpreadPrice=0.60` in price distance.

Sniper Scalper XAUUSD 1.01 adds the same DEMO-only auto-entry path (magic 20261231): `InpAutoTradeEnabled=true`, `InpKillSwitch=false`, hard daily net-loss cap `InpDailyLossLimitUSD=10`, per-trade equity cap `InpRiskPerTradePct=10`, allowlist login `107098587`, server `FBS-Demo`, currency USD, symbol `XAUUSD`. All BTC gates apply, with the duplicate guard stored as `MM_SNIPER_XAU_LAST_BAR_XAUUSD`. The $10 daily cap is measured on the whole account deal history, so BTCUSD and XAUUSD losses share the same daily budget. On the $10 demo account, XAUUSD min lot 0.01 (1 oz) has roughly $0.74 round-trip spread cost against a $1 per-trade cap, so most candidates will be blocked by the risk or net-reward gates by design. Algo Trading must be ON; `InpKillSwitch=true` blocks new entries; non-DEMO accounts are never traded.

### Sniper Zone Reaction (BTCUSD and XAUUSD)

Compile `SniperZoneReactionEA.mq5` in MetaEditor, then attach it to a BTCUSD or XAUUSD chart. It maps confirmed M15 zones with a measured departure and closed M1 reactions, then publishes a read-only snapshot `sniper_zone_reaction_<symbol>.csv` (dashboard tab Pemeriksaan Setup → Zone Reaction).

Sniper Zone Reaction 1.02 adds a DEMO-only auto-entry path (magic 20261232, comment `MMS:ZONEREACT`): `InpAutoTradeEnabled=true`, `InpKillSwitch=false`, hard daily net-loss cap `InpDailyLossLimitUSD=10`, per-trade equity cap `InpRiskPerTradePct=10`, take-profit multiple `InpRewardRisk=2.0`, allowlist login `107098587`, server `FBS-Demo`, currency USD, symbols `BTCUSD`/`XAUUSD`, spread caps `InpMaxSpreadBTC=30.0` and `InpMaxSpreadXAU=0.60`. The stop reference is the M1 sweep extreme already computed by the EA. All Sniper gates apply, with the duplicate guard stored as `MM_ZONE_REACTION_LAST_BAR_<symbol>`. The $10 daily cap is measured on the whole account deal history, shared with the Sniper Scalper EAs. Decisions append to `sniper_zone_reaction_events.csv`; the panel shows the auto mode and last order status. Algo Trading must be ON; `InpKillSwitch=true` blocks new entries; non-DEMO accounts are never traded.
