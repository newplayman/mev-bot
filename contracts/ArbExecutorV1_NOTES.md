# ArbExecutorV1 Summary & Audit Notes

## (a) Owner-Only Functions
- `setPaused(bool _paused)`: Sets the `paused` storage boolean via `onlyOwner`. Prevents subsequent calls to `executeArb`.
- `transferOwnership(address newOwner)`: Reassigns `owner` via `onlyOwner`. Requires `newOwner != address(0)`.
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
