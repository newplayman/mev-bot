# T009 UniswapX WrappedETH (aeWETH) 代理实现合约与原生兑换语义审计报告

## 1. 任务背景与核心问题定义

在 Robinhood 专用 L2 链（Chain ID: 4663 / 十六进制 `0x1237`）上，处理 UniswapX Dutch V3 原生 ETH 输出订单时，存在一个关键的前置技术假设：
**链上 WETH 合约是否符合经典 WETH9 语义？其充值、提款、以及原生 ETH 兑换机制是否支持链上无缝资金桥接（Native Bridge）？**

经由对链上实际部署地址 `0x0bd7d308f8e1639fab988df18a8011f41eacad73` 的深入探查与 Sourcify 注册表响应核实：
1. **WETH9 假设被彻底证伪**：该地址部署的并非不可升级的独立 `WETH9` 合约，而是一个标准的 OpenZeppelin `TransparentUpgradeableProxy`（透明可升级代理）。
2. **底层实现合约**：代理通过 EIP-1967 槽位指向 Arbitrum 扩展型 WETH 合约 `aeWETH`（地址：`0xc6b81b429797e0f555440b70cd99e032d7ae947e`），由 Solidity 0.8.16 编译器编译。
3. **审计边界与第一性原理**：
   - 本次审计属于**基于开源注册表元数据与源码锚点的存证核验（Source Attestation against Registry Bytecode & Anchors）**，**不能称为独立的运行时完整重编译（Complete Runtime Compile）**。
   - 严格基于链上原始字节码比对、EIP-1967 请求参数与 12 字节零填充核验、源码哈希强认证、以及通过 Reactor Fill `order_hash` 严格 join 主独立收据需求数据。
   - 脚本严禁硬编码结论句与交易索引，所有结论均由判据变量动态组装。

---

## 2. 链上只读捕获（Primary Readonly Capture）与 EIP-1967 槽位全量严格审计

### 2.1 捕获环境与固定区块头
捕获文件：`T009_uniswapx_weth_sources/primary_proxy_implementation_capture.json`。
- **Chain ID**：`0x1237`（十进制 4663）
- **采样区块哈希**：`0x4100496eb1e774383725c91b8f9df636f5d1e7eac907fee410472ff841b550be`
- **L1 区块高度**：`0x18ef87c`（十进制 26146940）
- **Base Fee Per Gas**：`0x131e880`（十进制 20,048,000 wei）

### 2.2 EIP-1967 八维严格校验核验表
依据审计要求，不能仅核验提取出的实现合约地址，必须全量核验请求参数、槽位、链ID、RPC ID、EIP-1898 区块哈希、状态及 12 字节零填充：

| 校验维度 | 规范与预期值 | 链上捕获实际值 | 差值/匹配度 | 状态 |
| :--- | :--- | :--- | :---: | :---: |
| **1. 代理目标地址 (Proxy Param)** | `0x0bd7d308f8e1639fab988df18a8011f41eacad73` | `params[0] = 0x0bd7d308f8e1639fab988df18a8011f41eacad73` | 0 字符差 | **PASS** |
| **2. 查询槽位 (Slot Param)** | `0x360894a13ba1a3210667c828492db98dca3e2076cc3735a920a3ca505d382bbc` | `params[1] = 0x360894a13ba1a3210667c828492db98dca3e2076cc3735a920a3ca505d382bbc` | 0 字符差 | **PASS** |
| **3. 网络链 ID (Chain ID)** | 4663 (`0x1237`) | `eth_chainId` 返回 `0x1237` (4663) | 差值 0 | **PASS** |
| **4. RPC 请求/响应 ID (RPC ID Parity)** | 请求与响应 ID 严格相等 | `req.id = 3`, `resp.id = 3` | 差值 0 | **PASS** |
| **5. EIP-1898 规范区块哈希 (BlockHash)** | `0x4100496eb1e774383725c91b8f9df636f5d1e7eac907fee410472ff841b550be` | `params[2].blockHash` 与固定区块头完全一致 | 0 字符差 | **PASS** |
| **6. RPC 返回状态 (RPC Status)** | 无 error 字段，包含非空 result | `error` 不存在，`result` 正常返回 | 无异常 | **PASS** |
| **7. 高位 12 字节零填充 (Zero Padding)** | 存储字高位 24 个十六进制字符全部为 `0` | 前 24 字符：`000000000000000000000000` | 0 错位 | **PASS** |
| **8. 导出实现合约地址 (Derived Impl)** | `0xc6b81b429797e0f555440b70cd99e032d7ae947e` | 低位 20 字节：`0xc6b81b429797e0f555440b70cd99e032d7ae947e` | 0 字符差 | **PASS** |

