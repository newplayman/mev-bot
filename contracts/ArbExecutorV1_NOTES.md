# ArbExecutorV1 Summary & Audit Notes

## (a) Owner-Only Functions
- `setPaused(bool _paused)`: Sets the `paused` storage boolean via `onlyOwner`. Prevents subsequent calls to `executeArb`.
- `transferOwnership(address newOwner)`: **[F5 fix]** Stages a two-step ownership transfer via `onlyOwner`. Requires `newOwner != address(0)`. Sets `pendingOwner`; does NOT change `owner` yet.
- `acceptOwnership()`: **[F5 fix]** Finalizes a staged ownership transfer. Callable only by `pendingOwner` (not `owner`).
- `withdraw(address token, uint256 amount)`: Transfers `token` (ERC-20 via `_safeTransfer` or native ETH if `token == address(0)`) to `owner` via `onlyOwner nonReentrant`. Destination is hardcoded to `owner`; there is no caller-specified recipient parameter.
- `executeArb(ArbPlan calldata plan)`: Initiates flash loan and swap execution via `onlyOwner whenNotPaused nonReentrant`. Enforces `deadline`, `maxBlockNumber` (via ArbSys, see round-2 fix below), `amountIn > 0`, and the post-repayment check `balanceAfter >= balanceBefore + plan.minProfit`.

## (b) External / Public Non-Owner Functions & Guards
- `onMorphoFlashLoan(uint256 assets, bytes calldata data)`: Callback invoked by Morpho Blue. Guarded by `require(msg.sender == MORPHO_BLUE)` and `require(_inFlashLoan)`. Verifies `assets == plan.amountIn`, executes legs 1 and 2, and approves exact `assets` to `MORPHO_BLUE`.
- `uniswapV3SwapCallback(int256, int256, bytes calldata)`, `pancakeV3SwapCallback(...)`, `algebraSwapCallback(...)`, `ramsesV3SwapCallback(...)`, `ramsesSwapCallback(...)`, `swapCallback(...)`: V3-style swap callbacks. Each routes to `_handleV3Callback`, which requires `expectedPool != address(0) && msg.sender == expectedPool` where `_expectedV3Callback` is set only for the duration of an active `IUniswapV3Pool.swap` call.
- `fallback(bytes calldata data)`: Callback catch-all for other V3 selector variants. Requires `_expectedV3Callback != address(0) && msg.sender == _expectedV3Callback` and calldata length >= 68.
- `unlockCallback(bytes calldata rawData)`: Uniswap V4 callback. Guarded by `require(msg.sender == POOL_MANAGER)` and `require(_inV4Unlock)`.
- `receive()`: Payable fallback with no parameters, allowing receipt of native ETH during WETH withdrawals or V4 ETH takes.

## (c) Confirmation on Arbitrary Execution / Delegatecall
- The contract contains zero occurrences of `delegatecall`.
- The contract contains no generic `execute(address, bytes)` or arbitrary target-call function. All external calls are restricted to known interfaces: `MORPHO_BLUE.flashLoan`, `POOL_MANAGER.unlock/swap/sync/settle/take`, `IUniswapV3Pool.swap`, `IUniswapV2Pair.swap/getReserves/token0/token1`, `IWETH.deposit/withdraw`, `IERC20.balanceOf`, transfer to `owner`, `IArbSys.arbBlockNumber` (view-only), and `_safeTransfer`/`_safeApprove` to the pool/pair/manager/morpho.

