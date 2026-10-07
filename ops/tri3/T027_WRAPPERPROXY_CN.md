# T027 包装代币代理合约来源与实现审计报告

## 1. 审计概述与事实凭据

针对候选 101 WETH 燃烧/铸造周期代币在 4663 链上的合约（地址 `0x0bd7d308f8e1639fab988df18a8011f41eacad73`）进行代理架构与源码溯源审计。
本审计基于提供的客观确凿源文件，不依赖任何实时网络、远程 RPC 或钱包签名，严格遵循第一性原理与确定性静态代码推导。

### 1.1 源凭证数据完整性校验

| 凭证文件 | 字节数 (bytes) | SHA256 校验哈希 | 状态 / 来源 |
| :--- | :--- | :--- | :--- |
| `T027_wrapper_source/response.json` | 208,115 | `9591aff863e9c0e0768f29755d2786d93eb7a2fdeac62a4d117bbd04f7af32c4` | Sourcify API HTTP 200 响应 |
| `T027_wrapper_source/fetch_status.json` | 287 | `f16f37f90c2424a461a46be31014fe7a4102273ad3a455a07d87436e95350ffa` | 抓取元数据凭据 |

### 1.2 Sourcify 认证事实

- **目标合约地址**: `0x0Bd7D308f8E1639FAb988df18A8011f41EAcAD73`
- **链 ID**: 4663
- **Match ID**: 46998902
- **Runtime Match**: `exact_match`
- **认证时间戳 (verifiedAt)**: `2026-09-01T15:48:52Z`
- **编译器合约名称**: `TransparentUpgradeableProxy`
- **编译器版本**: `0.8.16+commit.07a7930e`
- **优化器设置**: runs = 100, enabled = True, evmVersion = london
- **部署交易信息 (deployment)**: `transactionHash = None, blockNumber = None`（源码库无直接链上部署交易锚定）

---

## 2. 源码安全提取与代理架构解析

### 2.1 安全提取结果（防御路径穿越）

全部源码提取至安全隔离目录 `OUT_DIR/extracted_sources/`，路径穿越防御规则已验证（绝对路径与 `..` 越界均被强行拦截并抛出异常）。

- **提取文件总数**: 9 个
- **提取源码总字节数**: 32,827 字节
- **提取源码总行数**: 876 行

源码文件清单及 SHA256：
1. `@openzeppelin/contracts/proxy/transparent/TransparentUpgradeableProxy.sol` (8,279 字节)
2. `@openzeppelin/contracts/proxy/ERC1967/ERC1967Proxy.sol` (1,291 字节)
3. `@openzeppelin/contracts/proxy/ERC1967/ERC1967Upgrade.sol` (6,186 字节)
4. `@openzeppelin/contracts/proxy/Proxy.sol` (3,247 字节)
5. `@openzeppelin/contracts/proxy/beacon/IBeacon.sol` (450 字节)
6. `@openzeppelin/contracts/interfaces/IERC1967.sol` (665 字节)
7. `@openzeppelin/contracts/interfaces/draft-IERC1822.sol` (879 字节)
8. `@openzeppelin/contracts/utils/Address.sol` (9,159 字节)
9. `@openzeppelin/contracts/utils/StorageSlot.sol` (2,671 字节)

### 2.2 继承树与访问控制剖析

通过源码 AST 与正则提取确定继承层次：
- `contract TransparentUpgradeableProxy is ERC1967Proxy`
- `contract ERC1967Proxy is Proxy, ERC1967Upgrade`
- `abstract contract Proxy`

**回退与管理隔离（Fallback & Admin Dispatch）机制：**
- 在 `TransparentUpgradeableProxy.sol` 中，`_fallback()` 强制实施管理员与普通调用的严格分离：
  - 若 `msg.sender == _admin()`：调用被拦截在代理合约内部，仅允许 `upgradeTo`, `upgradeToAndCall`, `changeAdmin`, `admin`, `implementation` 五个管理员选择器；若管理员试图调用实现合约的普通业务方法，直接 revert：`"TransparentUpgradeableProxy: admin cannot fallback to proxy target"`。
  - 若 `msg.sender != _admin()`：调用穿透至 `super._fallback()`，最终调用 `_delegate(_implementation())`，由底层 delegatecall 将 msg.data 转发给存储槽中指向的实现合约。

### 2.3 EIP-1967 存储槽数值推导与差值核验

依据 EIP-1967 规范第一性原理，存储槽由字符串 keccak256 散列后减 1 计算得出。审计工具在内存中对源码中声明的常量与规范标准进行了精确差值计算：