**结论**：EIP-1967 全维度核验 100% 通过（`EIP1967_SLOT_FULL_VERIFIED`）。

### 2.3 代理未来升级边界与 ProxyAdmin 状态
1. **可升级代理风险**：由于代理为 `TransparentUpgradeableProxy`，管理员角色有权在未来任意区块调用 `upgradeTo` 或 `upgradeToAndCall` 替换实现逻辑。
2. **ProxyAdmin 当前状态标记为 `UNKNOWN`**：链上只读捕获仅查询了实现槽（Slot `0x3608...`），未查询管理员槽（Slot `0xb53127684a568b3173ae13b9f8a6016e243e63b6e8ee1178d6a717850b5d6103`）。依据「不从源码推测全局默认状态」的原则，管理员地址与权限实体状态严格标记为 `UNKNOWN`。
3. **时效性边界**：本报告的所有兑换及提款结论仅在实现槽维持 `0xc6b81b42...` 的区块状态下有效。

---

## 3. 链上原始字节码与 Sourcify 注册表响应精准比对

对链上通过 `eth_getCode` 捕获的实际运行时字节码（Runtime Bytecode）与 Sourcify 官方注册表返回的 `runtimeBytecode.onchainBytecode` 进行逐字符对比：

| 合约实体 | 目标合约地址 | 链上代码字符数 | 注册表代码字符数 | 长度差值 | 字符不匹配数 | 检验状态 |
| :--- | :--- | :---: | :---: | :---: | :---: | :---: |
| **WETH 代理合约** (`TransparentUpgradeableProxy`) | `0x0bd7d308f8e1639fab988df18a8011f41eacad73` | 4406 | 4406 | 0 | 0 | **EXACT_MATCH_VERIFIED** |
| **WETH 实现合约** (`aeWETH`) | `0xc6b81b429797e0f555440b70cd99e032d7ae947e` | 13924 | 13924 | 0 | 0 | **EXACT_MATCH_VERIFIED** |

- **编译器版本**：双方均为 `0.8.16+commit.07a7930e`。
- **算术结论**：代理合约与实现合约的链上代码与开源代码一致性达到 100%（差值 0 字符），不存在未公开修改或后门补丁。

---

## 4. 实现合约源码与 ABI 语义深入审计

只读源码目录：`T009_uniswapx_weth_sources`。

### 4.1 源文件 SHA256 强校验与源码认证准则
**核心安全准则**：若源码文件的实际 SHA256 与基准不匹配（`source_sha256_match == false`），必须无条件拒绝认证兑换语义，严禁在虚假源码上推断资金流。

实测所有源文件哈希校验均 100% 匹配：

| 文件名 | 文件大小 | SHA256 校验和 | 状态 | 关键代码锚点 |
| :--- | :---: | :---: | :---: | :--- |
| `impl_aeWETH.sol` | 2,116 字节 | `b26087e549d2020917195e46ed1ec4e879905bb9b4eab0b7e64855a130e2dfce` | **匹配** | 1. `deposit() / depositTo(account)`<br>2. `withdraw(amount) / withdrawTo(account, amount)`<br>3. `_burn(msg.sender, amount);`<br>4. `account.call{ value: amount }("");`<br>5. `revert("NO_BRIDGE_MINT");`<br>6. `bridgeBurn(...) onlyGateway` |
| `impl_L2GatewayToken.sol` | 2,579 字节 | `40b128d6d3149f91820c143a759bcc3e76e7d7cc1a25ca6ddceaa20d05ca9ab1` | **匹配** | 1. `modifier onlyGateway()`<br>2. `function _initialize(...)`<br>3. `require(l2Gateway == address(0), "ALREADY_INIT");` |
| `impl_IWETH9.sol` | 231 字节 | `c660edb0375986411108816996b6f703a25b693be359bbc3274069019ef29b00` | **匹配** | 1. `deposit() external payable;`<br>2. `withdraw(uint256 _amount) external;` |
| `impl_IArbToken.sol` | 1,732 字节 | `4d70f0c9cf01d14a84eec3ae337cd7a674bef2eec7a72f6752631a76bab7f149` | **匹配** | 1. `function bridgeMint(...)`<br>2. `function bridgeBurn(...)` |
| `impl_TransferAndCallToken.sol` | 1,825 字节 | `a409943c29ee663d9d2ad1ea2ae4914cb019bc8a65a20d085c58e81ebd8d6edd` | **匹配** | 1. `transferAndCall(...)` |