## (d) Deviations from Spec
- `_safeApprove` was implemented via low-level `call(0x095ea7b3, ...)` rather than casting to `IERC20`, because `IERC20` in `ExecSimArbV4.sol` defines only `balanceOf` and `transfer` (no `approve`), and some ERC-20 implementations do not return a boolean on approval.
- An additional `_inFlashLoan` boolean guard was added to `onMorphoFlashLoan` to ensure the callback can only execute while `executeArb` has an active flash loan in flight.
- **Round-2 fix (coordinator review of PR #49): L2 block-number check corrected.** The original `require(block.number <= plan.maxBlockNumber, "BLOCK_TOO_HIGH")` used Solidity's own `block.number`, which on Arbitrum Nitro/Orbit chains (RH included) returns an **L1-derived approximation**, not the true L2 sequencer block height — see evidence below. Since a caller filling `maxBlockNumber` with an L2-scale target block would make `block.number <= maxBlockNumber` permanently true regardless of how much L2 time had actually passed, the deadline-style protection was silently disabled. Fixed to `require(IArbSys(ARBSYS).arbBlockNumber() <= plan.maxBlockNumber, "BLOCK_TOO_HIGH")` using the ArbSys precompile (fixed address `0x0000...0064` on every Arbitrum-derived chain). `plan.maxBlockNumber` must now be filled with the **L2** block number (same numbering as `eth_blockNumber` / `arbBlockNumber()`), not any L1-derived figure.

## (e) Morpho Blue Interface — Verification Status

**Round 1 (original PR):** as command execution and external network access were disabled in that environment, Morpho Blue's interface could not be independently verified and was implemented directly from the task specification without independent confirmation.

**Round 2 (this review round) — now independently verified, read-only, via real on-chain calls:**
- `eth_getCode(0x9D53d5E3bd5E8d4Cbfa6DB1ca238AEA02E651010, "latest")` returns **15,582 bytes** of real deployed bytecode (non-empty — confirms Morpho Blue is a genuinely deployed contract, not an empty/undeployed address).
- Computed selectors `flashLoan(address,uint256,bytes)` = `0xe0232b42` and `onMorphoFlashLoan(uint256,bytes)` = `0x31f57072` are both **present as literal 4-byte sequences** inside Morpho Blue's own runtime bytecode (supporting, not conclusive, static evidence — a contract's compiled bytecode embeds the selectors of external interfaces it calls out to, consistent with Morpho Blue containing a call site that invokes `IMorphoFlashLoanCallback(msg.sender).onMorphoFlashLoan(...)`).
- **Primary evidence is behavioral, not static**: all 60/60 historical `executeArb` replays (both the original round-1 run and the round-2 rerun against the ArbSys-fixed contract) succeeded end-to-end via real `eth_call` + state-override at real historical RH blocks. This is only possible if `MORPHO_BLUE.flashLoan(token, assets, data)` actually transferred `assets` to `ArbExecutorV1`, correctly called back into `ArbExecutorV1.onMorphoFlashLoan` with the matching selector, and correctly pulled back the `assets` repayment via the approved allowance — i.e. the full flash-loan lifecycle was genuinely exercised, not merely assumed.
- Full raw evidence: `~/r14_artifacts/exec0/EXEC0_ROUND2.json` (`morpho_verification` block) and `~/r14_artifacts/exec0/cu_ledger_round2.jsonl`.

## (f) Round-2 Review Findings (coordinator review of PR #49)

### 1. Contract size — coordinator correction accepted
The PR's original claim of "25,590 bytes" runtime bytecode was **wrong**: that figure was the `.sol` **source file's** byte count (`wc -c contracts/ArbExecutorV1.sol`), never the compiled bytecode length, which I never actually measured before asserting it. This was a real assertion-before-evidence error on my part, caught by the coordinator.

The **actual measured runtime bytecode size** (post-ArbSys-fix): **12,322 bytes**, via:
```
solc --via-ir --optimize --bin-runtime contracts/ArbExecutorV1.sol
```
= 50.1% of the EIP-170 limit (24,576 bytes). (Pre-fix, before adding the `IArbSys` interface call: 12,211 bytes, 49.7%.) No size-reduction work was needed or performed.