| 存储槽名称 | 源码常量值 (in-code) | EIP-1967 理论推导值 | 数值差值 (numeric_difference) | 判定结论 |
| :--- | :--- | :--- | :--- | :--- |
| `_IMPLEMENTATION_SLOT` | `0x360894a13ba1a3210667c828492db98dca3e2076cc3735a920a3ca505d382bbc` | `0x360894a13ba1a3210667c828492db98dca3e2076cc3735a920a3ca505d382bbc` | 0 | 完全一致 (Match=True) |
| `_ADMIN_SLOT` | `0xb53127684a568b3173ae13b9f8a6016e243e63b6e8ee1178d6a717850b5d6103` | `0xb53127684a568b3173ae13b9f8a6016e243e63b6e8ee1178d6a717850b5d6103` | 0 | 完全一致 (Match=True) |
| `_BEACON_SLOT` | `0xa3f0ad74e5423aebfd80d3ef4346578335a9a72aeaee59ff6cb3582b35133d50` | `0xa3f0ad74e5423aebfd80d3ef4346578335a9a72aeaee59ff6cb3582b35133d50` | 0 | 完全一致 (Match=True) |
| `_ROLLBACK_SLOT` | `0x4910fdfa16fed3260ed0e7147f7cc6da11a60208b5b9406d12a635614ffd9143` | `0x4910fdfa16fed3260ed0e7147f7cc6da11a60208b5b9406d12a635614ffd9143` | 0 | 完全一致 (Match=True) |

> **确定性说明**：上述源码与存储槽解析为静态代码中的绝对客观事实，不依赖任何交易统计样本 n，不受交易样本规模影响，不会退化。

---

## 3. 代币原生兑付定义审计与代理隔离裁决

### 3.1 原生兑付逻辑审计结果（变量驱动）

审计工具对提取源码及编译 ABI 进行了全局扫描：
- `deposit()` 方法定义数: **0**（包装代币基准需求 >= 1，差值: -1）
- `withdraw(uint256)` 方法定义数: **0**（解包代币基准需求 >= 1，差值: -1）
- 代币级原生资产给付机制定义: **False (0 个)**
- 合约性质判定: **PROXY_ONLY = True**
- 实现状态标记: **`implementationUNKNOWN`**
- 源码接口状态标记: **`sourceinterfaceunknown`**

### 3.2 否定 WETH9 假设与零地址销毁现金归因

1. **禁止假定 WETH9 行为**：虽然该合约在外部上下文中被指称为 WETH 候选，但认证源码中**没有任何** WETH9（如 canonical `WETH9.sol` 的 `deposit()`、`withdraw()`、`balanceOf`）代码，系统严禁推测其背后必定是 WETH9。
2. **拒绝零地址销毁现金归因 (Reject cash attribution from ERC20 zero burn)**：
   - 即使在链上观测到向 `0x0000000000000000000000000000000000000000` 转移代币的转账事件，也无法将其折算为原生资产给付。
   - **无法折算的原因**: 源码中不存在 implementation 逻辑证明，没有可执行的原生 ETH/BNB 出金指令；零地址转账在 ERC20 规范中仅代表账面注销，在缺乏实现合约审计的前提下，断言其存在原生资产偿付属于无依据归因。

### 3.3 第三方声明（proxyResolution）审查与状态界定

Sourcify 响应中附带字段：
```json
"proxyResolution": {
  "isProxy": true,
  "proxyType": "EIP1967Proxy",
  "implementations": [
    {
      "address": "0xC6B81b429797E0f555440b70cD99e032D7AE947e",
      "name": "aeWETH"
    }
  ]
}
```

- **声明性质**: 第三方服务（Sourcify）在爬取时间点的单点状态声明（thirdparty claim），有效声明样本数 n=1。
- **历史连续性**: 历史区块状态样本数 **n = 0**。代理合约的 `_IMPLEMENTATION_SLOT` 随时可由管理员发起交易变更。Sourcify 仅记录特定时刻读取结果，对历史所有交易区块（Block 0 ~ Current）**不具备历史连续性 (no historical N continuity)**。
- **裁决结论**: **严禁将此声明视作固定状态证明 (do NOT call pinnedstate proof)**。`is_pinned_state_proof = False`。

---

## 4. 判据退化检测报告（DEGENERATE）

严格执行规则 3，对所有判据指标的样本数与分母进行健康检查：

| 评估判据维度 | 样本规模 (n) | 门槛阈值 (Min) | 差值 (Delta) | 退化状态 (Status) | 纳入总判处理 |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **源码提取与代码事实分析** | n = 9 (文件) | Min = 1 | +8 | **VALID (未退化)** | 纳入确定性主判决 |
| **存储槽常数推导分析** | n = 4 (插槽) | Min = 1 | +3 | **VALID (未退化)** | 纳入确定性主判决 |
| **历史区块实现连续性分析** | n = 0 (历史块) | Min = 1 | -1 | **DEGENERATE (退化)** | **显式排除出代码审计总判** |

> **退化说明**: 由于提供的静态证据集仅包含单次 Sourcify 快照，历史区块 implementation 槽位的验证采样样本数为 0（分母为 0）。依据退化规则，判定其历史连续性指标为 `DEGENERATE`，该指标不得混入确定性代码审计结论中伪造“已证明实现稳定”。

