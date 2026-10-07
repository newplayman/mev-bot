# ArbExecutorV3 experimental notes

This is a second-stage research prototype. It is not audited, configured for a target deployment, or approved for deployment.

## Differences from V2

- Supports ordered plans of two through four legs instead of exactly two.
- `Leg` carries an explicit venue, token pair, direction, pool key, price limit, and optional `minOut`. V2 encodes its two legs as opaque byte strings.
- V2 fee basis points are `abi.encode(uint24)` in `poolKey`; reserves determine the constant-product quote, and the caller transfers input before `swap`.
- If a plan contains any V4 leg, the entire ordered path runs during one PoolManager unlock. Each V4 leg checks the exact input delta before settling and taking output.
- V3 callback authorization is for one exact pool/token/amount and is cleared on payment. Morpho callback and post-repayment quote-balance floor are retained.
- Guarded execution checks per-leg state before the flash loan and emits `ArbSkipped` on an observation outside the requested interval.

## Trust assumptions

- The owner supplies honest token/pool addresses, fee values, pool keys, direction, guards, and min-out values. Those values are not discovered from trusted registries.
- The configured PoolManager and fixed Morpho Blue, WETH, and ArbSys addresses implement the expected interfaces and semantics. Constructor injection only applies to PoolManager.
- ERC-20s have standard transfer, balance, allowance, and non-rebasing behavior. Fee-on-transfer, rebasing, callback-on-transfer, and adversarial tokens are unsupported.
- V2 reserves and V3/V4 pool state are observations, not price guarantees. A guard is a bounded preflight read; it cannot prevent state changes after the read.
- The mock suite is not a substitute for fork tests, invariant review, independent audit, or deployment verification.

## Known limitations / audit notes

- Pool hooks are always called with empty `hookData`. V4 deltas must represent exact input equal to the requested amount and positive output. Hook-adjusted/partial deltas revert; hook-side effects and hook-specific trust policy are not modeled.
- V3 swaps require the callback debt to equal the full requested input. A swap stopped early by its price limit is rejected, so callers must choose a limit that allows the full amount to be consumed.
- V4 settlement follows the PoolManager `sync` / transfer / `settle` and `take` flow. Native currency is settled with ETH value. Correctness depends on the target manager's accounting semantics.
- Native ETH is represented by `address(0)` in V4 currencies. For V2/V3 legs it is bridged through the fixed WETH address. Native quote profits remain as ETH while the borrowed WETH principal is rewrapped for repayment.
- `maxBlockNumber` uses `ArbSys.arbBlockNumber()`, not Solidity `block.number`, matching V2's Arbitrum-specific protection. Local tests must install an ArbSys mock at the precompile address.
- No generic external-call path, V3 fallback callback aliases, ownership transfer, or withdrawal API is included in this prototype.
- Review the packed BalanceDelta decoding, PoolManager unlock lifecycle, guard slot derivation, native currency transitions, and untrusted pool reentrancy assumptions before any further use.