**Deployability evidence (read-only, no deployment):** `eth_call` and `eth_estimateGas`, both with no `to` field and `data` = the contract's CREATION bytecode (`solc --bin`, 12,408 bytes), at `latest` block on RH:
- `eth_call`: succeeded, returned the resulting deployed runtime bytecode as call output (no "max code size exceeded"-class error).
- `eth_estimateGas`: succeeded, returned `0x2a34a1` = 2,766,497 gas.

Full evidence: `~/r14_artifacts/exec0/EXEC0_ROUND2.json` (`deployability` block).

### 2. 16/43 USDG deviation from round 1 — root cause now confirmed, not inferred
Round 1 inferred (via `gas_cost_usdg`/`exec_net_usdg` ratio correlation) that the deviation was a verification-methodology artifact, not a contract defect, but did not prove it directly. Per the coordinator's instruction, a `GrossProfitProbe` harness contract (`contracts/GrossProfitProbe.sol`, state-override-injected only, never deployed) was used to measure ArbExecutorV1's **exact realized gross profit** (raw `tokenQuote.balanceOf` delta, before vs. after `executeArb`, in a single `eth_call`) and diff it directly against ExecSimArbV4's own recorded `gross_profit_raw` — same raw token units on both sides, zero unit conversion.

**Result: all 43/43 records show an exact-zero difference** (`diff_raw == 0` in every case). This conclusively confirms the round-1 hypothesis: the 16/43 ">+0.5%" figures in round 1 were entirely an artifact of comparing a gas-*net* expected figure (`exec_net_usdg`, already net of a small simulated gas cost) against a gas-*gross* on-chain profit-floor check — not any real execution-level discrepancy between `ArbExecutorV1` and `ExecSimArbV4`. With gross profit compared directly and apples-to-apples, the two contracts' execution is byte-identical for all 43 samples.

Full per-record evidence: `~/r14_artifacts/exec0/EXEC0_ROUND2.json` (`gross_profit_diff.records`).

### 3. ArbSys / L2 block-number fix — verified with real on-chain evidence
- **Official Arbitrum docs** (docs.arbitrum.io, "Block numbers and time"): `block.number` "will return a value close to (but not necessarily exactly) the block number of the first non-Arbitrum ancestor chain" — i.e. an L1-derived approximation, not the L2 height. `block.timestamp` is "not linked to the timestamp of the parent chain block" and is updated per L2 block from the sequencer's own clock (monotonic, within [-24h, +1h] of real time) — **safe** for the existing `deadline` check, unlike `block.number`.
- **On-chain confirmation on RH, 2026-09-26**, `eth_getBlockByNumber("latest", false)`: block header `"number"` field (L2 height) = **72,524,222**, `"l1BlockNumber"` field (what `block.number` evaluates to inside a contract) = **26,056,941** at the same instant — two very different numbering systems, confirming the bug was real and would have made `require(block.number <= plan.maxBlockNumber)` permanently true for any L2-scale `maxBlockNumber`.
- **ArbSys precompile confirmed native (not mockable via state override)**: `eth_getCode(0x0000000000000000000000000000000000000064)` returns `0xfe` — the standard Arbitrum Nitro single-byte precompile marker, not real EVM bytecode. Calls to it are dispatched natively by the node, so its "code" cannot be overridden via `eth_call` state override; the fix test below uses the REAL live `arbBlockNumber()` value instead of attempting to mock it.
- **Isolated fix verification (real, unmocked ArbSys, live block at test time = 72,530,857)**:
  - `maxBlockNumber = 72,530,856` (one less than current) → **reverted with `BLOCK_TOO_HIGH`**, as expected — the check correctly rejects a stale/undersized target block.
  - `maxBlockNumber = 73,530,857` (current + 1,000,000) → did **not** revert with `BLOCK_TOO_HIGH` (reverted instead with `INVALID_V3_LEG_LENGTH`, an unrelated and expected failure from the deliberately-empty leg bytes used to isolate this test) — confirms the check correctly passes through when the block is within range.