---

## 5. 动态装配的审计结论汇总

依据规则 1，以下所有结论均由程序运行时变量动态装配生成，无硬编码套话：

1. **[合约分类结论]**:
   `AUDIT_RESULT: Contract 0x0Bd7D308f8E1639FAb988df18A8011f41EAcAD73 is confirmed as PROXY_ONLY (compiler_name=TransparentUpgradeableProxy, implementation_slot_present=True). Native deposit count is 0 (delta from wrap requirement: -1). Native withdraw count is 0 (delta from unwrap requirement: -1). Implementation status is set to implementationUNKNOWN, and source interface is set to sourceinterfaceunknown.`
2. **[第三方声明评估]**:
   `THIRDPARTY_CLAIM: Sourcify response reports implementation claim 0xC6B81b429797E0f555440b70cD99e032D7AE947e (aeWETH), which represents 1 unverified thirdparty point-in-time claim(s). Historical continuity sample size is n=0 (delta from min 1: -1, DEGENERATE). Claim CANNOT be treated as pinned state proof.`
3. **[零地址销毁归因结论]**:
   `CASH_ATTRIBUTION_VERDICT: Cash attribution from ERC20 zero-address burn is REJECTED (assumed_weth9_behavior=False, cash_attribution=False). Zero-address transfers without verified implementation logic provide 0 proof of native asset payout.`
4. **[负面发现接受声明]**:
   `Negative findings accepted: unproven implementation and absent native payout are expected deterministic outcomes, without embellishment.`（明确接受结论为负，客观反映现实，绝不粉饰）。

---

## 6. 只读后续跟进计划（Read-Only Followup Plan）

### 6.1 验证规范与参数

若上游决策门（Gate）允许进行链上状态探查，应采用以下严格受控的只读方案，获取实现合约并完成身份核验：

1. **只读调用参数**:
   - 方法: `eth_getStorageAt`
   - 目标地址: `0x0bd7d308f8e1639fab988df18a8011f41eacad73`
   - 存储槽位置: `0x360894a13ba1a3210667c828492db98dca3e2076cc3735a920a3ca505d382bbc`
   - 区块一致性要求: 必须指定同新鲜度区块哈希 (`SAME_FRESH_BLOCK_HASH`)，确保槽位地址与运行时代码处于同一原子状态。
2. **实现代码身份认证 (Runtime Code Source Identity Attestation)**:
   - 解析出 implementation 目标地址后，通过 `eth_getCode` 提取其运行时字节码；
   - 仅当获得与该字节码精确匹配（exact match）的源代码认证后，方可将其接口方法定义纳入系统代币支持名录。
3. **安全操作红线**:
   - 必须在只读前台运行；
   - 严禁任何后台进程或独立 RPC worker；
   - 严禁任何交易发送、私钥加载、钱包签名行为。

### 6.2 证明边界与局限性界定

- **代币历史精度不能证明历史实现 (Prior N decimals cannot prove historic implementation)**:
  - 历史回测中若观察到该代币有 100 笔交易的 `decimals` 均为 18，**绝对不能**以此推断历史各个区块中的实现逻辑一致。
  - **根本原因**: 代理合约的管理账户随时可调用 `upgradeTo` 替换底层 implementation。在未对每个历史区块执行 `eth_getStorageAt` 归档证明的前提下，代币精度仅为代币接口返回值，无法证明合约未发生过逻辑升级或具备原生出金逻辑。

---

## 7. 测试套件验证与产物输出

单元测试套件位于 `test_t027_wrapperproxy.py`，完整覆盖以下场景：
1. `test_safe_sourcepaths_defense`: 验证相对路径规范化及目录遍历攻击防御（对 `../../` 抛出 `ValueError`）。
2. `test_proxy_only_audit_classification`: 验证纯代理源码的精准归类与 `implementationUNKNOWN` 状态赋予。
3. `test_absent_impl_handling`: 验证当第三方 implementation 缺失或为空时的降级处理。
4. `test_changed_source_inverts_verdict`: 注入真实含 deposit/withdraw 源码时，验证结论句子能够根据布尔变量动态翻转，验证无写死套话。
5. `test_broken_metadata_handling`: 验证元数据损坏与空源码情况下的退化报告与鲁棒性。
6. `test_signature_claim_unknown_and_not_pinned`: 验证第三方实现声明被界定为 unpinned claim 且历史样本退化为 DEGENERATE。
7. `test_actual_json_foreground_e2e`: 在前台针对真实 `response.json` 与 `fetch_status.json` 进行全链路端到端审计，确保生成数据完整。

**测试执行输出结果：**
```
Ran 7 tests in 0.012s
OK
```

**产物落地路径：**
- 审计分析 JSON: `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T027_wrapperproxy/t027_wrapperproxy_audit.json`
- 提取源码目录: `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T027_wrapperproxy/extracted_sources/`
