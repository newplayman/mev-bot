[DONE] T001 合约只读审查（快照审查，不代表实现终稿）
快照：2026-10-09 08:06:46 UTC；目标工作树仍有未跟踪文件，LiqWsNet.sol mtime 16:04:59 CST。
SHA256：contracts/LiqWsNet.sol c2416bd6b881abff4f4d2075d44f6e6e6c44a8873645670c28583467060683c4；liq-test/LiqWsNet.t.sol c724c8dcb6396eb948dc3cad4bfe9ed1625293e9b81b67873e4d6d61b0c5cfbf。
结论：当前快照不应作为资金路径已验证或可部署的证据；发现一处健康度计算偏差，另有接口事件语义及测试覆盖缺口。

- [高优先修正] `contracts/LiqWsNet.sol:258-266` 将 accrued interest 按比例加进 `totalBorrowShares`。Morpho accrue 仅更新 `totalBorrowAssets`/`totalSupplyAssets`，保持 `totalBorrowShares` 不变；标准健康检查用 position.borrowShares / 原 totalBorrowShares 向上取整。当前分母增长抵消利息，可能把可清算仓位误判为 `HEALTHY` 并跳过（偏向漏清算）。依据：[Morpho.sol accrual/liquidation/health](https://github.com/morpho-org/morpho-blue/blob/main/src/Morpho.sol)；标准 `_accrueInterest`、`_isHealthy`。
- [中] `:216-219` 以 `(repaidAssets, seizedAssetsOut)` 命名 Morpho 返回值并写入 `CandidateAttempted`。Morpho 标准返回顺序是 `(seizedAssets, repaidAssets)`（ABI 两者均 uint256，调用不因类型失败），故成功事件的两项金额会颠倒，影响操作监控。标准源码 `liquidate` return 见同上链接。
- [低/输入约束] `:210-215` 将请求的两个数量直接传给 Morpho；Morpho 标准要求 `seizedAssets`、`repaidShares` 恰有一个为零。两者都为零或都非零会被 catch 并记录候选失败，建议入口跳过并明确原因。
- 资金路径实际执行于 `:328-350`（wsNET unwrap、sNET unstake、V4、剩余 NET 走 V2、利润底线、批准还款），但本次限制为静态审查，无法证明地址/selector、同交易 unstake、V4 pool key/delta、V2 手续费与代币税行为符合 RH 部署。不得把 mock 通过当作路由证明；上线前仍需真实合约 trace/fork 验证。
- 测试 `contracts/liq-test/LiqWsNet.t.sol:29-59, 86-99, 101-130` 用 etch mock 替代 Morpho/oracle/IRM/token；mock `liquidate` 不调用 callback、不转账。测试只验证健康过滤、oracle revert、授权与候选隔离，未覆盖 callback、health accrued-interest 数学、unwrap/unstake、V4 delta/settle、V2 fee/tax 或利润保护。未运行测试或构建。
- 无需权限升级项。本报告只覆盖上述快照与测试文件；实现 agent 仍运行，后续修改需对新 SHA 重审。