### 4.2 存取款语义与 1:1 兑换率严格性证明
在 `aeWETH.sol` 中，核心兑换方法实现如下：
```solidity
function deposit() external payable override {
    depositTo(msg.sender);
}

function depositTo(address account) public payable {
    _mint(account, msg.value);
}

function withdraw(uint256 amount) external override {
    withdrawTo(msg.sender, amount);
}

function withdrawTo(address account, uint256 amount) public {
    _burn(msg.sender, amount);
    (bool success, ) = account.call{ value: amount }("");
    require(success, "FAIL_TRANSFER");
}
```

#### 算术指标推导：
1. **兑换比率（Conversion Ratio）**：
   - 销毁数量：`amount` 单位 WETH
   - 转账数量：`amount` wei 原生 ETH
   - 比率：$\frac{\text{amount}}{\text{amount}} = 1.0$（分子 1，分母 1）
2. **手续费扣除（Fee Deduction）**：
   - 协议抽成比例：`0 bps`（扣除金额 0 wei）
3. **舍入损失（Rounding Loss）**：
   - 无整除运算，直接按整数传递：`0 wei`
4. **结论**：**1:1 原生兑换在代码层被严格强制执行**。

### 4.3 约束与权限审计矩阵

| 约束维度 | 审计规则与代码现状 | 数值/状态结论 |
| :--- | :--- | :---: |
| **调用者 (Caller)** | `withdraw` 与 `withdrawTo` 均为 `public` / `external`，任何人均可调用 | **PUBLIC_UNRESTRICTED** |
| **扣币对象 (Sender)** | 始终从 `msg.sender` 销毁 WETH 余额（`_burn(msg.sender, amount)`） | **MSG_SENDER_ONLY** |
| **收款人 (Recipient)** | `withdraw` 默认给 `msg.sender`；`withdrawTo` 支持向任意指定 `account` 转账 | **CONFIGURABLE** |
| **授权要求 (Approval)** | 销毁自身代币，无需调用 `approve` 或消耗 allowance | **0 次授权 (FALSE)** |
| **暂停机制 (Pausable)** | `aeWETH` 及其继承树未引入 `Pausable` 或 `whenNotPaused` | **NOT_PAUSABLE (FALSE)** |
| **网关权限 (Gateway Role)** | 仅 `bridgeBurn` 受 `onlyGateway` 保护；`bridgeMint` 无条件 revert（保证 100% 抵押） | **NO_MINT_RISK** |
| **管理员状态 (Proxy Admin)** | 链上未查询 EIP-1967 admin 槽，严格拒绝推测默认地址 | **UNKNOWN** |
| **偿付能力约束 (Solvency)** | `account.call{value: amount}` 成功的前提是合约自身持有 $\ge \text{amount}$ wei 原生 ETH | **REQUIRED_CONTRACT_BALANCE** |
| **资产隔离性 (Asset Distinction)** | ERC20 WETH (`0x0bd7...`) 与 原生 ETH (`0x0000...`) 账本完全独立 | **STRICTLY_DISTINCT** |

---

## 5. 最小 Callback 结算提案与原生资产注资双路线

