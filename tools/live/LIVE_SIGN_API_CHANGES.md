# R20-LIVE-SIGN: API changes after the fund-safety review (REQUEST_CHANGES round)

Audience: whoever writes `live_runner` against `ExecutorSigner` / `LiveSubmitter` (branch `r20/live-integ`).
Baseline = commit 04bd0c9 (first push of `r20/live-signer`). Everything not listed here is unchanged.

## ExecutorSigner (`tools/live/executor_signer.py`)

| Change | Impact on callers |
|---|---|
| `sign_execute_arb(..., min_profit_floor: Optional[int] = None)` new optional keyword | Optional. Pass the gas-cost floor (raw units of tokenQuote) computed for THIS tx; plans with `minProfit < floor` are refused. |
| `now` must be a finite positive int/float (NaN/inf/str/bool refused as `SignRefused`) | Only matters if you pass `now=`; default (injected clock) is fine. |
| nonce must satisfy `0 <= nonce < 2**64` | Was `>= 0`. |
| Token and pool whitelists reject the zero address / zero pool id (`ValueError`) | A native-ETH (address(0)) leg can no longer be whitelisted; use WETH. |
| `max_amount_in_by_token` with case-variant duplicate keys -> `ValueError` | |
| Instances are immutable (`__setattr__` raises `AttributeError`); `Redacted.__getstate__` raises | Do not monkey-patch signer attributes. |
| Any failure inside the eth-account signing call -> `SignRefused("signing failed")` with no `__cause__`/`__context__` | Do not rely on the underlying exception type. `KeyboardInterrupt`/`SystemExit` still propagate. |
| `load_key_file` reads bytes, uses `fullmatch`, clears its locals before raising | Behaviour for valid files unchanged (`0x` prefix optional, surrounding whitespace allowed). |
| Calldata decoder now comes from NEW module `tools/live/arbplan_decode.py`; `tools.live.verify_arbplan_calldata` is no longer imported | Importing the signer/submitter no longer pulls in `tools.shadow.pipeline` (asserted by a subprocess test). |
| All address/key regexes use `fullmatch` | Trailing newline/space in an address now fails. |

## LiveSubmitter (`tools/live/live_submitter.py`)

Constructor / config
* `SubmitterConfig.state_file: Optional[str] = None` (NEW). **Live mode requires an explicit absolute `state_file`** (state no longer follows `out_dir`). Non-live modes default to `<out_dir>/state.json`. Properties `kill_path`, `state_path` added.
* **Live mode requires** `kill_file` = non-empty ABSOLUTE path whose parent directory exists (no `~`, no relative path; the default `~/rh/secrets/LIVE_STOP` is only valid for dry_sign/refuse), `env=None` (the submitter reads `os.environ` itself), and `clock=None` or exactly `RealClock` (no `SimClock`, no subclass). Violations raise `SendRefused` at construction.
* `max_spend_wei` must be `0 < x <= ABSOLUTE_MAX_SPEND_WEI` (0.01 ETH).
* `sequencer_url` / `read_rpc_url` are stored NORMALISED (`https://<lowercase host>`); `validate_endpoint` returns the normalised URL and rejects control characters/whitespace/`\ # ? % @`.
* NEW `LiveSubmitter.close()` (also context manager): releases the state lock. **A second instance on the same `state_file` is refused (`SendRefused`, "state lock")** until the first is closed. Keep exactly one instance per process and one process per state file.
* NEW `install_signal_handlers()`: SIGTERM/SIGINT write `<out_dir>/stop.json`, then exit with code 130 (deferred until an in-progress `submit` finishes, so a booked send is never abandoned half-way). Main thread only.

`submit(...)`
* NEW optional keyword `min_profit_floor` (forwarded to the signer).
* `options={}` is now illegal (`SendRefused`); `None` = plain send; only `{"timestampMax": <int>}` is allowed. `options` is deep-copied at entry.
* `order` (Governor order-like) must describe the calldata: `order.flashloan_amount_wei == plan.amountIn` and `order.flashloan_asset` (label or address; `0x0` = WETH) must resolve to `plan.tokenQuote`, else `SendRefused`. Enforced in every mode when `order` is given; in live an order is mandatory.
* Replay protection: an `order_id` or calldata hash that was already submitted (persisted in the state file) is refused. `order_id` must `fullmatch` `[A-Za-z0-9_.:-]{1,80}`. An existing Governor reservation for the same `order_id` is NOT an error: it is the runner/ledger's pre-reservation and is upgraded by the charge (see "R20-LIVE-RUN changes folded in" below).
* `submit`/`poll_receipt` are serialised by a `threading.Lock`; the state file is re-read from disk before every charge.
* Read calls (`eth_blockNumber`, nonce reconcile) are retried up to 3 times; sends never are.
* A conditional tx rejected by the sequencer with a "... condition not met" style error (code -32000/-32003, HTTP 200, no exclusion word) returns `SubmitResult(sent=False, note="conditional_rejected")`: no halt, charge/Governor reservation/replay marks released, **nonce unchanged (re-use it)**. Any other rejection still halts (`SubmitterHalted`).
* Key 4 (Governor LIVE_TRADING) additionally re-reads the `LIVE_TRADING` environment variable on every call (both `GovernorConfig` flags must still be true).
* Kill file is fail-closed: only a clean `FileNotFoundError` under a reachable parent means "no kill"; any other `OSError`, a dangling symlink, an empty path, or a vanished parent directory counts as triggered.
* `SubmitResult.expires_at: Optional[int]` (NEW field, last position).
* dry_sign artefacts: file name is now `signed_<nonce>_<hash10>_exp<deadline>.json`; JSON gains `expires_at`, `max_block_number`, `WARNING`. **The file is a bearer transaction** (anyone holding `raw_tx` can broadcast it until it expires): keep it 0600/0700, delete after use.
* State file schema v1: adds `binding` `{address, chainId, executor}` (a mismatch refuses to start with `SendRefused`), `seen_order_ids`, `seen_calldata_hashes`. State files written by 04bd0c9 have no binding and are refused (never deployed anywhere).