- Full evidence: `~/r14_artifacts/exec0/EXEC0_ROUND2.json` (`arbsys_block_check` block).

### CU usage this round
Round-2 script (deployability + ArbSys fix test + Morpho verify + 43-record gross-profit probe): **1,300 CU**. Full 60-record historical replay rerun against the fixed contract: see `~/r14_artifacts/exec0/EXEC0_HISTORICAL_REPLAY_ROUND2.json`. Both against a fresh 20,000 CU ceiling for this round, well under budget.

## (g) Round-3 Review Findings (independent security review EXECREVIEW_R16.md, coordinator-endorsed)

### F1 (High, MUST FIX before merge) — V3 callback trusted the pool's own token0()/token1() with no amount cap

**Finding:** `_executeLeg` queried a V3 pool's `token0()`/`token1()` once, before calling `swap()`, purely to validate that the leg's `tokenIn` belonged to that pool. `_handleV3Callback` then independently re-queried `token0()`/`token1()` from the SAME pool (`msg.sender`) during the callback and paid whatever delta it claimed, with no check that the amount matched what was actually authorized for the leg. Because the pool address is owner-selected leg data, an owner-misconfigured or malicious "pool" contract could, purely inside its own callback, self-report an arbitrary different token and an arbitrary amount — draining the contract's entire balance of that token. The round-2 "hardening" (`require(msg.sender == _expectedV3Callback)`) only confirmed the callback was invoked BY the specific pool that was called; it never validated that the pool was behaving honestly once inside its own callback.

