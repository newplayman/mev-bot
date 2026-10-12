[DONE] B6b 已改用 Morpho Blue 真实 ABI 与健康度公式

- 已移除 `isHealthy` 声明和调用。清算前按要求执行 `accrueInterest(mp)`，再查询 `position(keccak256(abi.encode(mp)), borrower)`、`market(id)` 与 `IOracle(mp.oracle).price()`。
- 借款资产按 Morpho Blue `toAssetsUp` 口径计算：向上舍入 `borrowShares × (totalBorrowAssets + 1) / (totalBorrowShares + 1e6)`；抵押上限按 `floor(floor(collateral × price / 1e36) × lltv / 1e18)`。债务 ≤ 上限时早退 `NotLiquidatable()`，路径在任何 swap 前。
- Mock 已移除 `isHealthy`，改为相同 `accrueInterest/position/market` ABI 与 `IOracle.price()`；新增成功清算后的 accrue 状态断言，并验证健康仓位早退、池余额不变。
- 验证：`forge test --match-path test/MorphoLiquidator.t.sol`：18/18 PASS。`forge test --match-test testHealthyBorrowerRevertsBeforeSwapUnderSixtyThousandGas -vvvv` 的 mock 实测估算（含 calldata intrinsic）为 **55,698 gas**，低于 60k；trace 显示只执行 accrual、position、market、oracle 查询后 revert。
- 已读 c2 提供的 `DATA/gen/c2/c112/forkproxy/b6_idx128_trace.txt`，确认旧版在 Morpho `isHealthy` selector 处 revert。未运行 fork；c2 需在 fork 上复跑 idx128/idx94/集成并确认真实 accrual 路径 gas<60k。未连接主网、未部署或广播。
- Solidity 源码 SHA-256：`629a997a196108773fb1a8c7369d9a80bb8b468b51c449717bbbf9285cad0b61`；mock 测试 SHA-256：`2441220426f625d90bd3abe25578088b9518b16d3e8791a8dbd406df1b7a472c`。
