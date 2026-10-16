# T538 R4 nonce authority and sender call graph

Candidate: `candidate-r4-native-authority-t538-20261016T165304Z`

## Native state and nonce gate

- `arb_runtime_adapter.py:512-530` (`verify_native_ledger`) calls the frozen `ac.NATIVE_WEI.NativeWeiLedger(path)._load(allow_pending=True)`. The adapter maps the returned state; its event scan remains limited to reservation identity and nonce provenance (`:549-562`). The T538 change does not alter `native_wei.py` or `NativeWeiLedger.evaluate()`.
- `readonly_preflight()` validates frozen native accounting state at `arb_runtime_adapter.py:1468-1475`, then calls the existing `read_snapshot()` at `:1479`. That snapshot makes the existing `latest` and `pending` reads and checks them against frozen native `next_nonce` and extension nonce state (`:1195-1245`).
- `send_once()` reads and validates the frozen ledger before the wallet lock at `:1519-1525`. That pre-lock stage has no current chain nonce observation. To preserve the existing one fresh pre-sign snapshot and avoid adding a hot-path RPC, it performs only local native accounting checks there.
- The same `send_once()` acquires the existing `WalletLock` at `:1527`, re-loads native plus extension state at `:1528-1531`, then invokes the single fresh `read_snapshot()` at `:1533`. Before reservation/signing, latest and pending must match each other, frozen native `next_nonce`, extension `next_nonce`, and neither native nor extension used-nonce sets.
- The real 11-row ledger test fixture has `next_nonce=320`, cumulative `70810646466000 wei`, 10/16 daily fee and rollback `665544816000 wei`, no pending/unknown state, one consecutive rollback, and stale proof coverage through 318. The test-only offline mapping leaves source ledger bytes unchanged.

## Production submission path (not executed)

- The runtime imports `R2Submitter`, `build_signing_dict`, and `official_submit_post` from `sender_primitive.py` at `arb_runtime_adapter.py:27`.
- CLI live mode reaches `ArbCoordinator.send_once()` at `arb_runtime_adapter.py:1691-1692`. In `send_once()`, a missing injected `submit_post` selects `official_submit_post(ac.R2_SENDER, ...)` at `:1592`, then `R2Submitter.submit_once(raw_tx)` at `:1593-1595`.
- `sender_primitive.py:48-71` checks the frozen official URL and User-Agent and makes one HTTPS POST with timeout `8.0s`; `:91-98` calls the frozen SubmitTransport once and maps failures to no-retry UNKNOWN.
- Existing loopback tests cover both `official_submit_post` callback and direct `R2Submitter(post=None)` branches in `tests/test_bridge_integration.py:213-260`. They use only a numeric `127.0.0.1` fake endpoint; no real host was contacted.

## Independent frozen bootstrap callers

- `src/create_entrypoint.py:465` loads `BootstrapProof` from `--bootstrap-dir` even when an existing ledger might be present; `:332` and `:373` pass that proof into frozen `NativeWeiLedger.evaluate()`. This is a separate create entrypoint, not called by the R4 coordinator. No change was made. If C2 later wants exact-nonce runs without proof there, its narrow change is to make bootstrap loading conditional on missing ledger or nonce mismatch and keep the frozen `evaluate()` call with `daily_proof=None` when latest=pending=`_load().next_nonce`.
- Frozen `src/base/early_smoke.py:536-539` only calls `_required_bootstrap()` when observed nonce differs from `_load().next_nonce`; at exact nonce equality it passes no proof to `evaluate()`. No change was made.