Internals other code might touch
* `_send_raw(self, signed: SignedExecArb, options=None)` (was `raw: bytes`). It refuses unless this exact tx is the charged in-flight one, `keccak(raw) == tx_hash`, keys hold, kill file clear, options valid. Do not call it from the runner; use `submit`.
* `Reader.call` now raises `RpcError(kind="http")` for a non-200 status and `kind="malformed"` for a JSON-RPC id/version mismatch.
* `SimClock` / `RealClock` are exported from `live_submitter`.

## Governor (`tools/live/governor.py`, additive only)
* NEW `Governor.release_reservation(order_id) -> bool`: drops a reservation for an order that provably cost nothing (no failure/loss recorded). Used by the conditional-rejection path and the persist-failure rollback. Placed right after `_append_audit_log` so it merges cleanly with the R20-LIVE Governor (decorate it with `@_locked` after merging).
* `Governor.reserve` is NOT changed in this branch (an earlier draft added `reject_duplicate`; it was dropped because the runner legitimately pre-reserves the order id, see below). Duplicate/replayed orders are stopped by the submitter's persisted `seen_order_ids` / `seen_calldata_hashes`.

## R20-LIVE-RUN changes folded in (from `r20/live-integ@92fcf8a`, adapted to the API above)
All six edits that branch made to `executor_signer.py` / `live_submitter.py` are included, so those two files should merge without conflicts:

1. **Signer `direction`**: accepted values are now `{1, 2}` (was `{0, 1}`). `ArbExecutorV1.sol` (`struct ArbPlan`, `plan.direction == 1` at the leg-order selection) runs legA->legB iff `direction == 1` and legB->legA for ANY other value; `build_arb_plan`/`build_live_plan` emit exactly 1 or 2 (268/978 S4r orders are 2), so 0 and `>= 3` are refused even though the contract would tolerate them.
2. **Charge keeps the ledger's reservation**: if the Governor already holds a reservation for the `order_id`, `charge` re-reserves with `gas = max(worst case, existing gas)`, the SAME `target_block`, and the SAME `worst_loss_usd` (the keyword is only passed when the Governor's `reserve()` accepts it, so this works with both the current and the R20-LIVE Governor). The order's own pre-reservation is not double counted in the daily gas cap check. If persisting the charge fails, the runner's reservation is restored exactly as it was (a brand-new reservation is released).
3. **`submit(..., eoa_balance_wei=None)`** is forwarded to `Governor.evaluate(order, order_id, eoa_balance_wei=...)` (only when `evaluate` accepts the keyword).
4. **`poll_receipt`** returns the parsed fields plus `"raw"`: the full receipt dict including `logs`.
5. **Read allow-list** now includes `eth_getCode`.
6. **`RpcError.data`**: the JSON-RPC `error.data` string (<= 4096 chars, else `None`) travels with the error for revert classification; constructor `RpcError(message, code=None, kind="rpc", data=None)`.

Note for the merge: `live-integ` edited the first-push versions of `test_executor_signer.py::test_guard_direction` and added `test_run_*` tests to `test_live_submitter.py`; equivalent tests (adapted to the new `Rig(tmp_path, monkeypatch, ...)` signature and the real-clock/real-environ live mode) are already in this branch, so take THIS branch's versions of those four files.

## Deliberately NOT in this branch (review item 2)
Settling the Governor with real outcomes (`record_outcome`, USD pnl from receipts, late-receipt handling) is the `live_runner`'s job. `poll_receipt` only parses the receipt and frees the in-flight slot; until the runner settles, the Governor reservation ages out through its TTL (`expired_unknown`).

## Test-support changes (`tools/live/_live_test_support.py`)
`sim_time` fixture patches `time.time/monotonic/sleep` (live mode only accepts the real clock); `FakeRead` asserts call params (nonce reconcile must be `[signer.address, "pending"]`) and can inject transport failures; fakes echo the JSON-RPC id. Live-mode tests use `monkeypatch.setenv` for `RH_LIVE_ARMED` / `LIVE_TRADING`.
