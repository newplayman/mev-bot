# T029 源码级资产销毁与原生支付语义审计报告

## 1. 任务背景与审计范围

本任务（T029）针对套利候选闭环（T016）所涉及之 WETH 资产底层实现合约展开**源码级（Source-level）资产销毁（Burn）与原生支付（Payout）语义审计**。本审计与 T027（仅对 TransparentUpgradeableProxy 代理层插槽进行分析）具有明确边界区分：
- 严格基于只读源码与链下证据输入，**绝不发起任何真实网络/RPC/SSH/HTTP/浏览器交互**；
- 严禁任何私钥/钱包/资金调用/签名或真实跨链桥交互；
- 实现合约地址 `0xc6b81b429797e0f555440b70cd99e032d7ae947e` 来自第三方 Sourcify `proxyResolution` 推导，**并非链上历史存储插槽固化，亦未经历史交易时点验证**。

---

## 2. 输入证据凭据与哈希清单

本次审计严格消费以下 4 项确定性证据文件，其实测 SHA256 哈希与字节如下：

| 输入文件项 | 绝对路径 / 来源 | 字节数 (Bytes) | SHA256 哈希 |
| :--- | :--- | :--- | :--- |
| **T029 实现源码** | `.../ops/t2/census/T029_implementation_source/response.json` | 366,679 | `9ec65a0c34ada6e375e8a3e31aac2c6d01735ab1d3607899b011e9365f092058` |
| **T029 抓取状态** | `.../ops/t2/census/T029_implementation_source/fetch_status.json` | 366 | `d763da206e67788bea5d03b7f2d1a9bab7e3deef200fd7b664ce6d73bc1c7014` |
| **T027 代理源码** | `.../ops/t2/census/T027_wrapper_source/response.json` | 208,115 | `9591aff863e9c0e0768f29755d2786d93eb7a2fdeac62a4d117bbd04f7af32c4` |
| **T016 候选账本** | `.../ops/t2/census/T016_unwrap_primary.json` | 76,016 | `0fcf12ea78871e4caa620a7d1712a322b1b3084ef362dc5dea1a54a83e1ce3a7` |

---

## 3. 实现合约提取与编译器元数据

从 `response.json` 中安全提取 22 份源码文件至目标输出目录，防止任何路径穿越（Path Traversal）。编译器与核验元数据如下：

- **合约全称**：`contracts/tokenbridge/libraries/aeWETH.sol:aeWETH`
- **合约名称**：`aeWETH`（Arbitrum extended WETH）
- **合约地址**：`0xC6B81b429797E0f555440b70cd99e032D7AE947e`
- **目标链 ID**：`4663`
- **编译器版本**：`solc 0.8.16+commit.07a7930e`
- **运行时匹配**：`match`
- **核验时间戳**：`2026-09-01T15:44:41Z`
- **地址凭证来源**：`THIRDPARTY_PROXYRESOLUTION_NOT_PINNED_CHAIN_STORAGE`
- **继承链**：`contract aeWETH is L2GatewayToken, IWETH9` -> `aeERC20` -> `ERC20PermitUpgradeable, TransferAndCallToken` -> `ERC20Upgradeable`

---

## 4. 源码语义机械分析与精确行号锚点

### 4.1 存入与铸造语义 (`deposit` / `depositTo` / `receive`)
- **`deposit()`** (`aeWETH.sol:50-52`)：
  ```solidity
  50: function deposit() external payable override {
  51:     depositTo(msg.sender);
  52: }
  ```
  直接将调用者 `msg.sender` 转传入 `depositTo`。
- **`depositTo(address account)`** (`aeWETH.sol:58-60`)：
  ```solidity
  58: function depositTo(address account) public payable {
  59:     _mint(account, msg.value);
  60: }
  ```
  调用内部 `_mint(account, msg.value)`（`ERC20Upgradeable.sol:268-280`），发射 `Transfer(address(0), account, msg.value)`。
- **`receive()`** (`aeWETH.sol:68-70`)：
  ```solidity
  68: receive() external payable {
  69:     depositTo(msg.sender);
  70: }
  ```
- **关键事实**：存入操作**未发射**传统 WETH9 的 `Deposit(address indexed dst, uint wad)` 事件，仅发射 ERC20 `Transfer(0, account, value)`。

### 4.2 提取与支付语义 (`withdraw` / `withdrawTo`)
- **`withdraw(uint256 amount)`** (`aeWETH.sol:54-56`)：
  ```solidity
  54: function withdraw(uint256 amount) external override {
  55:     withdrawTo(msg.sender, amount);
  56: }
  ```
  将 `msg.sender` 作为收款方委托传入 `withdrawTo`。
- **`withdrawTo(address account, uint256 amount)`** (`aeWETH.sol:62-66`)：
  ```solidity
  62: function withdrawTo(address account, uint256 amount) public {
  63:     _burn(msg.sender, amount);
  64:     (bool success, ) = account.call{ value: amount }("");
  65:     require(success, "FAIL_TRANSFER");
  66: }
  ```
