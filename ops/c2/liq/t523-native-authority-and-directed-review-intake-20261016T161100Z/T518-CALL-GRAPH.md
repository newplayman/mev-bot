# T518 CALL-GRAPH

Candidate: `candidate-r4-native-authority-t518-20261016T155753Z-v3`

## Native state and extension

1. `ArbCoordinator.send_once()` revalidates config/evidence, calls `verify_native_ledger()` before the wallet lock at [arb_runtime_adapter.py:1501] and then reaches `_ledger_state()` while the existing wallet lock context is held at [arb_runtime_adapter.py:1507-1509]. `readonly_preflight()` also calls the same native verification path at [arb_runtime_adapter.py:1451-1455].
2. `_ledger_state()` delegates to `_verify_extension()` at [arb_runtime_adapter.py:1441-1443]. `_verify_extension()` calls `verify_native_ledger()` and then `ArbExtensionLedger.load()` at [arb_runtime_adapter.py:1314-1320].
3. `verify_native_ledger()` calls pinned `ac.NATIVE_WEI.NativeWeiLedger(path)._load(allow_pending=True)` at [arb_runtime_adapter.py:512-530]. The pinned implementation is [native_wei.py:228-307]; its `_load()` validates the native hash chain and returns nonce, cumulative/daily spend, pending/unknown, stop/fuse, rollback, and proof state. T518 maps those returned fields into `LedgerState` at [arb_runtime_adapter.py:571-612]. It does not replay settlement fees or stop flags.
4. The adapter's event pass at [arb_runtime_adapter.py:549-562] reads only reservation IDs/nonces for identity and deduplication; `verify_attempt_history()` remains the sole attempt-count and attempt-nonce source at [arb_runtime_adapter.py:571-593].
5. `ArbExtensionLedger.load()` seeds its imported state from `native_state` at [arb_runtime_adapter.py:789-809], then applies only extension events from `events[1:]` at [arb_runtime_adapter.py:810-887]. Native smoke events are not replayed by this extension parser.

## Submission call path

`arb_runtime_adapter.py` imports `official_submit_post` from `sender_primitive.py` at line 27. The CLI creates `ArbCoordinator` at line 1665 and calls `send_once()` at line 1671. Inside `send_once()`, the default callback is selected at [arb_runtime_adapter.py:1572-1575]: when no injected `submit_post` is supplied it calls `official_submit_post(ac.R2_SENDER, ...)`, then `R2Submitter.submit_once(raw_tx)`. The official callback pins the URL/User-Agent and uses one HTTPS request with an 8 second timeout at [sender_primitive.py:48-71].

Tests exercise both injected callback and `post=None` branches against numeric `127.0.0.1` fakes only: [test_bridge_integration.py:213-253] and [test_t500_native_rebase.py:168-198]. T518 did not call the production submit path, signer, RPC, or wallet lock.
