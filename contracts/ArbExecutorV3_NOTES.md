# ArbExecutorV3 experimental notes

This is a second-stage research prototype. It is not audited, configured for a target deployment, or approved for deployment.

## Differences from V2

- Supports ordered plans of two through four legs instead of exactly two.
- `Leg` carries an explicit venue, token pair, direction, pool key, price limit, and optional `minOut`. V2 encodes its two legs as opaque byte strings.
- V2 fee basis points are `abi.encode(uint24)` in `poolKey`; reserves determine the constant-product quote, and the caller transfers input before `swap`.
- If a plan contains any V4 leg, the entire ordered path runs during one PoolManager unlock with data passed via calldata/memory (zero storage write overhead).
- V3 callback authorization is gated to the active in-flight pool, supporting Uniswap V3, Pancake V3, Algebra, Ramses V3, Ramses, and generic V3 fallback callbacks.
- Morpho flash loan callback and post-repayment quote-balance floor (`minProfit`) are strictly retained.
- Guarded execution checks per-leg state before initiating flash loans and emits `ArbSkipped(guardIndex, observed)` on condition failure or `type(uint256).max` sentinel on read error.

## Adversarial Audit Fixes (Task T3b)

1. **BLOCKER-01 (Withdrawal API)**:
   - Implemented `withdraw(address token, uint256 amount)` restricted by `onlyOwner` and `nonReentrant`.
   - Supports ERC-20 tokens and native ETH (`address(0)`), full balance withdrawal via `type(uint256).max`, with recipient hardcoded to `owner`.
   - Emits `Withdrawn(token, recipient, amount)`. Matches V2 :313 semantics.

2. **BLOCKER-02 (Two-Step Ownership Transfer)**:
   - Implemented two-step ownership management (`transferOwnership` and `acceptOwnership`).
   - Prevents accidental single-step handover to unreachable or mistyped addresses. Emits `OwnershipTransferStarted` and `OwnershipTransferred`. Matches V2 :292-306 semantics.

3. **MAJOR-01 (V3 Fork Callbacks)**:
   - Added explicit callback selectors for PancakeSwap V3 (`pancakeV3SwapCallback`), Algebra (`algebraSwapCallback`), Ramses V3 (`ramsesV3SwapCallback`), Ramses (`ramsesSwapCallback`), and generic `swapCallback`.
   - Added a fallback handler for custom V3 fork selectors.
   - All callbacks route through `_handleV3Callback` with strict validation that `msg.sender == expectedV3`. Matches V2 :524-560 semantics.

4. **MAJOR-02 (V4 Unlock Calldata Passthrough)**:
   - Removed `activePlan` and `activeAmount` storage variables entirely.
   - Plan and asset parameters are passed into `IPoolManager.unlock(abi.encode(p, assets))` and decoded in `unlockCallback(bytes calldata data)`.
   - Retained the transient `inUnlock` reentrancy guard. Eliminates ~50k-80k gas of SSTORE/SLOAD/delete operations.

5. **MAJOR-03 (Actual Delta Settlement for V3 Partial Fills & V4 Hook Deltas)**:
   - V3 callback accepts partial fills when `pay <= expectedV3Amount`, transferring actual `pay` and moving to the next leg using actual output.
   - V4 settlement uses actual delta: settles `payAmount = uint128(-di)` and takes `dout`. Reverts if `payAmount > balanceAvailable` or output is zero.
   - Safety is guaranteed by per-leg `minOut` and global post-repayment `minProfit` hard floor.

6. **MINOR-01 (Guard Failure Sentinel)**:
   - When a guard's staticcall fails or returns malformed data, `observed` defaults to `type(uint256).max` instead of `0`.
   - Distinguishes broken or failing pool targets from legitimate zero reserves. Matches V2 :637-678 semantics.

7. **MINOR-02 (Explicit TokenOut Validation)**:
   - Added explicit verification in V2, V3, and V4 legs that `tokenOut` matches the expected paired asset and swap direction.
   - Prevents malformed off-chain route constructions from causing unexpected execution states.

8. **MINOR-03 (Redundant Wrap/Unwrap Avoidance for Native Quotes)**:
   - When `tokenQuote == address(0)` and leg 0 is a V2 or V3 pool, the borrowed WETH is not unwrapped to ETH, saving redundant unwrap and immediate deposit (~15k gas).
   - Conversions to/from ETH occur strictly at external boundaries when necessary.

## Trust assumptions

- The owner supplies honest token/pool addresses, fee values, pool keys, direction, guards, and min-out values. Those values are not discovered from trusted registries.
- The configured PoolManager and fixed Morpho Blue, WETH, and ArbSys addresses implement the expected interfaces and semantics. Constructor injection only applies to PoolManager.
- ERC-20s have standard transfer, balance, allowance, and non-rebasing behavior. Fee-on-transfer, rebasing, callback-on-transfer, and adversarial tokens are unsupported.
- V2 reserves and V3/V4 pool state are observations, not price guarantees. A guard is a bounded preflight read; it cannot prevent state changes after the read.
- The mock suite is not a substitute for fork tests, invariant review, independent audit, or deployment verification.

## Real Chain Fork Test Suite (Task T3c)

Implemented dedicated Robinhood Chain fork test suite under `contracts/foundry/test/`:
- `ArbExecutorV3Fork.t.sol`: Fork test suite with 5 comprehensive test cases covering real venues, PoolManager, Morpho Blue, and Class-D Hooks.
- `ArbExecutorV3Harness.sol`: Test-only execution harness exposing single-leg and multi-leg execution without flash loans or profit enforcement.
- Safe offline execution: skips automatically when `RH_FORK_URL` is unset (`vm.skip(true)`), with zero external RPC requests or key dependencies.
- Four representative routes chosen from `tools/tri3/incumbent_cycles.json`:
  1. Route (a) #9: Pure V3 3-leg (`Ramses V3` -> `Uniswap V3` -> `Ramses V3`).
  2. Route (b) #6: Pure V4 3-leg (91 confirmed cycles).
  3. Route (c) #2: Hooked V4 3-leg containing Class-D hook `0xe5e702641ea86f4ae6cc3cdaed2b886f976be044`.
  4. Route (d) #13: Native ETH quoted V4 3-leg testing native currency settle/take.

## Remaining Limitations & Prototype Boundaries

- **Mock Environment**: Verified exclusively in local Foundry EVM with mocks. Not audited or tested against live production bytecode or Arbitrum mainnet fork.
- **Hook Data Policy**: V4 hook swaps pass empty `hookData`. Specialized hooks requiring custom authentication, permit signatures, or parameters require additional route data schema.
- **Token Standard Compatibility**: Tokens with fee-on-transfer, transfer hooks (e.g. ERC-777), rebasing supplies, or missing return values (non-standard without return data handling outside safe wrappers) are not supported.
- **Arbitrum Precompile Specifics**: Relies on `ArbSys(0x64).arbBlockNumber()`. In environments without Arbitrum Nitro precompiles, this precompile call will fail unless mocked.
- **Prototype Status**: Forbidden for production deployment. Requires full formal review and live fork verification before any mainnet consideration.