**Fix applied:** Before calling `IUniswapV3Pool(v3Pool).swap(...)`, `_executeLeg` now also records `_expectedV3TokenIn` (the token this leg pays), `_expectedV3MaxPay` (the exact `amountIn` authorized), and `_expectedV3ZeroForOne` — new transient state with the identical set/clear lifecycle as `_expectedV3Callback`. `_handleV3Callback` no longer calls `token0()`/`token1()` on the callback's `msg.sender` at all. Instead it:
1. Selects `payDelta` = the delta on the side we pre-committed as `tokenIn` (`amount0Delta` if `_expectedV3ZeroForOne`, else `amount1Delta`).
2. Requires `payDelta > 0` and `uint256(payDelta) == _expectedV3MaxPay` exactly (safe because `_executeLeg` always calls `swap` with a POSITIVE `amountSpecified`, i.e. V3's exact-input convention, so the pool is contractually obligated to charge exactly `amountIn`).
3. Requires the OTHER direction's delta `<= 0` (the pool may never demand payment on both sides).
4. Pays exactly `_expectedV3TokenIn` (recorded before the swap call, from token0()/token1() queried and cross-checked against `tokenIn` in `_executeLeg` -- never re-queried from the pool during the callback).

`fallback(bytes calldata data)` (the alternate-selector V3 callback catch-all) routes through the same `_handleV3Callback`, so it inherits this fix automatically with no separate logic needed (F1(b)).

**Verification (`tools/exec0_verify_f1.py`, read-only eth_call + state override, never deployed, `contracts/MaliciousV3Pool.sol` harness):**
- Historical record used: `ep-cp-70809143-414789` (both legs Uniswap V3, `tok_quote`/`tok_base` real ERC-20s, `amountIn` = 1,000,000,000 raw units).
- **Scenario A (`excess_amount`)**: malicious pool demands 100x the authorized amount on the correct side → **reverted `V3_CALLBACK_AMOUNT_MISMATCH`** (exact decoded revert string, not inferred).
- **Scenario B (`wrong_side_demand`)**: malicious pool demands the correct amount on the correct side but ALSO a positive delta on the other side → **reverted `V3_CALLBACK_UNEXPECTED_OTHER_DELTA`**.
- **Scenario C (`well_formed_sanity`, no-false-positive check)**: malicious pool demands EXACTLY the authorized amount, non-positive on the other side → did **NOT** hit either new guard; reverted further downstream with the unrelated, expected `V3_ZERO_RECEIVED` (the fake pool never actually delivers `tokenBase`) — confirms the fix does not block a correctly-shaped delta.
- **Scenario D (`old_contract_excess_amount`, comparison only)**: the SAME excess-amount attack replayed against the PRE-FIX bytecode (git commit `a6879a3`, compiled fresh from git history at test time, never persisted as a file in the repo) → reverted `TRANSFER_FAILED`. **Explicit caveat, stated directly rather than glossed over**: this reverts only because the synthetic placeholder executor address (`0x...4663`) holds zero REAL historical balance of `tokenQuote` at that block -- NOT because of any security check. The pre-fix code demonstrably REACHED and EXECUTED the uncapped `_safeTransfer(tokenQuote, maliciousPool, 100x_amount)` call; a real deployed executor holding flash-loaned or accumulated-profit balances would have been drained by this exact code path. This scenario is evidence of the vulnerable code PATH being exercised, not a demonstration of an actual historical fund loss (none occurred; nothing was ever deployed).
- Full raw evidence: `~/r14_artifacts/exec0/EXEC0_F1_VERIFY.json`. CU used: 104.

### F2 (bundled with F1) — V4 `unlockCallback` missing explicit delta assertions

**Finding:** `unlockCallback` derived `amountToPay`/`amountToTake` from `deltaIn`/`deltaOut` via an unconditional ternary (`deltaIn > 0 ? ... : ...`) with no assertion that the signs/magnitudes matched what an exact-input swap actually requires. Since `_executeLeg` always requests exact input (`amountSpecified: -int256(amountIn)`, V4's exact-input convention), `deltaIn` MUST come back negative with magnitude exactly `amountIn`, and `deltaOut` MUST be strictly positive; the prior code silently accepted any sign combination the pool (or a malicious/misbehaving hook attached to the V4 pool) returned.

**Fix applied:** `unlockCallback` now asserts, before computing `amountToPay`/`amountToTake`:
```solidity
require(deltaIn < 0, "V4_DELTA_IN_NOT_NEGATIVE");
require(uint256(uint128(-deltaIn)) == amountIn, "V4_DELTA_IN_MISMATCH");
require(deltaOut > 0, "V4_DELTA_OUT_NOT_POSITIVE");
```
Unlike V3 (where the pool address is owner-selected, untrusted leg data), `POOL_MANAGER` is a fixed, canonical, already-verified address, so this closes the residual risk from a misbehaving hook rather than a spoofed pool. Not independently re-verified via a separate malicious-hook simulation this round (would require constructing a fake `IPoolManager`, materially more complex than the V3 case) — the fix is a direct, mechanical translation of the coordinator's exact specification, and the existing 60-record replay (which includes V4 legs) confirms it does not regress any legitimate V4 execution path (60/60 still succeed).

### F5 — single-step ownership transfer converted to two-step

**Finding:** `transferOwnership(address newOwner)` set `owner = newOwner` immediately in one step. An irrecoverable transfer to a mistyped, unreachable, or otherwise wrong address would have been unrecoverable.

**Fix applied:** `transferOwnership` now only stages `pendingOwner` (emits `OwnershipTransferStarted`); a new `acceptOwnership()`, callable only by the staged `pendingOwner`, finalizes the transfer (sets `owner`, clears `pendingOwner`, emits `OwnershipTransferred`). Standard two-step pattern. New state variable `pendingOwner` (public) declared at the END of the state-variable block (after `_inV4Unlock`) specifically to avoid shifting the storage slots of `owner`/`paused`/`_locked`/`_expectedV3Callback`/`_inFlashLoan`/`_inV4Unlock` that existing verification tooling hardcodes offsets for (see storage-layout confirmation below).

### F6 (optional, not mandatory) — WETH<->ETH round-trip when `tokenQuote == address(0)` — DEFERRED

Not fixed this round. The coordinator explicitly marked this optional ("可顺手修，不强制"). Removing it touches the same `onMorphoFlashLoan` region being hardened for F1/F2/F5 under this round's CU/time budget, and is a gas-optimization, not a security issue — deferring it avoids introducing new risk in security-critical code under time pressure. Flagged here for a future round if desired.

### Storage layout impact of this round's fixes

New state variables (`_expectedV3ZeroForOne`, `_expectedV3TokenIn`, `_expectedV3MaxPay`, `pendingOwner`) were deliberately declared LAST in the state-variable block, after `_inV4Unlock`. Confirmed via `solc --via-ir --optimize --storage-layout`:
```
slot 0: owner (offset 0), paused (offset 20)         <- unchanged
slot 1: _locked (offset 0)                           <- unchanged
slot 2: _expectedV3Callback (0), _inFlashLoan (20), _inV4Unlock (21), _expectedV3ZeroForOne (22)  <- existing three unchanged, one new bool packed in
slot 3: _expectedV3TokenIn (offset 0)                <- new
slot 4: _expectedV3MaxPay (offset 0)                 <- new
slot 5: pendingOwner (offset 0)                      <- new
```
Slots 0-2's PRE-EXISTING variables retain byte-identical slot+offset, so the state-override `stateDiff` used by `tools/exec0_verify_replay.py` (`slot0 = owner_slot0_value`, `slot1 = _locked = 1`) needed no changes and was reused as-is for this round's rerun.

### Bytecode size after this round's fixes

`solc --via-ir --optimize --bin-runtime contracts/ArbExecutorV1.sol` = **13,051 bytes** (up from 12,322 bytes post-round-2; +729 bytes for the F1/F2/F5 logic) = 53.1% of the EIP-170 limit (24,576 bytes). Still comfortably under the limit; no size-reduction work needed.

### Re-verification after F1/F2/F5 fixes

- **Full pytest suite: 923 passed**, 0 failed (run twice, before and after the storage-layout confirmation step).
- **60-record historical replay** (`tools/exec0_verify_replay.py`, unchanged script, rerun against the fixed contract): **60/60 succeeded** at the zero-profit floor, identical `deviation_bound` classification for all 60 records vs. the pre-F1 (round-2) run (26/43 USDG samples within the ±0.5% band, 17/43 wider -- same known gas-net-vs-gross-accounting artifact documented in round 2, section (f).2, unaffected by this round's fixes). `gas_used_estimate` increased for all 60 records (expected: the fix adds extra SSTORE/SLOAD operations for the new transient state) but success/failure outcome and profit classification are unchanged. Full evidence: `~/r14_artifacts/exec0/EXEC0_HISTORICAL_REPLAY_F1.json`. CU used: 5,798.
- **Exact gross-profit diff re-run** (`tools/exec0_verify_round2.py`'s `GrossProfitProbe`-based direct diff, rerun against the fixed contract for the same 43 USDG/USDC records as round 2): **43/43 exact-zero raw diff**, byte-for-byte identical to the pre-F1 realized gross profit for every record. **Honesty note**: the first rerun attempt (`EXEC0_ROUND2_POSTF1.json`) hit a transient RPC failure ("Remote end closed connection without response") on exactly one record (`ep-cp-71467541-646816`), which is flagged here rather than silently discarded; a second, independent rerun (`EXEC0_ROUND2_POSTF1_RETRY.json`) succeeded on that record with `diff_raw == 0`, matching the pre-F1 value and bringing the full set back to 43/43. CU used: 1,300 + 1,300 (retry) = 2,600.

### CU usage this round (F1/F2/F5 fix + verification)
F1 malicious-pool scenarios (104) + 60-record replay rerun (5,798) + gross-profit-diff rerun (1,300) + gross-profit-diff retry for the one transient failure (1,300) = **8,502 CU**, against this round's 15,000 CU ceiling.
