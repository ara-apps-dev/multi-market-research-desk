# Stage 8 Phase D — Forward Collector validation

## Checkpoint 1 — Collection, append-only storage and source validation

Date: 2026-12-27. Checkpoint complete. Validation used synthetic OHLCV,
temporary stores and a mocked public exchange. No existing forward,
historical or sealed data was opened by the tests.

Five defects were reproduced before the fix: an explicit backfill could
create an older monthly partition after the timeframe had already advanced;
a gap crossing a monthly partition boundary was missed; malformed numeric
data could abort validation; unordered pages could move the cursor from the
wrong row; and a synthetic incoming batch matching the holdout ledger was
not rejected before storage.

- The latest stored timestamp per timeframe now also constrains explicit
  `since` runs. Known overlaps remain available for anomaly comparison, and
  older bars are ignored instead of written. New monthly partitions record
  the gap from the preceding stored bar without synthesizing any candles.
- Malformed timestamps and non-finite values are reported and excluded.
  Public fetch preserves raw timestamps until validation. Pagination advances
  from the largest valid timestamp within the requested range. Fetch reports
  and partition metadata record the active fallback exchange.
- The incoming validated batch is checked against the holdout hash guard
  before data writes. The rejection test used a synthetic ledger. Dry-run,
  cutoff equality, unchanged overlap values and repeat collection were
  verified in the temporary store.

Production changes were limited to `forward/collector.py`
(`9c5d4fef…f0bd0`). The new `tests/test_stage8_forward.py`
(`86503e2a…5047`) contains 9 tests. The targeted run with MTF sync and storage
passed 66 tests (2.456s); the full regression passed 554 tests (9.982s);
all 16 protected checksums matched. Before-edit copies and manifest are in
`data/backups/stage8_phase_d_20261227/`.

Phase D acceptance remains open. The next checkpoint is independent manifest
and file verification, interrupted-write recovery, and CLI behavior against
the temporary store. Live trading, paper trading, ML and order execution
remain disabled.

## Checkpoint 2 — Manifest, recoverable writes and CLI

Date: 2026-12-27. Checkpoint complete. **Phase D acceptance: COMPLETE**.

Targeted reproductions showed that a failed manifest publication could leave
new CSV rows that a retry would skip, and a run interrupted after writing
the gap log lacked a recovery marker. The collector now serializes writes
with the existing POSIX FileLock and stages one partition at a time. It
records the intended commit, publishes the CSV, and completes metadata,
manifest and gap updates. The next writable collection finishes an
interrupted commit before reading the resume watermark or fetching new data.
Gap records can be replayed without duplication. The journal and current
or staged file must agree before recovery publishes data. Read-only
verification reports a pending commit without replaying it.

Verification checks the manifest's recorded root and entries against the
recomputed chain and checks the listed files against their recorded hashes.
Missing, modified, untracked or invalid partition entries produce a failed
result. The CLI returns a nonzero status for failed verification, and
`--json` keeps stdout machine-readable by routing progress to stderr.
Dry-run and verification preserve read-only behavior. The process-restart
tests used only temporary synthetic partitions and a mocked exchange.
Forward collection's writer lock uses the existing macOS/Linux
`fcntl` implementation.

The 16-method forward test module includes seven Checkpoint 2 methods
covering interrupted publication before and after CSV replacement, metadata
and manifest agreement, gap log replay, concurrent writer exclusion,
manifest/file verification and dry-run/verify CLI behavior.
The combined collector/storage/MTF suite passed **73** tests (2.640s).
Full unittest regression passed **561** tests (9.931s). Protected checksums
matched **16/16**. Accepted source hashes are recorded in
`data/backups/stage8_phase_d_20261227/phase_d_accepted_sources.sha256`,
with the pre-edit copies and `d_b2_pre_change.sha256` alongside them.

Existing forward partitions, historical datasets, sealed holdout and
frozen research artifacts were preserved. Live trading, paper trading, ML
and order execution remain disabled. Stage 8 Phase E regression reporting
is next.