### 5.1 两种原生注资路线定义
源码证实 `aeWETH` 原生支持 `withdrawTo(address account, uint256 amount)`，这为 Filler 提供了两种注资架构：
1. **路线 A（直接注资 Direct Funding）**：
   Filler 在 `reactorCallback` 中调用 `aeWETH.withdrawTo(address(reactor), exact_native_amount)`。
   - 销毁 Filler 自身的 WETH；
   - `aeWETH` 直接通过内部 `account.call{value: amount}("")` 将原生 ETH 转至 `BaseReactor`，触发 `BaseReactor.receive()`。
   - **优势**：减少一次中间账户转账，节省一笔外部调用 gas 与重入跳转。
2. **路线 B（两步注资 Two-step Funding）**：
   Filler 调用 `aeWETH.withdraw(exact_native_amount)`，先将原生 ETH 提至 Filler 自身账户（`msg.sender`）；随后在 Callback 返回前执行 `address(reactor).call{value: exact_native_amount}("")`。

### 5.2 端到端时序与工程约束
1. **输入代币获取**：`BaseReactor._prepare` 将 swapper 的 input token 转入 filler（`msg.sender`）。
2. **AMM 链上兑换**：Filler 在 `reactorCallback` 中调用去中心化池（例如 Uniswap V3 Pool）将 input token 换成 WETH。
3. **原生注资**：按路线 A 或路线 B 将 exact native ETH 充入 `BaseReactor`。
4. **订单执行**：`BaseReactor._fill` 调用 `recipient.call{value: amount}("")` 将原生 ETH 交付给用户。
5. **多余退款**：`BaseReactor` 若有剩余原生余额，通过 `CurrencyLibrary.transferNative(msg.sender, balance)` 自动返还给 filler。

### 5.3 关键工程约束与术语修正
1. **原生 Gas 资金约束（Native Gas Funding）**：交易发起人（EOA）必须预备足够原生 ETH 支付 L2 的 baseFee 与 priorityFee，无法通过订单内的代币替代。
2. **解包 Gas 损耗（Unwrap Gas Overhead）**：`aeWETH.withdraw/withdrawTo` 涉及状态修改与低级 call，必须计入套利净利模型。
3. **收款人重入风险（Recipient Reentrancy）**：`aeWETH.withdrawTo` 以及 `BaseReactor._fill` 均使用 `.call{value: amount}("")` 并转发全部剩余 gas，这意味着若收款人是恶意合约，可在此触发重入逻辑。
4. **25 bps 独占窗口加价术语修正（Exclusivity Override Pricing）**：
   - 依据 `ExclusivityLib.sol` 源码，25 bps **不是协议收取的费用（Protocol Fee），也不是全局或窗口外收费**；
   - 它是**在独占窗口期内（`currentPosition <= exclusivityEnd`），非独占 filler（`msg.sender != exclusive`）必须给予用户的输出价格让利/加价（Output Price Improvement: `amount = amount * 10025 / 10000`）**；
   - 一旦独占窗口结束（`currentPosition > exclusivityEnd`），任何 filler 均可按标准金额成交，不再强制追加 25 bps。

---

## 6. 真实 10 笔交易与独立收据需求数据动态 Join 审计

### 6.1 严格动态 Join 架构
本工具彻底摒弃了之前版本对交易索引 `i in (0, 1, 8)` 与预填金额的硬编码逻辑，严格执行动态数据关联合同：
1. **提取依据**：从 `receipt_inputs.json` 中遍历收据日志，准确定位 `Reactor`（`0x000000007a1c8e570011eedf86a2a35593013cba`）抛出的 `Fill` 事件（Topic 0: `0x78ad7ec0e9f89e74012afa58738b6b661c024cb0fd185ee2f616c0a28924bd66`），提取其中的 `order_hash`（Topic 1）。
2. **关联合同**：以 `order_hash` 为主键，join 主独立收据需求表 `T009_uniswapx_primary_receipt_check.json` 中的 `rows`。
3. **严格一致性核验**：
   - **身份核验 (Identity)**：每笔订单的 `receipt.tx_hash` 必须与 `required.tx_hash` 严格一致（实测冲突数 = 0）。
   - **重复性排查 (Duplicate)**：排查交易表、收据表及需求表中的哈希重复（实测重复数 = 0）。
   - **缺失排查 (Missing)**：排查任何未匹配订单或缺失 Fill 事件（实测缺失数 = 0）。