- **关键事实**：
  1. 代币销毁方严格为调用发起方 `_burn(msg.sender, amount)`，触发 `Transfer(msg.sender, address(0), amount)`；
  2. 原生 ETH 转移目标为**外部入参** `account`，底层执行低级调用 `account.call{ value: amount }("")`；
  3. **`account` 与 `msg.sender` 完全分离**。调用者可为任意第三方账户发起提取，使原生 ETH 支付给他人。

### 4.3 跨链桥铸造与销毁语义 (`bridgeMint` / `bridgeBurn`)
- **`bridgeMint(address, uint256)`** (`aeWETH.sol:36-42`)：
  ```solidity
  36: function bridgeMint(
  37:     address, /* account */
  38:     uint256 /* amount */
  39: ) external virtual override {
  40:     // we want weth to always be fully collaterized
  41:     revert("NO_BRIDGE_MINT");
  42: }
  ```
  **显式重写并直接 revert**，仅证明此入口拒绝铸造。注释表达全额抵押设计意图，未测全部供给、原生余额、升级连续性或负债，不能认证全账户抵押率。
- **`bridgeBurn(address account, uint256 amount)`** (`aeWETH.sol:44-48`)：
  ```solidity
  44: function bridgeBurn(address account, uint256 amount) external virtual override onlyGateway {
  45:     _burn(account, amount);
  46:     (bool success, ) = msg.sender.call{ value: amount }("");
  47:     require(success, "FAIL_TRANSFER");
  48: }
  ```
- **权限与支付流向**：
  1. 受 `onlyGateway` 修饰符防护（`L2GatewayToken.sol:32-36`：`require(msg.sender == l2Gateway, "ONLY_GATEWAY")`）；
  2. 销毁 `account` 持有的代币；
  3. 原生 ETH 转移目标为 `msg.sender`（即 `l2Gateway` 网关合约），**绝非转给被销毁账户 `account`**。

### 4.4 外部回调机制 (`transferAndCall`)
- **`transferAndCall` & `contractFallback`** (`TransferAndCallToken.sol:20-32, 35-42`)：
  ```solidity
  35: function contractFallback(
  36:     address _to,
  37:     uint256 _value,
  38:     bytes memory _data
  39: ) private {
  40:     ITransferAndCallReceiver receiver = ITransferAndCallReceiver(_to);
  41:     receiver.onTokenTransfer(msg.sender, _value, _data);
  42: }
  ```
  若接收方为合约，将主动触发外部不可预知逻辑 `onTokenTransfer`。

---

## 5. 核心审计判据与动态裁决

### 5.1 判据一：销毁事件发送方是否必然为原生 ETH 接收方？
- **判据代码**：`RECIPIENT_NOT_FORCED_TO_BURN_SENDER_EXTERNAL_RECIPIENT_POSSIBLE`
- **布尔变量**：
  - `recipient_forced_to_sender = False`
  - `external_recipient_allowed = True`
  - `bridge_burn_sends_to_gateway = True`
- **推导证据**：
  1. 在 `withdrawTo(account, amount)` 中，`account` 可由外部调用者任意指定，因此原生 ETH 可以流向与 `msg.sender` 完全不同的地址；
  2. 在 `bridgeBurn(account, amount)` 中，原生 ETH 发送至 `msg.sender`（网关合约），而被销毁账户为 `account`。
- **裁决结论**：**链上事件日志中的销毁发送方（`Transfer.from`）绝非原生 ETH 的必然到账接收方**。

### 5.2 判据二：传统 WETH9 事件语义与「零地址转账即原生取款」假设
- **判据代码**：`CONVENTIONAL_WETH9_ASSUMPTION_REJECTED`
- **布尔变量**：
  - `has_withdrawal_event = False`
  - `has_deposit_event = False`
  - `zero_transfer_equals_native_withdraw = False`
- **推导证据**：
  1. `IWETH9.sol:1-10` 与 `aeWETH.sol` 均未定义或发射 Canonical `Withdrawal(address,uint256)` 事件（T016 实测 `withdrawal_topic_n = 0`）；
  2. `Transfer(from, address(0), amount)` 仅代表 ERC20 账面注销，其触发源函数可能是 `withdraw`、`withdrawTo` 或 `bridgeBurn`；
- **裁决结论**：**严禁将零地址转账事件等同于传统原生 WETH 取款**。

### 5.3 判据三：跨链桥授权与铸造行为
- **判据代码**：`BRIDGE_REVERTS_MINT_AND_RESTRICTS_BURN_TO_GATEWAY`
- **布尔变量**：
  - `bridge_mint_reverts = True`
  - `bridge_burn_only_gateway = True`
  - `bridge_burn_recipient_is_gateway = True`
