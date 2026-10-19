# RH 执行器粉尘永久 DoS 修复报告（`RH_SWEEP`）

> **报告版本**：2026-10-19 交付版  
> **依据条目**：`reports/rhinc_t1r_20261019/MAINLINE_REPORT_CN.md` 第 2.B.5 节「粉尘导致永久 DoS」修复建议  
> **实测证据依据**：`reports/rh_incremental_20261017/REPORT.md` 第 8 节末段（`0x316731dc...` / `0xb852e17f...` 因 `EmptyCollateral()` 拒绝），以及 `reports/rhinc_t1r_20261019/B_FWD/REPORT_B_FWD_CN.md` 第 3.2 节  
> **合规约束**：全程离线，零实盘连接，只读访问家庭节点 `http://192.168.3.111:8547`，原件零修改（sha256 冻结），临时目录运行 forge 且每个 fork 测试独立进程。

---

## 0. 核心结论与执行摘要

1. **缺陷闭环与修复实现**：
   - **机理**：原合约 `RhMorphoWwsNetExecutor.sol` 在 `execute` 开头执行严格的零余额前置断言 `_requireZero(USDG/WWSNET/WSNET/NET, true)`。若有任何外部粉尘注入合约（无论是链上意外残留还是恶意注入 1 wei），合约会被永久锁定（DoS），后续任何清算均报 `PreexistingBalance` 回滚。
   - **遵照原则**：**严格不放宽 `execute` 的零余额检查**，坚决不采用预存余额兜底；新增仅 owner 可调用的 `sweep(token)` 函数，在会话空闲期将四种受管辖资产（USDG、WWSNET、WSNET、NET）的粉尘全额安全转出至 `owner`（唯一合法受益人），恢复零资产基线。
2. **保护机制 100% 保持**：
   - 零交易资产基线、固定市场与退出路径、immutable owner、会话回调校验、精确偿债、最低利润校验等全部原有保护机制均原样保留，新增函数零放宽任何既有检查。
3. **反例与正例全套测试验证（全部 Exit 0）**：
   - 离线测试套件：**22 项测试全部通过（20 项合成测试 + 2 项报价离线测试，0 失败，0 跳过）**；
   - 真实状态 Fork 测试套件：**6 项独立进程测试全部通过（退出码均为 0）**，包含历史参考清算交易精确复现与 Fork 环境下的 `sweep` 防护及清算闭环验证。
4. **原件哈希未变**：
   - `contracts/RhMorphoWwsNetExecutor.sol` 与 `tests/rh_incremental/RhMorphoWwsNetExecutor.t.sol` 保持 100% 原始字节不变。

---

## 1. 原件哈希与改动逐项差异

### 1.1 原件哈希核验（SHA256 零漂移）

| 文件路径 | 状态 | SHA256 校验和 |
|---|---|---|
| `contracts/RhMorphoWwsNetExecutor.sol` | **原件冻结未改** | `ba05ed2f6b336518e57bb4ea46a9b45cdc286cf762e07ea2e85b2a9e4c4ad6da` |
| `tests/rh_incremental/RhMorphoWwsNetExecutor.t.sol` | **原件冻结未改** | `28dd921f34113f117c2e6acc2c691dfd70c8e2ab701810c2bb70de6367e0db6c` |

### 1.2 新版合约文件清单

| 文件路径 | 说明 |
|---|---|
| `reports/rhinc_t1r_20261019/RH_SWEEP/RhMorphoWwsNetExecutorSweep.sol` | 交付目录新版合约文件（包含 `sweep` 与 `Swept` 事件） |
| `contracts/RhMorphoWwsNetExecutorSweep.sol` | 根目录合约副本（与产出目录文件 100% 字节一致） |
| `reports/rhinc_t1r_20261019/RH_SWEEP/RhMorphoWwsNetExecutorSweep.t.sol` | 交付目录扩充后的测试文件（含全套反例与 Fork 测试） |
| `tests/rh_incremental/RhMorphoWwsNetExecutorSweep.t.sol` | 根目录测试副本（与产出目录文件 100% 字节一致） |

