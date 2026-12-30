# Multi-Market Research Desk

Run from the repository root:

```sh
.venv/bin/python -m dashboard.server
```

Open http://127.0.0.1:8765/. The Mac launcher named
`Buka Multi-Market Desk.command` in the conversation's outputs starts the
services if needed and opens the dashboard. The server's optional arguments
are `--port`, `--model` and `--ollama-port`. Qwen answers require the local
Ollama runtime and selected installed model.

The four cards show Kraken spot BTC/USD candle freshness and an M1
close chart, the M5 zone with invalidation and related timeframes, the
deterministic entry decision and trigger evidence, and local Qwen chat.
The page refreshes market evidence every 30 seconds while visible. The
backend reuses evidence within the same settled minute. Missing fresh
data clears the market cards and returns SKIP rather than using older
research data. Chat history lives in the current browser tab. Inference
is started by a question, and the busy badge covers dashboard requests.

The HTTP service listens on loopback and validates the host and origin of
Qwen requests. The data and chat paths have no broker integration or order
route. Analysis uses the existing closed candle and entry review engines.

Verified with real Kraken candle data and local Qwen in the browser
including the busy badge and completed answer. Eight focused tests and
588 regression tests passed. All 16 protected checksums matched.

The room view places four illustrated desks above their detail cards.
A desk's light and status represent work currently reported by the backend.
Short stages can finish between polls; the latest completion time then
appears beside the desk. Qwen's desk tracks actual model inference.
Verified the busy-to-idle transition in the browser. The updated suite
passed 590 tests and all 16 protected checksums matched.

The shared office uses layered lighting, beveled furniture and soft perspective
for a semi-3D look. Four original game-style analyst sprites are shared by the
desk and walking views. Separate sprite poses cover standby, working, coffee,
water, snack and stretch, with visible arm, cup, bottle and food movements.
Walking and drinking poses change leg, arm and head positions. Qwen Local chooses a break destination and an idle
character from the least recently selected roles, so breaks rotate across all
four desks. Desk characters also pause for occasional coffee, water, snack and stretch
animations. Snack poses use one transparent full-body image per character; the same visible props and motions appear during walking breaks. A new semi-3D prop sheet makes the coffee machine, bottled-water dispenser
and snack basket visibly sit on one shared table; the stretch corner has a
rolled mat, blocks and foam roller. Characters leave desks
sideways, use an outer aisle around desks and furniture, approach the table
from the front, and return on the same route. A bounded fallback rotation is
used if Qwen is unavailable. Reduced-motion preferences disable these trips;
the layout adapts for phones.

The entry card has focus presets for sniper, scalping, day trade, swing and
daily/position views. Sniper/scalping/day trade highlight the available
H1/M15/M5/M1 evidence; swing and daily/position remain marked unavailable until
H4/D1/W1 data is collected. These presets only change the dashboard's timeframe
emphasis. They do not create separate entry rules or relax the current
deterministic entry review.

## Validation, runtime and MT5

The validation panel reads the frozen cohort archive through SQLite in
read-only mode. It shows simulated positions, realized net costs and
returns, the 2× cost stress, observed coverage and the individual demo
gates. Zero simulated positions is an empty sample rather than a pass.

Ollama running, Qwen loaded and a Qwen question in progress are distinct
statuses, independent of the four desk animations. The dashboard's
`--mt5-files /path/to/MQL5/Files` option runs a background publisher on
closed-minute data even without a browser tab. It writes only
`stage8_mtf_snapshot.txt` there, and reports the timestamp actually
written. The indicator reads that file via its existing refresh timer.
A successful file write does not confirm what is currently on screen.

On this Mac the workspace LaunchAgent starts with the active Wine MT5
folder configured. The December 14 bridge was backed up before the first
fresh publish. An updated timestamp and the validation/runtime badges
were verified. The 601-test suite and all 16 protected checksums passed.

The app branding is Multi-Market Research Desk. The current full analysis
cards show BTC/USD. For the read-only comparison of broker BTCUSD with
Kraken BTC/USD and broker XAUUSD with public XAU/USD spot, run:

```sh
PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -m dashboard.multi_source \
  --mt5-files "$MT5_DATA_DIR/MQL5/Files"
```

The dashboard also shows the same read-only comparison under **Pembanding
sumber BTCUSD dan XAUUSD**. It refreshes at most once per minute while the page
is open and the workspace observer also collects one sample per minute. It
reports candle alignment, freshness and price differences, keeps broker and
public source values separate, and appends samples to
`data/research/multi_source_observations.sqlite`. This archive is separate from
the Stage 12 BTC/USDT cohort. The panel does not make trade decisions from
divergence.

The **Analisa XAU/USD** card runs the existing deterministic MTF analyst on
closed XAUUSD broker candles, separately from the BTC/USD Kraken analysis. The
exporter keeps up to 300 bars for M1/M5/M15/H1; the card waits until at least
100 closed bars are present on every timeframe. Public Gold API spot remains a
source-quality check and is not used as XAU OHLC history. The Qwen chat asset
selector lets Ollama explain either instrument's deterministic entry review;
Qwen cannot change the review or submit orders. XAU output is exploratory:
Stage 8 thresholds have not been independently validated or calibrated for
gold.

### Scalping BTCUSD · riset

