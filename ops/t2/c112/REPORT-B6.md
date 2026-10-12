[DONE] B6 健康度前置检查与 mock 测试完成

- `MorphoLiquidator.liquidate` 在任何状态写入和回调/换币前调用 Morpho `isHealthy(marketParams, borrower)`；健康仓位以 `NotLiquidatable()` 立即 revert。
- Mock 可设置健康状态；新增测试断言专用错误、swap pool 余额不变，以及执行+calldata intrinsic gas 总量低于 60,000。
- 验证：`forge test --match-test testHealthyBorrowerRevertsBeforeSwapUnderSixtyThousandGas -vvvv` 显示实测估算 38,627 gas；`forge test` mock 17/17 PASS，fork 3 项因未设置 `BASE_FORK_URL` 跳过。
- fork 复跑按指令交 c2；在 c2 fork 验收及一级抽审前不得部署。`MorphoLiquidator.sol` SHA-256：`71b1d6c143ef09685674a13632c96b444f3cc1baf0c9ae060211b92de621cb3c`。
