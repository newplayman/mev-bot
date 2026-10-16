# T423 独立审计局限性与证据边界规范 (LIMITATIONS)

## 1. 证据等级严格限定为 TRANSFER_SCREEN
- **观测范围**: 仅测量了代币合约在池地址 (`best_pool`) 与执行器 (`0xfa63e26dcd9524fe7b55ff69b9bf13934f919abe`) 之间串行执行 `transfer(to, amount)` 的前后真实余额差值。
- **非完整 SWAP**: 模拟调用未调用 UniswapV2/V3 池合约的 `swap(amount0Out, amount1Out, to, data)` 或 Router 的路由逻辑，未覆盖滑点、闪电贷回调、内部 fee tier 动态调整或交易对双向路由守卫。
- **禁止扩大**: 本组件成果仅证明代币基本转账损耗在被测池与测试金额下为 0 或特定 bps，**绝对不能**扩大解释为该代币在任意交易场景下均无税。

## 2. 生产准入状态全量锁定 (production_eligible = false)
- 全量 138 个代币的 `production_eligible` 字段全部强制设定为 `false`。
- 任何策略引擎、套利执行器或资金分配服务不得依据此表直接开放生产环境资金交易。
- 观察名单仅作为一级准入（v31d）过滤的参考输入。

## 3. 调用上下文与模拟特异性 (Impersonation vs Real Execution)
- **池发起转账**: `eth_simulateV1` 在测试方向 1 时，直接指定 `from: best_pool` 调用代币合约的 `transfer(EXECUTOR, amount)`。这是基于节点调试模拟环境的调用方模拟（impersonation），不需要池合约本身暴露外部转账接口，也不需要私钥签名。
- **tx.origin 与 msg.sender 区分**: 某些代币合约可能针对 `tx.origin == msg.sender` 或特定白名单路由器实行免税策略，而在真实 swap 中，代币由池合约或路由合约转出，`msg.sender` 会发生变化。

## 4. 判据退化代币隔离 (Degenerate Case Isolation)
- 代币 `0xF130C9630efA5Fd5F660C90E71aAadA344FF8D2B` 在小额转账测试中，池余额扣除量计算为 `-8105298541470917` (池余额不降反升)。
- 审计脚本自动触发 `DEGENERATE_DELTA` 判定，将其严格隔离为 `UNKNOWN`，排除在总判决策之外，杜绝将异常代币混入零税名单。

## 5. EIP-1967 代理识别局限
- 仅对标准 EIP-1967 实现插槽 (`0x360894a13ba1a3210667c828492db98dca3e2076cc3735a920a3ca505d382bbc`) 进行了直接探测。
- 对于 Diamond 代理 (ERC-2535)、UUPS 自定义插槽、透明代理自定义 admin 插槽等非标准代理，未能逐一解构其底层实现代码哈希。