### 1.3 逐项差异对比（Diff）

```diff
--- contracts/RhMorphoWwsNetExecutor.sol	2026-10-19 14:33:39
+++ contracts/RhMorphoWwsNetExecutorSweep.sol	2026-10-19 22:11:39
@@ -28,7 +28,8 @@
 /// @dev Only the observed Morpho -> unwrap -> unstake -> taxed NET/V2 exit.
 ///      The 997/1000 V2 quote is a candidate assumption until real fork acceptance.
 ///      Profit is paid only to the immutable owner after all obligations settle.
-contract RhMorphoWwsNetExecutor {
+///      Includes owner sweep to resolve dust denial-of-service without relaxing execute zero-balance checks.
+contract RhMorphoWwsNetExecutorSweep {
     address public constant MORPHO = 0x9D53d5E3bd5E8d4Cbfa6DB1ca238AEA02E651010;
     address public constant USDG = 0x5fc5360D0400a0Fd4f2af552ADD042D716F1d168;
     address public constant WWSNET = 0x63C12667638f2Ae6fC6ae09B43D98Ec84a8586eA;
@@ -69,6 +70,7 @@
     error PayoutMismatch();
     event Executed(address indexed borrower, uint256 repaidShares, uint256 collateralReceived,
         uint256 netSent, uint256 pairReceived, uint256 debtPaid, uint256 usdOutput, uint256 usdProfit);
+    event Swept(address indexed token, address indexed recipient, uint256 amount);
 
     constructor(address owner_) {
         if (block.chainid != CHAIN_ID) revert WrongChain();
@@ -121,6 +123,18 @@
         delete callbackCollateral; delete callbackNetInput; delete callbackPairReceived;
     }
 
+    function sweep(address token) external returns (uint256 amount) {
+        if (session != Session.Idle) revert InvalidSession();
+        if (msg.sender != owner) revert Unauthorized();
+        if (block.chainid != CHAIN_ID) revert WrongChain();
+        if (token != USDG && token != WWSNET && token != WSNET && token != NET) revert InvalidParameters();
+        amount = IRhToken(token).balanceOf(address(this));
+        if (amount > 0) {
+            _transfer(token, owner, amount);
+        }
+        emit Swept(token, owner, amount);
+    }
+
     function onMorphoLiquidate(uint256 repaidAssets, bytes calldata data) external {
         if (msg.sender != MORPHO) revert Unauthorized();
         if (session != Session.AwaitingCallback || data.length != 32 ||
```

---

## 2. 原有保护机制未被放宽的逐条核对

| 保护机制维度 | 原合约设计标准 | 新版合约实现状态 | 放宽风险核对 |
|---|---|---|---|
| **零交易资产基线** | `execute` 开始前必须检查 4 种资产余额为 0（`PreexistingBalance`），清算后抵押品/中间资产归零（`ResidualBalance`），利润全额付给 owner 且 USDG 归零 | 原样保留每一行检查，未对任何检查做弱化或放宽；`sweep` 仅在清算前/后空闲时段被动恢复零余额 | **未放宽**（100% 保持） |
| **固定市场与退出路径** | 仅允许单一 Morpho 市场 `0xaa586d...`，固定 `WWSNET -> unwrap -> WSNET -> unstake -> NET -> Uniswap V2 Pair -> USDG` 路径 | 市场参数 `marketParams()` 及 `onMorphoLiquidate` 流程完全未改，无任何新增路由逻辑 | **未放宽**（100% 保持） |
| **Immutable Owner** | `owner` 地址由构造函数初始化为 immutable，执行入口和受益人均锁定为 owner | `owner` 依然为 immutable；`sweep` 提取的粉尘唯一接收方为 `owner`，无任何第三方提款路径 | **未放宽**（100% 保持） |
| **会话回调校验** | `session` 严格状态机（Idle -> AwaitingCallback -> CallbackRunning -> CallbackComplete），带随机哈希 `sessionTag` 校验与重入锁定 | 原有状态机校验逻辑完全未改；`sweep` 首行强校验 `if (session != Session.Idle) revert InvalidSession();`，坚决禁止清算过程中被调用 | **未放宽**（100% 保持） |
| **精确偿债检查** | 校验 `repaid == callbackDebt` 且 `callbackOutput >= callbackDebt`，防止贷方不完全扣款或静默跳过 | 逻辑 100% 保持，未做任何修改 | **未放宽**（100% 保持） |
| **最低利润校验** | 校验 `profit >= minProfit`，任何低于预期或非正收益均触发整体原子回滚 | 逻辑 100% 保持，未做任何修改 | **未放宽**（100% 保持） |
| **目标代码与协议身份** | 构造与执行期双重读取 10 个协议合约 codehash，比对 `targetCodeIdentity` | 逻辑 100% 保持，未做任何修改 | **未放宽**（100% 保持） |

