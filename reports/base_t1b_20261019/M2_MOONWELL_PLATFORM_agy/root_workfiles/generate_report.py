import json

report_content = """# M2 MOONWELL PLATFORM 评估报告：Moonwell 平台靠不靠谱（公开资料 + 链上只读核验）

> **评估目标**：用户在考虑是否参与 Moonwell（Base 链借贷协议）的清算，这意味着在清算过程中或清算后需要**持有 Moonwell 的 mToken（如 mUSDC）一段时间**。本报告基于客观链上调用事实与官方公开资料，深入回答该协议的安全性、靠谱程度及持有 mToken 的可识别风险。
> **评估日期**：2026-10-20
> **核验快照块号**：Base Block `52841153` (`0x3264ac1`)
> **端点**：`https://mainnet.base.org`（显式 User-Agent: `mev-research-m2/1.0`）

---

## 一、审计情况（Audits）

### 1.1 审计方、时间、范围与报告链接

Moonwell（包括其 Base 部署及核心模块）长期由多家知名安全审计公司进行多轮代码审计，官方在文档中完整公开了历次审计记录：

| 审计时间 | 审计机构 | 审计范围 / 模块 | 官方审计报告链接 | 关键结论与高危项情况 |
| :--- | :--- | :--- | :--- | :--- |
| **2023-07** | **Code4rena** | Base 核心市场模块（ChainlinkCompositeOracle, MultiRewardDistributor, TemporalGovernor） | [Code4rena 报告](https://code4rena.com/reports/2023-07-moonwell) | **0 High**，17 Medium，56 Low/NC。无未修复的高危严重级别漏洞。 |
| **2023-07** | **Halborn** | Base 部署合约（MultiRewardDistributor, WETHRouter, TemporalGovernor, ChainlinkCompositeOracle, ChainlinkOracle） | [Halborn 报告](https://www.halborn.com/audits/moonwell/smart-contract-assessment-ee5fd4) | 评估并通过 Base 上线前核心治理与预言机架构。 |
| **2023-08** | **Halborn** | CompoundERC4626 金库合约 | [Halborn 报告](https://github.com/HalbornSecurity/PublicReports/blob/master/Solidity%20Smart%20Contract%20Audits/Moonwell_Finance_Compound_Vault_Smart_Contract_Security_Assessment_Report_Halborn_Final.pdf) | ERC4626 标准包装器，降低抵押整合风险。 |
| **2024-02** | **Kauz Security** | 跨链治理（MultichainGovernor, MultichainVoteCollection, xWELL, WormholeBridgeBase, ConfigurablePauseGuardian） | [Kauz 报告](https://github.com/moonwell-fi/moonwell-contracts-v2/blob/main/audits/Kauz_Cross-Chain-Governance_Audit.pdf) | 重点审计跨链治理投票与守护者暂停机制。 |
| **2024-03** | **CodeHawks (Cyfrin)** | 委托修复器（DelegateFixer, DelegateMadFixer） | [CodeHawks 报告](https://codehawks.cyfrin.io/c/2024-03-Moonwell) | 修复委托治理记账逻辑。 |
| **2024-07** | **Halborn** | xWELLRouter, MultichainGovernor, WormholeBridgeAdapter, MIP-M00 | [Halborn 报告](https://www.halborn.com/audits/moonwell/smart-contract-assessment-cfff66) | 跨链代币路由与多链治理升级。 |
| **2025-02** | **Halborn** | Auctions 储备拍卖与存款（Reserve & ERC20HoldingDeposit） | [Halborn 报告](https://www.halborn.com/audits/moonwell/moonwell---sca-reserve--erc20holdingdeposit-6e898a) | 拍卖合约与资产留存隔离。 |
| **2025-03** | **Halborn** | Curve MultiRewards 奖励模块 | [Halborn 报告](https://www.halborn.com/audits/moonwell/curve-multirewards-f3d16f) | 奖励分发安全性核验。 |
| **历史审计** | **Halborn** | Apollo V1/V2、Artemis V1/V2、Safety Module（2021–2022） | [Moonwell 审计汇总文档](https://docs.moonwell.fi/moonwell/protocol-information/audits) | 早期波卡生态 Moonriver / Moonbeam 分支审计。 |

### 1.2 有无未修复的高危项

- **结论**：**无未修复的代码级高危（High/Critical）漏洞**。
- **事实依据**：在 2023 年 7 月针对 Base 部署的 Code4rena 公开竞赛中（[报告链接](https://code4rena.com/reports/2023-07-moonwell)），官方统计原文引述为：*“The C4 analysis yielded an aggregated total of 17 unique vulnerabilities. Of these vulnerabilities, 0 received a risk rating in the category of HIGH severity and 17 received a risk rating in the category of MEDIUM severity.”* 发现的 17 个中危问题（涉及 Wormhole 守护者变更、利率模型在极端利用率下的计算、奖励分发等）均已在后续部署前修复或确认。
- **潜在隐患**：审计主要覆盖单合约代码实现规范，但无法完全消除借贷协议在“**预言机极端偏离 × 薄流动性抵押品 × 极端行情利用率穿仓**”下的复合经济学攻击与坏账风险。

---

## 二、历史事故表（Historical Incidents）

Moonwell 自 2022 年成立以来在多条链（Moonbeam、Moonriver、Base）上发生过多次坏账、预言机事故和市场利用事件，具体详见下表：

| 发生日期 | 发生链 | 涉及金额 (USD) | 事故根本原因 | 官方事后报告 / 提案链接 | 坏账与损失处置方案 |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **2026-08-27** | **Base** | 借出 **$11.03M**；残留坏账 **$9.13M**（其中 USDC 坏账 **$2.35M**） | **MAMO 市场经济学利用**：攻击者直接向 mMAMO 合约转入 53.39M MAMO 绕过 supply cap 人为拉高 cToken 每股净值汇率（3.68倍），同时在 DEX 操纵薄流动性 MAMO 预言机价格（0.0106刀拉至0.4025刀），虚增抵押品价值达 $22.34M 后借空 Moonwell 资金池（cbBTC, WETH, USDC, wstETH）。 | [官方 Post-Mortem: MAMO Market Incident on Base](https://forum.moonwell.fi/t/post-mortem-mamo-market-incident-on-base/2208) | **储备金不足以完全覆盖，治理重整中**。USDC 池流动性枯竭（100% 利用率），执行 MIP-X66 救急；储户面临先到先得提款挤兑与约 $2.35M USDC 坏账潜在分摊风险（[Topic 2224](https://forum.moonwell.fi/t/formal-governance-request-treatment-of-post-incident-depositors-and-recovery-plan-for-the-base-musdc-core-market/2224), [Topic 2230](https://forum.moonwell.fi/t/governance-request-fair-withdrawal-mechanism-for-the-illiquid-base-musdc-market/2230)）。 |
| **2026-02-15 至 2026-02-18** | **Base** | 被误清算 **1096.3 cbETH**；产生 **$1.78M** 坏账；净损失 **$2.68M** | **预言机配置重大失误**：MIP-X43 启用 Chainlink OEV 包装器时配置错误，未将 cbETH/ETH 乘以 ETH/USD，直接将未经折算的原始汇率（约 1.12）作为美元价，导致 cbETH 报价跌至 $1.12（实际市价 $2,200），清算机器人瞬间清算借款人抵押品并造成穿仓。 | [MIP-X43 cbETH Oracle Incident Post-Mortem](https://forum.moonwell.fi/t/mip-x43-cbeth-oracle-incident-summary/2068) | **储备金先行赔付 + 未来协议收入分期补偿**：从 Apollo Treasury 拨付 $310,000 先行先行赔付，剩余约 $2.37M 亏损通过未来协议手续费和 OEV 收益向 181 位受害借款人分批偿付（[Topic 2084](https://forum.moonwell.fi/t/recovery-plan-cbeth-incident-and-moonwell-apollo-onboarding/2084)）。 |
| **2025-11-04** | **Base** | 约 **$3.70M** 坏账 | **wrsETH 预言机喂价异常**：流动性质押代币 wrsETH 价格源出现异常偏离，导致攻击者在借贷市场中超额借走抵押资产（主要波及 cbXRP 等池）。 | [Remediation of Bad Debt Using Reserves (Topic 2022)](https://forum.moonwell.fi/t/remediation-of-bad-debt-from-10-10-using-reserves/2022) | **协议储备金部分吸收 + 逐步清理**：由于坏账规模超出当时全部储备金，治理提案优先使用可用储备清偿高息市场，剩余坏账挂账由协议后续收入消化。 |
| **2025-10-10** | **Base** | 约 **$1.70M** 坏账 | **极端行情跨市场价格倒挂套利**：宏观市场暴跌期间，预言机更新滞后导致 Moonwell 抵押定价与外部 DEX 现价严重脱节，套利者闪电贷抵押后低价借空 VIRTUAL, MORPHO, AERO 并高价卖出，清算人无法盈利导致池子穿仓。 | [Anthias Labs 10/10 事故分析 (Topic 1983)](https://forum.moonwell.fi/t/anthias-labs-report-on-the-events-of-october-10th-2025/1983) | **协议储备金全额吸收**：Moonwell Base 储备金（当时约 $1.7M USDC/ETH 储备）全额用于买断并销毁坏账仓位（[Topic 2022](https://forum.moonwell.fi/t/remediation-of-bad-debt-from-10-10-using-reserves/2022)）。 |
| **2022-08-01** | **Moonbeam / Moonriver** | 涉及数百万美元 mad 资产贬值与 FRAX 坏账 | **Nomad 跨链桥被黑波及**：Nomad Bridge 发生 1.9 亿美元黑客攻击，导致 Moonwell 抵押的 mad 封装资产（madUSDC, madWBTC）价值归零，借款人放弃归还借款，FRAX 池产生大量坏账。 | [Nomad Incident Recovery Roadmap (Topic 732)](https://forum.moonwell.fi/t/roadmap-for-the-moonwell-community-on-nomad-incident-recovery/732) | **设立追偿路线图 + 储备金折价清偿**：通过治理逐步将抵押因子调零，并协助社区参与 Nomad 资产追偿方案，残余坏账由协议储备金分批冲销。 |

---

## 三、2026 年 10 月：USDC 100% 利用率与 AERO 清算的官方处置

### 3.1 Base 上 USDC 市场利用率 100% 的根本原因与官方处置

1. **链上核验现状**（Base Block `52841153`）：
   - `mUSDC.getCash()`: **`377`**（按 6 位精度即 **`0.000377 USDC`**，实际可提现现金已经归零！）。
   - `mUSDC.totalBorrows()`: **`7,901,610.40 USDC`**。
   - 实际借贷池资金利用率：$\frac{7,901,610.40}{7,901,610.40 + 0.000377} = \mathbf{99.999999\% \approx 100.00\%}$！
2. **发生根本原因**：
   - 该 100% 利用率源自 **2026 年 8 月 27 日 MAMO 市场黑客攻击的连锁反应**。黑客借空池中 USDC 并通过 Wormhole CCTP 跨链洗走，导致 USDC 核心市场形成约 **2,346,406.65 美元**的未偿还借款坏账（Anthias Labs 官方周报数据）。
   - 随之而来的储户挤兑将池中剩余正常现金全部提光。
3. **官方讨论与处置提案**：
   - **冻结新借款**：Moonwell 将 USDC 的借款上限下调为 0（链上 `borrowCaps(mUSDC) = 1`），防止新增借款借出。
   - **治理争议（[Topic 2224](https://forum.moonwell.fi/t/formal-governance-request-treatment-of-post-incident-depositors-and-recovery-plan-for-the-base-musdc-core-market/2224) 与 [Topic 2230](https://forum.moonwell.fi/t/governance-request-fair-withdrawal-mechanism-for-the-illiquid-base-musdc-market/2230)）**：储户在官方论坛发起正式诉求，指出市场处于“零可赎回现金、100% 利用率、提款完全依赖正常借款人还款且遵循先到先得（First-come, first-served）”的极端不公状态；较早提现的用户能全额逃离，而留在池中的 mUSDC 储户面临坏账集中承担的巨大风险。
   - **执行 MIP-X66 注入流动性**：治理通过 MIP-X66 动用储备金与跨链流动性试图缓解压力，但截至 10 月中旬 USDC 坏账缺口仍高达 227 万美元，利用率依然钉死在 100%。

### 3.2 AERO 大额清算与市场处置（10/07–10/15 前后）

1. **官方周报清算数据**（Anthias Labs Topic 1772 Post #86, #87）：
   - **10/02 - 10/08 周期**：Base 全市场发生 92 次清算，清算没收抵押品中 AERO 为 282.72 枚，全网以 cbETH（18次）、USDC（37次）为主。
   - **10/09 - 10/15 周期**：Base 全市场发生 118 次清算，总计没收抵押品 $124,477.63，偿还债务 $113,161.48。其中 USDC 抵押品清算高达 69 次（没收 $123,407.79），AERO 清算 1 次。
2. **官方处置与参数大幅收紧**：
   - **MIP-X68（9 月底执行）**：Anthias Labs 针对薄流动性资产全面防御，将 AERO 抵押品借贷系数（Collateral Factor）直接下调至 **60%**（链上核验 `markets(mAERO).collateralFactor = 0.6`）。
   - **市场容量封顶**：Comptroller 上将 AERO 的 `borrowCaps(mAERO)` 与 `supplyCaps(mAERO)` 双双限制为 **1**（链上核验返回值均为 `0x01`），完全禁止新增存入与新增借出。
   - **AERO 迁移公告（10 月中旬）**：官方治理周报（Week of Oct 12th, Topic 786 Post #141）指出，Aerodrome 与 Velodrome 正在进行代币合并（统一为 Aero 平台，定于 10 月 21 日启动，1:1 转换），在此期间 AERO 流动性持续萎缩，协议严格维持限制措施以防止类似 MAMO 的操纵清算惨剧再次上演。

---

## 四、治理与权限（链上核验结果）

本章节数据全部来自于在 Base 主网快照块 **`52841153`** 对 Comptroller 及相关合约执行的只读 `eth_call` 与 `eth_getCode`：

### 4.1 Comptroller 核心角色与参数核验

- **Comptroller 代理合约地址**：`0xfBb21d0380beE3312B33c4353c8936a0F13EF26C`
- **链上核验结果**：

| 方法调用 | 原始返回值 (Hex) | 解码值 | 角色 / 参数说明 |
| :--- | :--- | :--- | :--- |
| `admin()` | `0x000...8b621804a7637b781e2bbd58e256a591f2df7d51` | `0x8b621804a7637b781e2bbd58e256a591f2df7d51` | 协议管理员（跨链时间锁合约 TemporalGovernor） |
| `pauseGuardian()` | `0x000...b9d4acf113a423bc4a64110b8738a52e51c2ab38` | `0xb9d4acf113a423bc4a64110b8738a52e51c2ab38` | 紧急暂停守护者（可在紧急状态下暂停市场 Mint/Borrow） |
| `borrowCapGuardian()` | `0x000...08edebffae68970dcf751baa826182b3a4acfc05` | `0x08edebffae68970dcf751baa826182b3a4acfc05` | 借款上限守护者（可快速下调借款上限为 0 防御攻击） |
| `supplyCapGuardian()` | `0x000...08edebffae68970dcf751baa826182b3a4acfc05` | `0x08edebffae68970dcf751baa826182b3a4acfc05` | 存款上限守护者（控制存款上限） |
| `oracle()` | `0x000...ec942be8a8114bfd0396a5052c36027f2ca6a9d0` | `0xec942be8a8114bfd0396a5052c36027f2ca6a9d0` | 预言机路由合约（ChainlinkCompositeOracle） |
| `liquidationIncentiveMantissa()` | `0x0f43fc2c04ee0000` | `1100000000000000000` (1.10) | 清算奖励系数：**10% 清算激励**（扣除抵押品价值为债务的 110%） |
| `closeFactorMantissa()` | `0x06f05b59d3b20000` | `500000000000000000` (0.50) | 关闭因子：单次清算最多偿还借款人违约债务的 **50%** |

### 4.2 管理员（Admin）深度穿透与时间锁机制

对 `admin` 地址 `0x8b621804a7637b781e2bbd58e256a591f2df7d51` 进行代码与权限透视：
1. **代码检查**：`eth_getCode` 字节长度为 **8,658 字节**（确认为大型智能合约，即 Moonwell 的跨链时间锁治理合约 **TemporalGovernor**）。
2. **时间锁延迟参数**：
   - `proposalDelay()` 返回 `0x15180` = **`86,400 秒`（严格的 24 小时时间锁延迟）**。任何从主链治理下达的参数修改、逻辑升级都必须在 Base 上等待满 24 小时后才能被执行。
   - `permissionlessUnpauseTime()` 返回 `0x278d00` = **`2,592,000 秒`（30 天）**。
   - `wormholeBridge()` 返回 `0xbebdb6c8ddc678ffa9f8748f85c815c556dd8ac6`（接收 Wormhole 跨链治理消息）。
3. **Admin 的拥有者（Owner）**：
   - 调用 `owner()` 返回 `0x446342af4f3bcd374276891c6bb3411bf2f8779e`。
   - 对该地址执行穿透，其为标准的 **Gnosis Safe 多签合约**：
     - `getThreshold()`: **`3`**
     - `getOwners()`: 包含 **5 个独立多签持有者地址**：
       - `0xb2f5a22bd154924402cf31a95e61587f0f1ede3c`
       - `0xd791292655a1d382fcc1a6cb9171476cf91f2caa`
       - `0xee6aa761cfade360de0488a57d98be0aef5e06e2`
       - `0xf442eb9fd299607b0c15a29f5107ed717ed352c7`
       - `0x2228375a0bd358fa2d04aab70cf057cff7c863c7`
   - **权限结论**：Moonwell 在 Base 上实行 **“DAO 跨链治理投票 + 24小时时间锁执行”**，同时由 **3/5 Gnosis Safe 多签**充当紧急安全理事会 / 守护者，可在出现黑客攻击或严重预言机错误时立即暂停市场或缩减上限（但守护者无法绕过时间锁直接窃取资金）。

### 4.3 核心市场状态与参数对比（mUSDC vs mAERO）

| 核验项目 | mUSDC (`0xedc817...7d176c22`) | mAERO (`0x73902f...9e369ba6`) | 影响与解读 |
| :--- | :--- | :--- | :--- |
| **`getCash()` (池内现金)** | **`377` (0.000377 USDC)** | `1,975,856.07 AERO` | **mUSDC 几乎零现金，处于极限挤兑与流动性枯竭状态** |
| **`totalBorrows()` (总借款)** | `7,901,610.40 USDC` | `1,075,831.91 AERO` | 绝大部分 USDC 被借出未还 |
| **`totalReserves()` (总储备)** | `79,146.52 USDC` | `11,697.75 AERO` | 储备金与 234 万坏账相比杯水车薪 |
| **`reserveFactorMantissa()`** | `0.10` (10%) | `0.35` (35%) | 借款利息提留进储备金的比例 |
| **抵押借贷系数 (CF)** | **`0.88` (88%)** | **`0.60` (60%)** | AERO 抵押借贷能力被 MIP-X68 大幅削弱至 60% |
| **`borrowCaps()`** | **`1` (上限冻结)** | **`1` (上限冻结)** | 官方已对两市场执行借款上限冻结（封顶） |
| **`supplyCaps()`** | `200,000,000 USDC` | **`1` (上限冻结)** | AERO 已被禁止新增存款 |
| **`mintGuardianPaused()`** | `False` | `False` | 未触发全网强制停止 Mint |
| **`borrowGuardianPaused()`** | `False` | `False` | 未设置单独守护者借款暂停（通过 Cap=1 实现） |

---

## 五、规模（DefiLlama 公开数据）

- **数据读取时间**：2026-10-20
- **数据来源**：[DefiLlama Moonwell 数据页](https://defillama.com/protocol/moonwell)（API: `https://api.llama.fi/protocol/moonwell`）
- **各链 TVL 与借款额分布**：

| 网络 / 资产维度 | TVL (净未借出流动性) | Borrowed (借贷总额) | Staking (质押) | 占比说明 |
| :--- | :--- | :--- | :--- | :--- |
| **Base** | **$18,787,263** (~1879 万美元) | **$13,815,913** (~1382 万美元) | **$2,058,839** | **占全协议规模的 90% 以上**，是核心主战场 |
| **OP Mainnet** | $701,076 | $238,710 | - | 次要市场 |
| **Ethereum** | $695,542 | $1,568,342 | - | 规模较小 |
| **Moonbeam** | $0 | $0 | $0 | 已经完成弃用清退（Deprecated） |
| **全协议总计** | ~$20.18M | **$15,622,965** (~1562 万美元) | $2,058,839 | 整体属于中小型借贷协议 |

---

## 六、预言机架构（Oracle Infrastructure）

1. **预言机方案**：
   - 根据 Moonwell 官方技术与安全文档（[官方说明链接](https://docs.moonwell.fi/moonwell/protocol-information/security#ethereum-base-and-op-mainnet-chainlink-price-oracles)）：
     *“Moonwell uses Chainlink Price Oracles on Base and Optimism Mainnet to deliver accurate, tamper-resistant price data.”*
   - 在 Base 上采用 **Chainlink Price Oracles** 以及 **ChainlinkCompositeOracle**（多层合成预言机包装器，用于合成汇率折算与 OEV 订单流价值捕获）。
2. **预言机历史痛点与系统性风险**：
   - 尽管 Chainlink 本身具有高度抗操纵性，但在 2026 年 2 月由于 **人工治理提案（MIP-X43）的配置疏忽**，将 cbETH/ETH 喂价直接当作 cbETH/USD 读入，导致预言机报出 1.12 美元的毁灭性错价，触发大面积错误清算。
   - 此外，对于长尾或薄流动性代币（如 MAMO、VIRTUAL），去中心化预言机极易在现货深度不足时被外部拉盘操纵，从而在 Moonwell 内部制造虚假抵押品借空主流资产。

---

## 七、持有 mToken（特别是 mUSDC）的风险清单

用户在参与 Moonwell 清算过程中，如果需要持有清算得到的抵押凭据或底层凭证 **mUSDC** 一段时间，必须清晰识别以下 6 大致命风险：

### 1. 流动性锁定与无法兑付风险（Liquidity Lock-in / Bank Run Risk）——【极高风险】
- **现象与依据**：链上核验显示当前 mUSDC 的 `getCash()` 仅为 **`377`**（0.000377 USDC，即实际可用现金为 0），利用率高达 **100%**。
- **直接后果**：清算人即使持有大额 mUSDC，**在借贷池中也无法立即调用 `redeem()` 赎回为真实 USDC**！必须等待池中产生新增还款或官方注入外部流动性。

### 2. 坏账集中承担与先到先得挤兑风险（Bad Debt Concentration Risk）——【极高风险】
- **现象与依据**：根据官方 Anthias Labs 报告，mUSDC 当前背负高达 **2,346,406 美元**的坏账敞口，而储备金仅 7.76 万美元，存在严重资不抵债缺口。
- **机制缺陷**：在 Compound v2 / Moonwell 机制中，赎回完全实行 **“先到先得（First-come, first-served）”**。一旦有少量借款人归还 USDC 或有外部流动性进入，会被链上抢跑机器人或脚本瞬间提走（[Topic 2230 储户治理诉求](https://forum.moonwell.fi/t/governance-request-fair-withdrawal-mechanism-for-the-illiquid-base-musdc-market/2230)）。**最后留在池中的 mToken 持有者将按比例被迫社会化承担全部不可收回的坏账损失**！

### 3. 名义高 APY 的“账面利息陷阱”（Paper Yield Trap）——【高风险】
- **现象与依据**：由于 100% 利用率触碰了利率曲线的最高惩罚拐点（Kink），界面会显示极其惊人的借款与存款 APY。
- **本质**：这些利息是基于无法收回的坏账（bad debt receivables）名义滚存记账的，**数字增加并不代表实际可以兑现的资金增加**，盲目追求高 APY 会被长时间套牢。

### 4. 市场暂停与守护者行政干预风险（Pause & Administrative Risk）——【中高风险】
- **现象与依据**：Comptroller 配备了 `pauseGuardian`（`0xb9d4...ab38`）和 3/5 Gnosis Safe 多签。
- **后果**：一旦协议再次遭遇闪崩或预言机异常，守护者可能立即冻结 mToken 的转账、借贷或赎回，导致持有者的资产在较长一段行政处置期内处于不可调拨状态。

### 5. 治理与时间锁滞后风险（Governance Timelock Lag）——【中风险】
- **现象与依据**：Base 上的管理员为 `TemporalGovernor`，设有 **24 小时硬性时间锁延时**（`proposalDelay = 86400`），治理提案需跨链传递与投票（需 3-5 天）。
- **后果**：在 2026 年 2 月 cbETH 错价事故中，即使团队 4 分钟内发现了错价，但因为时间锁无法旁路，错误清算足足持续了数天。如果后续参数出现突变，用户无法指望治理即时生效来解救流动性。

### 6. 长尾资产池穿仓传染风险（Cross-Market Collateral Contagion）——【中高风险】
- **现象与依据**：Moonwell Core Market 属于共享流动性池模型（Shared Pool），多个长尾资产（如过去的 MAMO、VIRTUAL，以及 AERO、WELL）均可作为抵押品借出主流稳定币 USDC。
- **后果**：只要任何一个长尾代币的预言机或流动性被击穿，攻击者就会优先将池中的 USDC 借空逃逸，导致 mUSDC 储户屡屡成为最终买单人。

---

## 八、大白话结论：Moonwell 靠不靠谱？能否参与清算？

### 8.1 靠谱程度综合评定

| 评估维度 | 评级 | 真实客观评语 |
| :--- | :---: | :--- |
| **智能合约代码** | **中上** | 代码基于成熟的 Compound v2 架构二次开发，经 Halborn、Code4rena 等多次审计，底层代码本身无显性低级后门。 |
| **经济与风控模型** | **较差** | 长期允许薄流动性甚至高投机性长尾资产（MAMO、cbXRP 等）进入 Core 共享池作为抵押品，风控参数设定激进，多次遭到利用穿仓。 |
| **抗事故与偿付韧性** | **中等偏低** | 储备金积累量严重不足（USDC 储备仅 7.7 万美元，无法覆盖 234 万美元坏账），发生重大事故后恢复周期漫长，容易陷入深度流动性枯竭。 |
| **当前健康状态** | **极度亚健康（ICU 状态）** | **Base USDC 市场利用率 100%，流动性耗尽，正处于坏账重整和提款踩踏期。** |

### 8.2 给清算参与者的直接行动建议

1. **绝对不要“被动或主动持有 mUSDC”**：
   - 用户若参与清算，必须能**在同一原子交易内（例如利用 Flashloan 闪电贷）完成清算并立即卖出没收的抵押品还贷**！
   - **千万不要接受需要把资本沉淀为 mToken 并跨块等待的策略**。如果清算结算给你的是 mUSDC，你拿到的是“一张账面名义承兑、但池内现金为 0 且面临 234 万美元坏账分摊的不可兑付欠条”！
2. **警惕先到先得的提款踩踏**：
   - 当前任何零星的还款流动性都会被高频 MEV 机器人抢先兑现，普通人进入基本等同于资金被强制锁死。
3. **结论一句话**：
   > **Moonwell 不是诈骗盘，治理与审计框架完整；但在经济学与资产安全层面，当前 Base 上的 USDC 借贷池已遭受重创穿仓，属于高风险不良资产处置区。参与清算只能做“原子级闪电套利”，坚决不能持有其 mToken。**

---

## 九、“未查到”清单（Unverified / Missing Information）

根据数据真实性硬性红线要求，对调研过程中未能在权威公开渠道查证的具体细节如实列示如下：
1. **关于 2026 年 10 月 07–15 日期间是否存在“单笔特大额 AERO 清算交易的链上哈希与清算人地址”**：
   - 官方周报披露该期间 AERO 市场处于借款上限冻结（Borrow Cap=0）、抵押系数削减为 60%、代币筹备 10/21 合并迁移状态，且 10/09–10/15 官方统计 Base 上 AERO 仅记录 1 笔清算（$0.31），未查到 10/07–10/15 期间有数百万美元级别的单笔 AERO 链上清算公告（该期间最大规模清算是针对 USDC 抵押品的 69 笔清算，累计 $12.3 万美元）。
2. **MIP-X66 对 USDC 坏账的最终清偿完成时间表**：
   - 官方论坛（Topic 2224, 2230）有储户就 MIP-X66 的具体流动性注入数额和全额偿还时间多次质询治理团队，但截至 2026-10-20 官方尚未给出明确承诺“何年何月全额完成 234 万美元坏账兜底”的法定治理定论。

---
TASK_STATUS: DONE
"""

with open("reports/base_t1b_20261019/M2_MOONWELL_PLATFORM_agy/REPORT_M2_MOONWELL_PLATFORM_CN.md", "w", encoding="utf-8") as f:
    f.write(report_content)

print("Report successfully generated!")
