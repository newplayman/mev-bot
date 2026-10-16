# T545 production call graph (source inspection; no production invocation)

## Active CLI and imports

- `src/arb_candidate.py:1085-1087` delegates its CLI to `arb_runtime_adapter.main`; this is the reachable sender entry from the candidate CLI.
- `src/arb_runtime_adapter.py:25-29` imports `arb_candidate as ac`, the frozen sender adapter, and the same `frozen_bridge_binding` used for bridge validation.
- `src/arb_candidate.py:149` sets `R2_SENDER` only after `_checked_baseline()` validates copied frozen dependencies and their pins.

## Native anchor and extension progress

- `src/arb_runtime_adapter.py:521-526` reads the native ledger bytes and invokes only `ac.NATIVE_WEI.NativeWeiLedger(path)._load(allow_pending=True)`; the R4 adapter does not call the frozen `NativeWeiLedger.evaluate()` method. Search of the active adapter/candidate call sites found no `.evaluate()` invocation.
- `src/arb_runtime_adapter.py:563-569` re-reads and byte-compares the native source after `_load`; `src/arb_runtime_adapter.py:700-830` replays extension events. Genesis binds the source native SHA; each reserve must equal the replayed `next_nonce`; only a fully submitted and receipt-bound `settled` event advances it.
- `src/arb_runtime_adapter.py:1241-1260` requires the loaded extension state to carry the unchanged native SHA and exact replay-result digest, rejects pending/unknown/stopped, then compares latest=pending to extension `next_nonce`. It never compares chain nonce to frozen native `next_nonce` after extension progress.

## Read-only, prepare, and send paths

- `src/arb_runtime_adapter.py:1535-1540` `_ledger_state()` obtains native state and strict extension replay through `_verify_extension()`.
- `src/arb_runtime_adapter.py:1542-1559` readonly preflight validates inputs, loads that extension state, and calls `read_snapshot`; the same nonce gate is used.
- `src/arb_runtime_adapter.py:1584-1613` `send_once` performs local native readiness before lock (no pre-lock RPC), acquires `WalletLock`, reloads native+extension under lock, and calls the one `read_snapshot` used by this send.
- `src/arb_runtime_adapter.py:1649-1654` builds the signing dictionary from `snapshot.latest_nonce`; `src/arb_runtime_adapter.py:1658-1661` binds that same nonce to signed-byte SHA/length and the expected transaction hash. The signed raw bytes remain in memory only.
- `src/arb_runtime_adapter.py:1672-1689` uses one `R2Submitter` call and records the matching nonce/tx hash; `src/arb_runtime_adapter.py:1691-1718` verifies canonical receipt, closeout nonce and fee, then appends settlement with a receipt summary hash and identical nonce/tx hash. Next call reloads the hash-linked replay and advances exactly one nonce.

## Fixed submit route and test boundary

- `src/arb_runtime_adapter.py:1675-1676` with `submit_post=None` selects `official_submit_post(ac.R2_SENDER, ...)`, then the frozen `R2Submitter`.
- `src/sender_primitive.py:48-70` checks the frozen HTTPS host and User-Agent and uses an 8-second timeout; its exceptions are redacted and no retry path exists. `src/base/r2_sender.py:10,80-93` fixes `OFFICIAL_URL`, User-Agent, one `eth_sendRawTransaction`, and the no-retry submit path. These frozen files remain SHA-pinned.
- The new coordinator test patches only `official_submit_post` at the process boundary and maps that fixed route to a `127.0.0.1` fake service. It exercises the coordinator's default `submit_post=None` branch, uses an in-memory signing stub, and records no signed transaction body or secret.

## Unchanged native entry point

- `src/base/native_wei.py:308-328` still defines the frozen `evaluate()` policy. The active sender path reads `_load()` and lets the extension account for arb attempts; this candidate does not alter the native evaluator or append native daily-proof events.
