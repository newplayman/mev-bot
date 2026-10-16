# HOOK-M2④ 合约最小改动设计稿 (UNDEPLOYED_RESEARCH_ONLY)

## 1. 架构定位与核心原则
- **定位**：仅用于离线科研审计原型，严禁链上部署；默认只读准备（0 RPC/0 部署/0 签名/0 私钥）。
- **原则**：默认拒绝未知 nonzero hook（Fail-Closed）；zero-hook (`hooks == address(0)`) 作为显式兼容分支直接放行；保留原有全部 Morpho 闪电贷、利润差额、重入锁与权限校验。

## 2. 源码演进与最小差异矩阵
| 维度 | 基准合约 (ArbExecutorV3.sol) | M1 测量变体 (ArbExecutorV3HookVariant.sol) | M2 最小安全门原型 (Prototype) |
| :--- | :--- | :--- | :--- |
| **源码 SHA256** | `1244a476794bc4023e38b4abc2f66e9ea0ad2d24fa0acf4243364b56c2d8114e` | `994494c682640f7da19817137da7d427d30c68270c835f2275cf2f5ad5ca8654` | `94d6e391e1da7f5c2e800608c01b77a42c5823252bd418a459c2b3d9976d3254` |
| **L144 逻辑** | `require(key.hooks == address(0) \|\| key.hooks == MODELED_C018_HOOK)` | `// allow all hooks: require(...)` (注释放行) | `_validateV4HookGate(key.hooks)` |
| **准入机制** | 仅放行硬编码单一 hook | 无条件放行所有 nonzero hook (测量用，非生产) | 完整地址 + 精确 runtime codehash 强绑定 |
| **Top5 状态** | 未知/拒绝 | 被动全放行 (用于离线测量) | 全部显式标记 DISABLED (fail-closed 拒绝) |
| **存储槽位** | slots 0..6 (11 字段) | slots 0..6 (11 字段) | slots 0..6 (11 字段，0 新增 slot，0 布局漂移) |

## 3. 链上最小安全门与 Registry 绑定规范
```solidity
function _validateV4HookGate(address hook) private view {
    if (hook == address(0)) return; // zero-hook 兼容分支
    require(hook.code.length > 0, "HOOK_NO_CODE");
    bytes32 expected = _getApprovedHookCodeHash(hook);
    require(expected != bytes32(0), "UNMODELED_HOOK");
    require(hook.codehash == expected, "HOOK_CODEHASH_MISMATCH");
}
```
- **MODELED_C018 (`0x08E52564Bad99E05a694b4809F397edcA417A080`)**: 已建模，绑定 `0x49881c5b157cb7306496bd6997299d350315fe5b9c8377e052cdc85743e5df0a`。
- **Top5 样本 Hooks (全部 DISABLED，返回 bytes32(0))**:
  - `0x048F2DC8a71A0321B5e119Cd577c56d0190920cc` (`0x22da73...`): before/afterSwapReturnsDelta 权限开启，未有链下结算净额确证。
  - `0x06a889870C8f83640D6816319f72e2aA579b6080` (`0x043061...`): 动态费率 (0x800000) 缺乏确定性 feeOverride 模型。
  - `0xC15b155a3094934171A15625d1a80Aba267B6080` (`0x97144f...`): 37 笔 transferFrom 0x356680b7 失败 trace 根因 UNKNOWN。
  - `0xE5e702641Ea86F4ae6cC3cDaeD2B886f976Be044` (`0xc21b1e...`): afterSwapReturnsDelta 权限开启，介入幅度未知。
  - `0xB85138cbcAe0F7ddE777138392F44fD0C995d4C0` (`0x49881c...`): 20 处 SSTORE 写入语义未明，不可单方面假设无隐式抽成。

## 4. 链上安全门 vs 链下边界与已知限制
- **链上门界限**：codehash 校验仅证明 hook 本合约部署字节未变；**绝不证明**：
  1. Hook 调用的外部代理实现/逻辑合约未升级；
  2. Hook 内部 storage 状态（治理费率、开关状态、动态黑白名单）未被改变；
  3. 动态 fee 或 ReturnDelta 介入后的真实成交收益。
- **链下必要补充**：必须补齐逐 hook 精确仿真、ReturnDelta 净额数学、存储槽追溯与动态手续费预估；严禁仅凭低 14 位或 codehash 宣称生产安全。

## 5. 存储影响与升级策略
- **存储影响**：本设计采用纯代码常量/视图函数解析，新增存储槽为 0；若改用 storage mapping 将占用 slot 7+，与链上既有冻结合约不可热替换。
- **升级策略**：不加入升级逻辑，不改动生产分支，不执行任何重部署。