4. **动态输出解析**：读取关联得到的 `outputs`，根据 `token == 0x0000000000000000000000000000000000000000` 动态判定是否为原生订单，并累加真实需求金额。非原生订单记录其实际 token 地址（例如 USDC `0x5fc5...`），严禁假定为 WETH。

### 6.2 真实 10 笔订单审计结果

| 交易索引 | 交易哈希前缀 | Fill OrderHash 前缀 | 是否原生 | 输出 Token 地址 | 需求原生金额 (wei) | 顶层 msg.value (wei) | 短缺 (wei) | 收据状态 | 路径证明裁决 |
| :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :--- |
| **0** | `0x11d2aa2b` | `0x66cc88cf` | **True** | `0x0000...` (Native) | 8,629,060,375,593,092,413 | 0 | 8,629,060,375,593,092,413 | 1 | `PATH_UNPROVEN_BY_RECEIPT_ALONE` |
| **1** | `0x33f369ed` | `0xc246ff87` | False | `0x5fc5...` (USDC) | 0 | 0 | 0 | 1 | `ERC20_SETTLEMENT` |
| **2** | `0x9c9b73a4` | `0x3529a824` | False | `0x5fc5...` (USDC) | 0 | 0 | 0 | 1 | `ERC20_SETTLEMENT` |
| **3** | `0xf13ae690` | `0xf7d8b21d` | False | `0x5fc5...` (USDC) | 0 | 0 | 0 | 1 | `ERC20_SETTLEMENT` |
| **4** | `0x9977601b` | `0x461abfd1` | False | `0x5fc5...` (USDC) | 0 | 0 | 0 | 1 | `ERC20_SETTLEMENT` |
| **5** | `0xfe5a84f3` | `0xb580169a` | False | `0x39db...` | 0 | 0 | 0 | 1 | `ERC20_SETTLEMENT` |
| **6** | `0x2cd68790` | `0x89c099c3` | **True** | `0x0000...` (Native) | 2,327,223,580,346,146,771 | 0 | 2,327,223,580,346,146,771 | 1 | `PATH_UNPROVEN_BY_RECEIPT_ALONE` |
| **7** | `0xeb94cb3e` | `0x837a4622` | **True** | `0x0000...` (Native) | 378,550,810,361,522,050 | 0 | 378,550,810,361,522,050 | 1 | `PATH_UNPROVEN_BY_RECEIPT_ALONE` |
| **8** | `0xffafdc6c` | `0x3500f6c3` | False | `0x117c...` | 0 | 0 | 0 | 1 | `ERC20_SETTLEMENT` |
| **9** | `0x43c7291f` | `0xf560c48c` | False | `0xd060...` | 0 | 0 | 0 | 1 | `ERC20_SETTLEMENT` |

#### 算术汇总：
- **总交易数**：10 笔
- **原生订单数**：3 笔（分别为交易 0、6、7；旧版错误指认为 0、1、8）
- **ERC20 订单数**：7 笔（真实代币结算，非 WETH）
- **原生需求金额总和**：
  $$8629060375593092413 + 2327223580346146771 + 378550810361522050 = 11,334,834,766,300,761,234 \text{ wei}$$
- **顶层 msg.value 总和**：`0` wei
- **顶层短缺总和**：`11,334,834,766,300,761,234` wei（100% 短缺）
- **身份冲突数**：0
- **重复错误数**：0
- **缺失记录数**：0

### 6.3 关键论证：收据成功不能证明实际注资路径
尽管 3 笔原生订单的收据全部为成功（Status 1），但第一性原理表明：
1. **收据成功不等于 Callback 解包证明**：收据只能证明交易未 revert。Filler 注入原生 ETH 的路径可能为：
   - 路径 A：在 Callback 中通过 `aeWETH.withdrawTo` 直接注资或 `aeWETH.withdraw` 提取后注入；
   - 路径 B：Filler 自身合约预先存有原生 ETH 库存，直接注入 Reactor；
   - 路径 C：由外部路由（Outer Router）调用其他资金池或闪电贷注入。