Dasbor menampilkan jalur terpisah dari analisis multi timeframe yang sudah ada.
Jalur ini memakai feed BTCUSD MT5 dan mengevaluasi candle yang sudah tutup pada
cutoff M1. M15 menetapkan arah dengan membandingkan rata-rata empat candle
terakhir dengan empat candle sebelumnya. M5 mencari pullback yang menjaga batas
struktur enam candle. M1 memicu pola setelah breakout atau sweep-reclaim searah
M15 pada rentang lima candle sebelumnya. H1 memberi konteks tanpa menjadi
syarat entry. Candle yang
kedaluwarsa atau memiliki gap di jendela evaluasi menghasilkan status menunggu.

Tabulasi 60 candle M1 menghitung pola sebelum filter biaya. Ringkasan 24 jam
menampilkan berapa menit yang dapat dievaluasi dan menghitung maksimal satu
setup per candle M5 dan arah, juga sebelum filter biaya. Tidak ada kuota jumlah entry. Jika ekspor MT5 hanya berisi
300 candle M1, ringkasan menggunakan cakupan parsial. Kandidat
terbaru dapat tersaring oleh perkiraan spread, slippage, komisi, jarak stop/target,
risiko lot minimum, atau margin. Ambang awal riset R:R setelah estimasi biaya
adalah 1,25. Kandidat tampil di `/api/scalp-research` dan dasbor dengan order OFF.

Jalur riset S/R tambahan berjalan terpisah dan tidak mengubah continuation di atas.
Zona diambil dari swing M15 yang masih aktif; M1 harus tertutup dengan hammer /
engulfing bullish di support atau shooting-star / engulfing bearish di resistance,
lalu close harus merebut kembali sisi zona. Doji menjadi setup tertunda: candle M1
berikutnya wajib menutup melewati high doji untuk long atau low doji untuk short,
tetap di zona yang sesuai. Target mengacu ke zona lawan berikutnya,
SL berada di luar zona dengan buffer M1. Jalur menampilkan replay terpisah dan tetap
`execution=OFF`; angka OHLC replay bukan hasil fill broker dan belum menjadi strategi
DEMO yang diterima.

Simulasi exit memakai pembukaan candle M1 berikutnya sebagai perkiraan entry dan
spread dari candle sinyal yang sudah tutup. SL mengikuti ekstrem rentang M1.
TP tunggal memakai 1,25R bersih selama masih dalam ruang menuju target struktur
M5. Setelah 1R bersih tersentuh, stop pindah ke harga impas termasuk estimasi
biaya mulai candle berikutnya. Posisi yang masih terbuka ditutup pada akhir
candle ke-10. Bila SL dan TP sama-sama tersentuh dalam satu candle, simulasi
memilih SL. Gap membuat hasil posisi tidak diketahui dan menghentikan entry
baru untuk sisa hari UTC tersebut.

Replay mengizinkan satu posisi pada satu waktu, memakai lot minimum dan asumsi
profil DEMO saat ini, serta menghentikan entry harian ketika rugi bersih mencapai
batas profil. Hasil berbasis OHLC dan estimasi biaya, bukan fill broker. Jalur
ini terpisah dari setup multi-target dan menjalankan order OFF.

Perbandingan riset menjalankan aturan awal dan varian penutupan M1 kuat pada
jendela dan aturan exit yang sama. Varian ini mensyaratkan body searah minimal
sepertiga rentang candle dan close berada di sepertiga ujung searah posisi.
Keduanya juga disimulasikan dengan spread dua kali lipat. Kartu menampilkan
jumlah entry, hasil bersih, drawdown dari posisi tertutup, dan profit factor
bila ada kerugian tertutup. Varian dengan nol entry belum memberi bukti
profitabilitas.


Konteks memakai delapan candle H1 tertutup pada cutoff M1 yang sama. Continuation
berarti H1 dan M15 searah. Reversal M15 berarti M15 melawan bias H1 dan candle
terakhir M15 menembus rentang tujuh candle sebelumnya dengan penutupan. Kondisi
lain dengan data H1 yang cukup diberi label transisi. Pemicu entry tetap berasal
dari M1 setelah setup M5. Statistik simulasi mengelompokkan entry menurut label
saat sinyal muncul.


Jalur selektif menerima continuation H1/M15, pullback M5, dan pemicu M1
breakout atau sweep-reclaim dengan penutupan kuat. Estimasi biaya, R:R,
risiko lot minimum, dan margin tetap diperiksa. Reversal dan transisi masih
tampil pada hasil pembanding. Jalur selektif ini memakai simulasi next-open,
tanpa menulis intent EA.

### Detail setup awal dan scalping

Kedua metode ditampilkan berurutan di bagian atas dashboard. Setup awal
menampilkan pemeriksaan aktual BTCUSD/XAUUSD dari data MT5, termasuk
zona, invalidasi, setup M5, pemicu M1, dan target/lot jika rencana tersedia.
Rencana riset bisa memuat 1–3 target, tetapi pilot diagnostik yang ada
menerbitkan satu order dengan alokasi target pertama. Nilai preview per
simbol tidak menunjukkan order telah terkirim. Scalping BTCUSD menampilkan
satu posisi simulasi dan satu TP, dengan order MT5 OFF.
