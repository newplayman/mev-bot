# T026 `20261008d` staging refresh

## Purpose and limits

`tools/run_tax_refresh_d.py` composes the pinned S5 refresh with the pinned trace-slot round. It writes only `/data/taxcache_staging/20261008d`; it does not deploy or activate the cache. The intended caller is rootNode after the separate T028 gate has passed. This document and the local test suite do not authorize a node run.

The runner accepts only the pinned source-C cache (SHA-256 `69007d951fdd32e78a586a71867679391f0b3932232f047d1b33a968a0f9fafc`, 1,524 OK keys), the pinned 85-row audited failure input, and the pinned bytecode pair. Its trace candidates are the intersection of actual S5 failures, keys in source C, and keys in that audited failure input. The trace phase gets a work-copy with just those eligible old records removed so the pinned `run_round` does not skip them. Only fresh successful trace records are merged; a failed trace keeps the S5 record and therefore can leave the final cache invalid.

## Runtime contract

- Actual start must be at or after 2026-10-08 12:00 UTC and before 13:00 UTC. The in-memory S5 deadline is narrowly overridden to the earlier of 13:00 UTC and start plus 3,600 seconds. The pinned S5 source file is not changed.
- The TTL is 86,400 seconds. `FULL_VALID` requires every source key to remain, no unapproved key, all 1,524 records `OK` and freshly probed since actual start, minimum expiry at or after 2026-10-09 12:00 UTC, completed phases, and zero transport failures. Slot taxonomy changes must have per-token probe evidence and a classifiable reason. A partial or failed result is valid evidence and is not promoted to `FULL_VALID`.
- RPC is restricted by the pinned client to `http://127.0.0.1:8547`, chain ID 4663, its existing read-only method allowlist, and a hard cap of 10,000 attempts. The existing P4 pause marker, S5 health checks, nice 19 priority, and head-age limit of 2 seconds are enforced. Root and `/data` usage must each remain at or below 85%.
- The wrapper never deletes an output. It refuses an existing staging directory and uses exclusive file creation. A partial directory from an interrupted attempt remains evidence and must be handled by the operator under their applicable procedure; do not rerun into it.
- `--dry-run` validates the inputs and candidate construction without RPC and without writing output. Its clock gate still applies.

## Invocation for the separately authorized node run

Run from this checkout only after the T028 gate and the task window are confirmed. Use the already-local artifact paths supplied for the task; do not put credentials in arguments.

```sh
nice -n 19 python3 tools/run_tax_refresh_d.py \
  --base-cache /path/to/pinned-source-C.json \
  --failed-keys /path/to/pinned-T004-failed-key-details.json \
  --bytecode-dir bytecode \
  --output-dir /data/taxcache_staging/20261008d
```

Exit code 0 means the dynamically calculated `FULL_VALID` criteria passed. Exit code 2 means the outcome is partial, failed, or blocked; inspect the emitted JSON and staging `probelog.json` and preserve that result. There is no deployment step in this runner. It does not set `RH_LIVE_ARMED`, send transactions, sign, or change pinned S5/trace code.

## Audit output

The staging directory contains the refreshed cache, checkpoint, and `probelog.json`; S5's own intermediate artifacts are in `s5/`. The report includes exact pinned input hashes, phase statuses, actual RPC attempts and transport failures, pause/health observations, per-key before/after records and time-versus-substantive field changes, trace outcomes, slot changes and probe evidence, and a computed verdict. A trace sample with fewer than two eligible keys is marked degenerate and excluded as a sample-level conclusion; it does not alter the all-key verdict.

The local offline tests exercise the clock and disk gates, pinned-input rejection, zero-write dry-run, trace key selection and merge, stale/non-OK/missing/extra-key rejection, degenerate denominators, and the trace work-copy contract. They make no network calls and do not prove node health or a successful refresh.