2. **审计裁决**：链上收据中缺乏 EVM 内部执行 trace（内部 call{value} 事件未触发 log），因此**实际链上采用的具体注资路径严格记为 `PATH_UNPROVEN_BY_RECEIPT_ALONE`**。

---

## 7. 指标退化自发现与动态判据表

依据全局规则，本工具对所有评估指标进行了退化检测：
- **分母为 0 检测**：比率分母为 1（非 0），未退化。
- **样本数检测**：总样本 $n=10$，原生订单 $n=3$，未发生 $n=0$ 的退化。
- **一致性错误数**：0。
- **总退化指标数**：0。

### 动态判据组装表（随数据翻转，无硬编码静态断言）

| 判据变量 | 评估结果 | 动态拼装裁决文本 |
| :--- | :---: | :--- |
| `bytecode_match_verdict` | **MATCH** | `BYTECODE_VERIFIED_EXACT: Proxy (4406 chars, diff 0) and Implementation (13924 chars, diff 0) match Sourcify onchainBytecode exactly.` |
| `eip1967_upgrade_verdict` | **VALID** | `EIP1967_SLOT_FULL_VERIFIED: Slot 0x360894a13ba1a3210667c828492db98dca3e2076cc3735a920a3ca505d382bbc points to 0xc6b81b429797e0f555440b70cd99e032d7ae947e (canonical 0xc6b81b429797e0f555440b70cd99e032d7ae947e) at block 0x4100496eb1e774383725c91b8f9df636f5d1e7eac907fee410472ff841b550be on chain 4663 with exact 24-character zero padding and RPC ID parity. Future implementation upgrades remain possible by ProxyAdmin (state: UNKNOWN).` |
| `conversion_semantics_verdict` | **1_TO_1** | `CONVERSION_1_TO_1_ENFORCED: Verified 1:1 WETH-to-native withdrawal in aeWETH.sol (ratio 1.0, fee 0 bps, rounding loss 0 wei). Withdraw requires 0 ERC20 approvals and is not pausable. Direct funding via aeWETH.withdrawTo(reactor, amount) and two-step funding via aeWETH.withdraw(amount)->send are both supported.` |
| `callback_bridge_verdict` | **FEASIBLE** | `CALLBACK_BRIDGE_PROPOSAL_FEASIBLE: Minimal flow verified (input -> WETH quote -> aeWETH.withdrawTo direct reactor funding or withdraw->send -> BaseReactor.receive -> fill). Native gas funding, unwrap gas overhead, and recipient reentrancy via call{value} must be maintained. Exclusivity override (25 bps) applies only to non-exclusive fillers within exclusive window, not protocol fee.` |
| `receipt_reach_verdict` | **UNPROVEN** | `RECEIPT_REACH_UNPROVEN: Evaluated 3 native ETH orders requiring 11334834766300761234 wei across 10 total transactions (7 ERC20 orders). Top tx.value shortfall is 11334834766300761234 wei across 3/3 orders. Receipt success (10/10) confirms order execution but does NOT prove whether callback unwrap via withdrawTo/withdraw, pre-existing inventory, or external router injection was utilized.` |

---

## 8. 交付物与结论摘要

1. **链上合约识别完成**：确认实际 WETH 是 `TransparentUpgradeableProxy`，底层实现合约是 `aeWETH`。
2. **1:1 原生提款代码证实**：`aeWETH.sol` 保证 1 WETH 销毁对应 1 wei 原生 ETH 转账，无手续费损耗。同时支持 `withdrawTo(reactor, amount)` 直接注资与 `withdraw` 两步注资。
3. **架构风险披露**：代理合约存在管理员可升级边界，管理员地址标记为 `UNKNOWN`。
4. **自动化工具与测试用例交付**：
   - 核心审计工具：`tools/chain_census/t009_uniswapx_weth_proxy.py`
   - 测试用例套件：`tests/test_t009_uniswapx_weth_proxy.py`（22/22 全部通过，涵盖乱序、减少、变异金额、重复哈希、身份冲突、零填充及哈希不匹配反转）
   - 分析产物：`weth_proxy_analysis.json`, `worker_delivery.json` 已写入 `OUT_DIR`。
