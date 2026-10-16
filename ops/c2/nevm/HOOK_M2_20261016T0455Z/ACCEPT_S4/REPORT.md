# HOOK-M2④ 合约最小改动设计与隔离编译交付报告

本阶段经济基线仅引用 M1 已测部分 $254.66/天 与 Top5 并集 $250.10/天（29 笔正样本，全赢非净收益），整体收益上界与本设计可回收区间为 UNKNOWN；绝不承诺模型生产就绪。

## 1. 执行结论与交付状态
- **交付判定**：`PARTIAL`（设计完成，离线安全门 10/10 验证通过；目标机无 solc 编译器且禁联网，精确生产映射未闭环）。
- **运行规范**：纯只读准备（0 RPC / 0 部署 / 0 签名 / 0 交易 / 0 私钥 / 0 生产分支改动）。产物标明 `UNDEPLOYED_RESEARCH_ONLY`。

## 2. 源码演进与最小改动差异
- **基准 Solidity (`ArbExecutorV3.sol`)**: SHA `1244a476794bc4023e38b4abc2f66e9ea0ad2d24fa0acf4243364b56c2d8114e`，L144 仅允许 address(0) 及单一定值 MODELED_C018_HOOK。
- **M1 测量变体 (`ArbExecutorV3HookVariant.sol`)**: SHA `994494c682640f7da19817137da7d427d30c68270c835f2275cf2f5ad5ca8654`，L144 注释放行所有 hook（仅用于测量，不可上线）。
- **M2 原型 (`ArbExecutorV3HookGatePrototype.sol`)**: SHA `94d6e391e1da7f5c2e800608c01b77a42c5823252bd418a459c2b3d9976d3254`。引入 Fail-Closed 安全门：zero-hook 显式放行，非零 hook 必须通过完整地址与精确 runtime codehash 双重白名单强绑定。

## 3. 存储布局与接口兼容性
- **存储槽位**：保持原 slots 0..6 共 11 个状态变量，新增存储槽为 0（采用纯代码解析），与基准合约布局 100% 一致。
- **ABI 与原有防护**：保留原有 21 个外部函数及 Morpho 闪电贷、利润差额核验、重入锁、minProfit、minOut 等全部防护；不增设任何升级/提款后门。

## 4. 目标机编译尝试与离线验证
- **目标机重活 (amd-mi50)**：`nice -n 19`, `ulimit -v 4194304`, 命令 `solc --standard-json < solc_prototype_input.json`，实际退出码 127 (`command not found`)。如实记录编译器缺失缺口，绝不网络安装，不伪造编译。
- **离线语法与门验证**：本地 0.8.26 cancun viaIR 语法编译通过；离线单元测试 10/10 PASS（覆盖 zero-hook 兼容、未知 hook 拒绝、hash 漂移拒绝、Top5 disabled 拒绝、无代码拒绝）。

## 5. 安全门界限与后续生产缺口
- **Codehash 局限性**：仅锁定 hook 自身部署字节，无法感知代理合约升级、存储插槽治理篡改、动态费率波动或条件性转账拦截。
- **后续准入缺口**：Top5 pools 当前 `production_eligible=false`，后续需补齐动态费率 (0x800000) 预测、ReturnDelta 净额结算、Hook 0xC15b 37 笔 0x356680b7 失败根因排查及生产编译器固化。
