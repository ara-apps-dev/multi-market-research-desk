# Stage 8 Phase F — MT5 installer and validation

**Date:** 2026-12-27. **Verdict:** Phase F complete for documentation,
native compilation and scoped installer validation.

- Added `mt5/install.sh` and `mt5/README_MT5.md`. The script accepts an
  explicit terminal data directory, can preview or install the source and
  bridge, and can compile with an existing Wine/MetaEditor installation.
  It preserves differing destination files as backups before replacement.
- The indicator now explicitly reads the UTF-8 bridge emitted by Python.
  Indicator logic and trading settings are otherwise unchanged.
- The installed MetaQuotes Wine 11.1 wrapper and its MetaEditor compiled
  the updated indicator in an isolated prefix. The installer ran against
  a temporary terminal data folder with spaces in its path. It used a
  separate, space-free source staging path for MetaEditor.
- Native compilation reported **0 errors, 0 warnings**, X64 Regular,
  1599 ms. Output EX5 size was 44,304 bytes, SHA-256
  `3e2786c41cc6b8068988d259cfd372d3ddac45fa861c941d3f370af849233c55`.
  The compiler returned a nonzero process status despite generating
  valid artifacts, so the installer checks the build log and the fresh EX5.
- Tested shell syntax, no-write dry run, malformed snapshot rejection,
  native compile and placement, identical re-install, backup on
  replacement, and byte-for-byte placement of a Python-generated synthetic
  UTF-8 snapshot. The installed user's terminal directory was read for
  discovery only. Chart attachment and visual inspection remain Phase G.
- Stage 8 targeted regression: **291 passed** (4.817s). Full regression:
  **561 passed** (10.093s). Protected SHA-256 checksums: **16/16 matched**.
  Live trading, paper trading, ML and execution remain disabled.

The original indicator and development documents are preserved in
`data/backups/stage8_phase_f_20261227/`. Phase F's accepted source manifest
supersedes the Phase E indicator digest to account for the UTF-8 change.
Phase G end-to-end verification is next.

[MetaEditor CLI and compile logs](https://www.metatrader5.com/en/metaeditor/help/beginning/integration_ide) ·
[MQL5 FileOpen and encoding](https://www.mql5.com/en/docs/files/fileopen)