---

## 3. 反例测试与安全性全套验证

在 `RhMorphoWwsNetExecutorSweep.t.sol` 中，针对 `sweep` 函数的攻击面与反例边界进行了完备的测试覆盖：

```mermaid
flowchart TD
    A["调用 sweep(token)"] --> B{"session == Session.Idle ?"}
    B -- "否 (清算进行中)" --> B1["Revert: InvalidSession()"]
    B -- "是" --> C{"msg.sender == owner ?"}
    C -- "否 (未授权调用)" --> C1["Revert: Unauthorized()"]
    C -- "是" --> D{"block.chainid == 4663 ?"}
    D -- "否 (非目标链)" --> D1["Revert: WrongChain()"]
    D -- "是" --> E{"token in [USDG, WWS, WS, NET] ?"}
    E -- "否 (非预期代币/恶意地址)" --> E1["Revert: InvalidParameters()"]
    E -- "是" --> F["查询 balanceOf(this)"]
    F --> G{"balance > 0 ?"}
    G -- "是" --> H["_transfer(token, owner, balance)"]
    G -- "否" --> I["跳过转账 (返回 0)"]
    H --> J["Emit Swept(token, owner, balance)"]
    I --> J
```

### 3.1 专门反例测试设计

1. **反例 1：非 owner 调用被拒（`Unauthorized`）**
   - **测试**：`test_sweep_unauthorizedCallerReverts()`
   - **断言**：非 owner 账户 `0x5555` 调用 `sweep(USDG)`，精准捕获 `RhMorphoWwsNetExecutorSweep.Unauthorized.selector` 回滚。
2. **反例 2：在清算执行过程中调用被拒（`InvalidSession`）**
   - **测试 A**：`test_sweep_inSessionAwaitingCallbackReverts()`
     在 `Session.AwaitingCallback` 期间（Morpho 刚接收清算但尚未进入回调），外部或重入尝试调用 `sweep`，精准捕获 `InvalidSession.selector` 回滚。
   - **测试 B**：`test_sweep_inSessionCallbackRunningReverts()`
     在 `Session.CallbackRunning` 期间（Pair 执行 swap 期间触发调用），尝试调用 `sweep`，精准捕获 `InvalidSession.selector` 回滚。
3. **反例 3：对非预期代币调用的行为（`InvalidParameters`）**
   - **测试**：`test_sweep_unexpectedTokenReverts()`
   - **覆盖**：
     - 零地址 `address(0)`：拒绝 `InvalidParameters()`；
     - 随机外部代币 `0x111122223333444455556666777788889999aAaa`：拒绝 `InvalidParameters()`；
     - 协议非代币核心合约（Morpho / Pair 地址）：拒绝 `InvalidParameters()`。
   - **设计目的**：杜绝向未知/恶意外部合约发起 `transfer` 调用，防止恶意代币重入或行为失控。
4. **反例 4：跨链调用被拒（`WrongChain`）**
   - **测试**：`test_sweep_wrongChainFails()`
   - **断言**：当 `block.chainid != 4663`（如以太坊主网 chainid 1）时调用 `sweep`，精准捕获 `WrongChain.selector` 回滚。

### 3.2 功能完整性与 DoS 解除验证

