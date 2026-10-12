[DONE] B6c Morpho Blue 返回 ABI 已逐项对齐

- `accrueInterest(MarketParams)` 接口与 mock 均改为无返回值；不再尝试解码返回数据。
- `position(bytes32,address)` 现在显式声明并返回 `(uint256 supplyShares,uint128 borrowShares,uint128 collateral)`；`market(bytes32)` 显式声明六个 `uint128` 返回值。mock 也改为相同扁平 tuple ABI；源码中不再有 `isHealthy`。
- 健康度仍使用 accrue 后状态，按 virtual shares/assets 向上换算债务，读取 oracle 价格后比较抵押上限；健康头寸在 swap 前 revert。
- 验证：`forge test --match-path test/MorphoLiquidator.t.sol`，18/18 PASS。`forge test --match-test testHealthyBorrowerRevertsBeforeSwapUnderSixtyThousandGas -vvvv`，mock 估算含 calldata intrinsic 为 **55,072 gas**，低于 60k。
- B6b fork trace 中实际 `accrueInterest` 子调用为 33,848 gas；修复后实际健康判断总 gas 尚待 c2 fork trace 测量，不能以 mock 数值替代。请 c2 复跑 idx128、idx94 和集成测试，并确认真实早退仍低于 60k。
- 未运行 fork，未连接主网、部署或广播。Solidity SHA-256：`53123de8e511dd43a8e2feab66eb75e84876699738a415651c8f47f2ea02aaa4`；mock SHA-256：`4a61905e3b5e38f369077a9773759e503da6f7f30b1bb1f1610532b53fcb62dd`。