- **推导证据**：
  - 源码阻断一切网关跨链增发铸造（`revert("NO_BRIDGE_MINT")`）；
  - 仅网关有权触发跨链销毁，且资金直接交割给网关。

### 5.4 判据四：Sourcify 快照认证范围 vs 历史升级连续性与现金到账证明
- **判据代码**：`SOURCIFY_SNAPSHOT_MATCH_UNPINNED_HISTORICAL_UNKNOWN` & `BOOKKEEPING_ONLY_NEVER_CASH_UPGRADE_OR_OWNER_PROOF`
- **客观度量与数值差值**：
  - T016 候选样本总数：`sample_n = 101`
  - 铸造总量：`mint_raw = 11,353,040,123,513,872,128 wei`
  - 销毁总量：`burn_raw = 11,425,277,811,054,257,915 wei`
  - 绝对差值：`abs_diff_wei = 72,237,687,540,385,787 wei`（销毁超出铸造 72,237,687,540,385,787 wei）
  - 销毁/铸造比率：`ratio = 1.00636285`（与 1.0 之差值 `delta = 0.00636285`）
  - **无法折算为确定性法币/现金到账，原因是**：
    1. 缺乏执行轨迹凭证（`has_traces = False`，T016 结论 `UNKNOWN_WITHOUT_TRACE_OR_NATIVE_BALANCE`）；
    2. 缺乏原生 ETH 余额变动凭证（`has_native_balances = False`）；
    3. 代理合约 `0x0bd7...` 在历史交易块高点的 EIP-1967 实现插槽（`0x360894a1...`）未经链上查询固化（`historical_pinned = False`）。
- **裁决结论**：**101 笔收据销毁-铸造数据仅为链上事件簿记平衡，绝不能推断为现金到账证明或资金权属证明**。

---

## 6. 确定性源码事实与退化判据（DEGENERATE）处理

- **退化标记规则**：
  - 若样本量 $n < 5$，统计指标标记为 `DEGENERATE_SAMPLE_TOO_SMALL` 并排除出综合判定；
  - 若分母（铸造量）接近 0，标记为 `DEGENERATE_ZERO_MINT_DENOMINATOR`；
  - 本次 T016 实际 $n = 101 \ge 5$，统计有效，无退化。
- **确定性事实**：
  - 源码级语义（如 `withdrawTo` 允许外部受款方、`bridgeMint` revert）属于**确定性源码事实**，不受历史交易样本量大小（$n < 5$）影响。

---

## 7. 严格有条件陈述（Conditional Claim Only）

**若且仅当满足以下三重条件时，方可将销毁代币视作发送方原生 ETH 提取**：
1. 链上对应交易块 EIP-1967 实现插槽经证明确为 `0xc6b81b429797e0f555440b70cd99e032d7ae947e`（当前未固化）；
2. 交易 Calldata 显式调用 `withdraw(amount)` 或 `withdrawTo(msg.sender, amount)`，而非 `withdrawTo(第三方)` 或 `bridgeBurn`（当前无 Calldata 解码凭证）；
3. 执行 Trace 证实 `call{value}` 原生转账成功且目标地址原生 ETH 余额净增（当前无 Trace 及余额凭证）。

**若前述任一条件不满足，将销毁等同于现金提取之断言一律为严格未证实（UNPROVEN）**。

---

## 8. 测试验证结果

本工具配备全套自动化单元与集成测试（`test_t029_payoutsource.py`），共计 12 项测试全部通过：
- `test_real_artifacts_audit_execution`: 真实证据文件提取、元数据、哈希完整性校验通过；
- `test_burn_sender_vs_recipient_semantics`: 证实销毁方与收款方非必然重合；
- `test_conventional_weth9_assumption_rejected`: 证实缺少标准 WETH9 提取事件；
- `test_bridge_mint_and_burn_semantics`: 证实 bridgeMint 阻断与 bridgeBurn 网关独占；
- `test_callback_source_transfer_and_call`: 证实外部回调存在；
- `test_bookkeeping_vs_cash_proof_and_provenance`: 证实 101 笔收据仅为簿记而非现金证明；
- `test_changed_implementation_verdict_flipping`: 验证判据变量翻转时结论动态反转；
- `test_degenerate_sample_exclusion`: 验证小样本与零分母退化标记；
- `test_missing_input_handled_gracefully`: 验证缺失输入时优雅降级为 UNKNOWN；
- `test_safe_extract_sources_path_traversal_prevention`: 验证路径穿越防御机制；
- `test_no_hardcoded_conclusion_sentences`: 代码审查验证无死写静态结论句子；
- `test_no_adjective_without_calculation`: 验证结论紧跟确切数值与计算差值。

产出 JSON 文件位置：
`/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T029_payoutsource/T029_payoutsource_primary.json`
安全解压源码目录：
`/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T029_payoutsource/extracted_sources`