1. **四资产独立清理与零余额表现**：
   - **测试**：`test_sweep_cleansDustForEachAssetAndEmitsEvent()`
   - **验证**：分别对 USDG、WWSNET、WSNET、NET 四种资产注入粉尘，owner 调用 `sweep` 后代币全额转给 owner，合约余额归零，触发 `Swept` 事件；当余额为 0 时调用安全返回 0。
2. **永久 DoS 的产生与完整恢复闭环**：
   - **测试**：`test_sweep_resolvesDustDosAndEnablesSubsequentExecution()`
   - **流程**：
     - Step 1：基线状态下 `execute` 顺利执行；
     - Step 2：注入 1 wei WWSNET 粉尘；
     - Step 3：再次调用 `execute` 被 `PreexistingBalance` 拦截，确认 DoS 成立；
     - Step 4：owner 调用 `sweep(WWSNET)` 将 1 wei 收回，合约余额清零；
     - Step 5：恢复零基线后再次调用 `execute` 顺利成功完成清算，各资产归零！

---

## 4. 测试命令、退出码与执行记录汇总

全套测试由自动化脚本 `reports/rhinc_t1r_20261019/RH_SWEEP/run_sweep_tests.py` 执行，测试输出已落盘。

### 4.1 测试执行总览表

| 序号 | 测试套件 / 测试名称 | 测试模式 | 命令关键参数 | 退出码 | 耗时 | 结果 |
|---|---|---|---|---:|---:|---|
| **T1** | `RhMorphoWwsNetExecutorSweepSyntheticTest` + `RhGasUsdQuoteOfflineTest` | 离线合成测试 | `--offline --match-contract 'Synthetic\|Offline'` | **0** | 0.50s | **22 PASS** / 0 FAIL / 0 SKIP |
| **T2** | `test_realZeroAssetsClosurePaysOwner` | 真实 Fork | `REFERENCE_TX` 精确交易前 Fork（单测试独立进程） | **0** | 0.89s | **PASS**（业务净利润 667.91 USDG） |
| **T3** | `test_realSweepProtectionAndZeroAssetsClosure` | 真实 Fork | Fork 环境验证 `sweep` 权限拒绝、参数过滤与真实清算闭环 | **0** | 0.92s | **PASS**（权限拒绝 + 零余额 + 清算成功） |
| **T4** | `test_realProfitMinimumOrUnderlyingFailureRollsBack` | 真实 Fork | 极大 `minProfit` 触发原子回滚 | **0** | 0.89s | **PASS**（全部状态回滚） |
| **T5** | `test_realAlreadyLiquidatedOrHealthyFails` | 真实 Fork | 后续已清算块状态重放拒绝 | **0** | 0.64s | **PASS**（安全拒绝） |
| **T6** | `test_realPreviousBlockReachabilityDiagnostic` | 真实 Fork | 前块状态可达性诊断 | **0** | 0.67s | **PASS** |
| **T7** | `test_realTimeOnlyReachabilityDiagnostic` | 真实 Fork | 仅时间推进状态诊断 | **0** | 0.75s | **PASS** |

### 4.2 原始测试输出文件对照

- **离线合成测试原始日志**：`reports/rhinc_t1r_20261019/RH_SWEEP/test_synthetic_raw.log` (157 KB)
- **真实 Fork 测试原始日志**：`reports/rhinc_t1r_20261019/RH_SWEEP/test_fork_raw.log` (332 KB)

---

## 5. 合规声明

1. **环境与网络隔离**：全程未连接实盘机 `18.188.1.151`、未连接 Ohio 节点、未连接任何外部行情 feed、未读取任何私钥/密钥文件、未签名任何交易、未向任何网络广播、未执行任何真实部署。
2. **只读 RPC 使用**：仅使用了家庭节点 `http://192.168.3.111:8547` 进行只读 fork 测试，每个 fork 测试均使用独立进程与独立临时目录执行。
3. **文件系统守则**：零删除动作（无任何 rm 操作），原合约与原测试原件 sha256 校验和完全未变。所有交付物均以新建文件形式落盘于 `reports/rhinc_t1r_20261019/RH_SWEEP/`。
