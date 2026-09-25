# ArbExecutorV1 Summary & Audit Notes

## (a) Owner-Only Functions
- `setPaused(bool _paused)`: Sets the `paused` storage boolean via `onlyOwner`. Prevents subsequent calls to `executeArb`.
- `transferOwnership(address newOwner)`: Reassigns `owner` via `onlyOwner`. Requires `newOwner != address(0)`.
- `withdraw(address token, uint256 amount)`: Transfers `token` (ERC-20 via `_safeTransfer` or native ETH if `token == address(0)`) to `owner` via `onlyOwner nonReentrant`. Destination is hardcoded to `owner`; there is no caller-specified recipient parameter.
- `executeArb(ArbPlan calldata plan)`: Initiates flash loan and swap execution via `onlyOwner whenNotPaused nonReentrant`. Enforces `deadline`, `maxBlockNumber`, `amountIn > 0`, and the post-repayment check `balanceAfter >= balanceBefore + plan.minProfit`.

## (b) External / Public Non-Owner Functions & Guards
- `onMorphoFlashLoan(uint256 assets, bytes calldata data)`: Callback invoked by Morpho Blue. Guarded by `require(msg.sender == MORPHO_BLUE)` and `require(_inFlashLoan)`. Verifies `assets == plan.amountIn`, executes legs 1 and 2, and approves exact `assets` to `MORPHO_BLUE`.
- `uniswapV3SwapCallback(int256, int256, bytes calldata)`, `pancakeV3SwapCallback(...)`, `algebraSwapCallback(...)`, `ramsesV3SwapCallback(...)`, `ramsesSwapCallback(...)`, `swapCallback(...)`: V3-style swap callbacks. Each routes to `_handleV3Callback`, which requires `expectedPool != address(0) && msg.sender == expectedPool` where `_expectedV3Callback` is set only for the duration of an active `IUniswapV3Pool.swap` call.
- `fallback(bytes calldata data)`: Callback catch-all for other V3 selector variants. Requires `_expectedV3Callback != address(0) && msg.sender == _expectedV3Callback` and calldata length >= 68.
- `unlockCallback(bytes calldata rawData)`: Uniswap V4 callback. Guarded by `require(msg.sender == POOL_MANAGER)` and `require(_inV4Unlock)`.
- `receive()`: Payable fallback with no parameters, allowing receipt of native ETH during WETH withdrawals or V4 ETH takes.

## (c) Confirmation on Arbitrary Execution / Delegatecall
- The contract contains zero occurrences of `delegatecall`.
- The contract contains no generic `execute(address, bytes)` or arbitrary target-call function. All external calls are restricted to known interfaces: `MORPHO_BLUE.flashLoan`, `POOL_MANAGER.unlock/swap/sync/settle/take`, `IUniswapV3Pool.swap`, `IUniswapV2Pair.swap/getReserves/token0/token1`, `IWETH.deposit/withdraw`, `IERC20.balanceOf`, transfer to `owner`, and `_safeTransfer`/`_safeApprove` to the pool/pair/manager/morpho.

## (d) Deviations from Spec
- No structural deviations were made.
- `_safeApprove` was implemented via low-level `call(0x095ea7b3, ...)` rather than casting to `IERC20`, because `IERC20` in `ExecSimArbV4.sol` defines only `balanceOf` and `transfer` (no `approve`), and some ERC-20 implementations do not return a boolean on approval.
- An additional `_inFlashLoan` boolean guard was added to `onMorphoFlashLoan` to ensure the callback can only execute while `executeArb` has an active flash loan in flight.

## (e) Morpho Blue Interface & Verification Flag
- As command execution and external network access are disabled in this environment, Morpho Blue's interface (`flashLoan(address token, uint256 assets, bytes calldata data)` and `onMorphoFlashLoan(uint256 assets, bytes calldata data)`) could not be independently verified against deployed bytecode or Etherscan on chain 4663, and was implemented directly from the specification provided in the prompt.
