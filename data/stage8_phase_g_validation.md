# Stage 8 Phase G — End-to-end verification

Date: 2026-12-27. **Status: COMPLETE — Python/file bridge, native chart rendering
and automatic refresh verified.**

## Verified end to end

The Stage 8 CLI ran against a temporary synthetic BTC/USDT forward store
with mock exchange responses and network calls blocked. Dry-run wrote
nothing. Collection saved 320 closed bars (80 each in H1/M15/M5/M1) and
excluded four in-progress bars. CLI verification accepted the four
partitions and their manifest, and repeating collection added zero bars.
The analysis CLI exported the canonical snapshot, text bridge, diagnostic
and SVG outputs. The snapshot reported OK for all four timeframes at
2024-01-04T08:00:00Z, included 20 AOIs, and emitted no order command.
The bridge copied to the isolated terminal's MQL5/Files matched the
generated file byte-for-byte.

Full regression passed **561 tests** (9.915s). The protected manifest
matched **16/16** and the Phase F accepted source checksums matched.
Production sources, project datasets, trading configuration, the active
MT5 profile and the sealed holdout were preserved.

## Native chart gate

The installed MT5 build 6410 ran in a separate portable folder and Wine
prefix with IP traffic denied at the OS sandbox. The blocked connection
was verified before startup, and the config disabled Expert Advisors,
live trading and DLL imports. The terminal loaded the read-only smoke
script on an offline chart, but its startup receipt was never written.
A second test with a chart template and an independently compiled
read-only observer also produced no panel, chart capture or timer-refresh
receipt. That isolated run did not verify native drawing or refresh. The isolated processes were stopped. No broker login or trial
trade was attempted.

Native validation then used the existing FBS demo BTCUSD chart with Algo
Trading off. Screenshots showed the research panel and zone objects on
M5 and M15. For the controlled timer check, M5 stayed open while the
original bridge was atomically replaced at 23:22:49 local. The 23:23:35
capture showed the synthetic timestamp 2024-01-04T08:00:00+00:00,
PULLBACK and R:R 0.82. The Journal showed no indicator load or removal
in that interval. The original file was restored byte for byte and its
SHA-256 verified. The synthetic values were test data.

[MT5 portable configuration](https://www.metatrader5.com/en/terminal/help/start_advanced/start) ·
[Offline custom symbols](https://www.mql5.com/en/book/advanced/custom_symbols)
