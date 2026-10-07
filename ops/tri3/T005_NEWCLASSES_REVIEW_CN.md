# T005 新策略类别普查与候选分流评估报告

## 1. 执行概述与方法论纪律

本报告针对链上全景普查中除常规同池/白名单内简单套利之外的新策略类别进行离线分流、实证归因与获取速率测算。分析基于本地 Seg1 真实回执归因数据（证据根目录 `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/census`）及标准化紧凑输入模式（`T005_basis.jsonl`）。

### 1.1 三项核心纪律遵循
1. **动态结论拼装，零写死结论句**：
   脚本与报告中禁止预先写死任何结论性句子。所有结论句必须由判据变量（样本数 $n$、门槛、金额、速率等）动态拼装，能够随输入数据的变化实时翻转。根据第一性原则，**「结论为负或数据未观测是客观且预期的实证结果，严禁粉饰」**。
2. **禁止形容词替代计算**：
   严禁使用无依据的「一致 / 印证 / 接近 / 优于 / 充裕 / 稳健」等主观形容词，必须严格给出实际数值、参考值与具体差值。对于因成本缺失而无法折算净利润的指标，明确记录「无法折算，原因是 gas_usd 缺失/未关联，不能虚构净利润速率」。
3. **判据退化自动发现与显式隔离**：
   分母接近 0 或样本量 $n < 5$ 时，显式标记为 `DEGENERATE`（样本退化）并从综合确定性裁决中剔除，严禁混入总裁决。未提供事件日志的机制显式标记为 `UNOBSERVED`（未观测），明确指出「观测事件数 0 仅代表供给数据集中无该事件，不代表全链无机会」。

### 1.2 历史数据口径澄清
历史开发记录中曾提及的 $393/h 与 $812.8/h 均来自早期非 P3 阶段的局部探索性记录与不同统计口径，**并非当前 P3 全链总额，亦非当前有效基准阈值**。本报告完全基于实际窗口观测秒数（Seg1 实测 14,399.93 秒 = 3.99998 小时）进行严格折算，不采用任何未经验证的外推阈值。

---

## 2. Seg1 本地实证数据源与状态核验

### 2.1 输入文件与哈希
- **Attribution 源文件**: `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/census/p3_seg1/raw/attribution.json`
  - SHA-256: `fa1390240798c4d6549d52b9b36aeed3ef9171248b1a22cea9709ba284c47730`
- **Census 报告文件**: `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/census/p3_seg1/report_cw2/census_report.json`
  - SHA-256: `955d85d7741695ea4ce276b539958ee1824cb613ff1709d69e46a7ce3e16447c`
- **标准化输入契约**: 兼容后续 `ops/t2/census/T005_basis.jsonl`，首行 `type=metadata` 承载区间与源 SHA，后续行 `type=incumbent`。

### 2.2 样本分布与状态严格过滤
- **总候选交易数 (Incumbents)**: 4,448 笔。
- **状态过滤准则**:
  - 严格纳入已确认获取（Strict Proven）状态：`CONFIRMED`（1,319 笔）与 `CONFIRMED_SINK`（1,121 笔），合计 **2,440 笔**。
  - **严禁累加状态**: `CONFIRMED_SINK_CONTRACT`（58 笔）按规约不具备排他性利润归因，严格排除。
  - 未确认/不可比状态：`UNKNOWN_NATIVE`（782 笔）、`MAGNITUDE_MISMATCH`（472 笔）、`AMBIGUOUS`（266 笔）、`UNWRAPPED_NATIVE`（266 笔）、`UNCONFIRMED`（164 笔），均不计入已确认获取统计。
- **实测时间窗口**:
  - 区块高度: `81709409` 至 `81850663`（总跨度 141,255 块）。
  - 实际观测时长: 14,399.9322 秒（折合 **3.99998 小时**）。

---

## 3. 五大候选类别分流评估

针对 2,440 笔严格确认的实测套利交易，结合第一性原则判据进行五大类别分流：

| 类别名称 | 严格确认笔数 (n) | 确认毛利 (USD) | 毛利获取速率 (USD/h) | 净利 (USD) | 净利获取速率 (USD/h) | 判定状态 | 样本退化状态 |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `OUTSIDE_WHITELIST_LARGE_SWAP` | 2 | 155.1038 | 38.7761 | 未知 | 无法折算 | **DEGENERATE** | 是（$n=2 < 5$） |
| `SAME_TOKENPAIR_DIFF_FEE_CROSSPROTOCOL` | 1062 | 399.6296 | 99.9079 | 未知 | 无法折算 | **POSITIVE** | 否（样本充裕 $n=1062$） |
| `NEW_POOL_PROXIMITY` | 0 | 0.0000 | 无法折算 | 未知 | 无法折算 | **UNOBSERVED** | 是（事件未供给） |
| `LENDING_LIQUIDATION` | 0 | 0.0000 | 无法折算 | 未知 | 无法折算 | **UNOBSERVED** | 是（事件未供给） |
| `WRAPPERS_LST_DEVIATION` | 0 | 0.0000 | 无法折算 | 未知 | 无法折算 | **UNOBSERVED** | 是（汇率凭证未供给） |

### 3.1 类别判定陈述与依据剖析

1. **白名单外大额兑换 (`OUTSIDE_WHITELIST_LARGE_SWAP`)**:
   - **判据规则**: 交易包含观察名单外池（`all_legs_in_watchlist=False`），且确认毛利 $\ge \$10.0$。
   - **实测结果**: 匹配 2 笔（哈希示例: `0x7bfa00...`，毛利分别为 $141.52 与 $13.58，合计 155.1038 USD）。
   - **动态裁决**: 样本量 $n=2$ 低于统计有效门槛 $\min(n)=5$。判定状态为 **`DEGENERATE`**。该类别因样本量过小发生判据退化，已显式排除出综合裁决，不得混入总裁决。
2. **同币对跨协议/跨费率 (`SAME_TOKENPAIR_DIFF_FEE_CROSSPROTOCOL`)**:
   - **判据规则**: 交易涉及相同代币对在不同协议（如 `v3+v4`、`v4+v4-hooked`、`v2+v3`）或不同费率档位间的对冲。未提供费率元数据的单协议交易不得推断为跨费率。
   - **实测结果**: 匹配 1,062 笔，确认毛利 399.6296 USD，折合毛利速率 99.9079 USD/h。
   - **净利折算**: 原始归因数据中未关联交易级 gas 成本，净利记为未知，净利获取速率明确标注「无法折算，原因是 gas_usd 缺失/未关联，不能虚构净利润速率」。
   - **动态裁决**: 样本量 $n=1062 \ge 5$，确认毛利 $> 0$，判定状态为 **`POSITIVE`**。
3. **新池邻近套利 (`NEW_POOL_PROXIMITY`)**:
   - **判据规则**: **必须且仅在供给池初始化事件（`Initialize`/`PoolCreated`/`PairCreated`）或池龄元数据时**，且交易距创建块 $\le 100$ 块方可判定。严禁从未识别池或非白名单池推断新池。
   - **实测结果**: 当前 Seg1 原始归因数据中未挂载工厂创建日志，匹配笔数 0 笔。
   - **动态裁决**: 判定状态为 **`UNOBSERVED`**。依据说明：数据源中未提供池初始化事件凭证。未观测不等于链上零机会。
4. **借贷清算套利 (`LENDING_LIQUIDATION`)**:
   - **判据规则**: **必须且仅在供给已验证清算事件（Aave `LiquidationCall`、Morpho `Liquidate` 等）或清算签名时**方可判定。**严禁从 Morpho Flashloan 推断清算**。Morpho 真实合约地址 `0x9D53d5E3bd5E8d4Cbfa6DB1ca238AEA02E651010` 严格来自仓库合约源码（`contracts/ArbExecutorV2.sol:98`）。
   - **实测结果**: Seg1 回执中未包含借贷协议清算日志，匹配笔数 0 笔。
   - **动态裁决**: 判定状态为 **`UNOBSERVED`**。依据说明：数据集中未提供借贷清算事件凭证。
5. **LST/包装代币汇率脱锚套利 (`WRAPPERS_LST_DEVIATION`)**:
   - **判据规则**: **必须且仅在提供官方兑换率或预言机偏差证据时**方可判定。单纯涉及 wstETH、ezETH、WETH 等代币但无汇率依据的，严格属于缺失汇率，严禁判定为 LST 套利。
   - **实测结果**: Seg1 数据中包含 LST 代币兑换，但未提供预言机历史汇率映射，匹配笔数 0 笔。
   - **动态裁决**: 判定状态为 **`UNOBSERVED`**。依据说明：数据集中未提供汇率偏差实证依据。

---

## 4. 并集去重与防虚增核验 (Union Realized Total)

不同策略假设之间存在天然重叠（例如某笔交易既涉及白名单外池，又属于跨协议套利）。为防止将各类别简单相加导致机会虚增，必须严格计算并集：

- **各类别独立匹配笔数总和**: $2 + 1062 = 1,064$ 笔。
- **去重后并集唯一交易数**: **1,062 笔**。
- **重叠交易笔数**: **2 笔**（该 2 笔大额白名单外交易同时属于跨协议交易）。
- **各类别毛利简单相加总额**: $155.1038 + 399.6296 = 554.7334$ USD。
- **去重后并集确认毛利总额**: **399.6296 USD**。
- **重叠虚增差额**: **155.1038 USD**。
- **并集毛利获取速率**: **99.9079 USD/h**。
- **并集净利获取速率**: **无法折算，原因是 gas_usd 缺失/未关联**。

> [!NOTE]
> **核算结论**：各类别独立相加会导致毛利虚增 155.1038 USD（虚增比例达 $38.81\%$）。去重后并集毛利严格为 399.6296 USD，去重后仅计入一次，确保实证严谨。

---

## 5. 综合判定与退化指标隔离

- **综合判定状态**: **`PARTIAL_POSITIVE`**。
- **有效纳入裁决类别**: `['SAME_TOKENPAIR_DIFF_FEE_CROSSPROTOCOL']`。
- **显式隔离退化/未观测类别**: `['OUTSIDE_WHITELIST_LARGE_SWAP', 'NEW_POOL_PROXIMITY', 'LENDING_LIQUIDATION', 'WRAPPERS_LST_DEVIATION']`。
- **总裁决陈述**:
  有效评估类别数=1（已排除退化类别 `OUTSIDE_WHITELIST_LARGE_SWAP` 及未观测类别 `NEW_POOL_PROXIMITY`, `LENDING_LIQUIDATION`, `WRAPPERS_LST_DEVIATION`）。正收益有效类别为同币对跨协议套利。并集确认毛利为 399.6296 USD，毛利获取速率 99.9079 USD/h；净利获取速率无法折算，原因是 gas_usd 缺失/未关联。判定状态为 `PARTIAL_POSITIVE`。根据第一性原则，结论为负或收益受限是客观且预期的实证结果，禁止粉饰。

---

## 6. 未覆盖机制的下一步有限度只读度量方案 (Bounded Read-Only Measurements)

针对当前 Seg1 数据中处于 `UNOBSERVED` 或 `DEGENERATE` 状态的机制，提出以下下一步离线只读测量方案。所有方案均禁止外网检索、禁止远程 RPC、禁止实盘交互：

### 6.1 借贷协议清算套利 (`LENDING_LIQUIDATION`)
- **机制定义**: 借贷协议（Morpho Blue、Aave V3、Compound V2）发生水下仓位时的清算罚金提取。
- **目标合约**:
  - Morpho Blue: `0x9D53d5E3bd5E8d4Cbfa6DB1ca238AEA02E651010`（来自 `contracts/ArbExecutorV2.sol:98`）。
  - Aave V3 Pool (Arbitrum): `0x794a61358D6845594F94dc1DB02A252b5b4814aD`。
- **所需数据**: 全量区块回执分片（block-receipts / shards）中匹配以下 topic0 的事件日志：
  - `Liquidate`: `0xa4946ede45d0c6f06a0f5ce92c9ad3b4751452d2fe0e25010783bcab57a67e41`。
  - `LiquidationCall`: `0xe413a321e8681d831f4dbccbca790d2952b56f977908e45be37335533e005286`。
- **计算口径**: 扣除抵押品与债务价值差额后，减去 L1+L2 实际 gas 成本：
  $$\text{Net Margin} = V_{\text{seized}} - V_{\text{repaid}} - \text{Gas}_{\text{USD}}$$
- **可证伪条件**: 在目标 141,255 个区块中匹配清算事件数量为 0，或清算扣除 gas 后的中位数净利润 $\le 0$ USD。
- **离线可行性**: 高。本地已有分片日志文件，仅需按 topic 离线 grep 扫描即可完成。

### 6.2 LST / 包装代币脱锚套利 (`WRAPPERS_LST_DEVIATION`)
- **机制定义**: wstETH、ezETH、weETH 等流动性质押代币在 DEX 交易价格偏离官方合约兑换率或预言机定价时的套利。
- **目标代币**:
  - wstETH: `0x5979D7b546e38E414F7E9822514be443A4800529`
  - ezETH: `0x2416092f143378750bb29b79ed961ab192659611`
  - weETH: `0x35751007a407ca6feffe80b3cb397736d2cf4dbe`
- **所需数据**: 离线提取各区块高度下 wstETH 合约的 `stEthPerToken()` 比率日志或 Chainlink 预言机 `AnswerUpdated` 日志，对齐对应 DEX 池的即时成交价。
- **计算口径**: 计算脱锚率 $\delta = |P_{\text{DEX}} - P_{\text{oracle}}| / P_{\text{oracle}}$，当 $\delta > \text{Fee}_{\text{pool}} + \text{Gas} / \text{Size}$ 时判定为可套利机会。
- **可证伪条件**: 全段区块中脱锚率 $\delta$ 始终小于池手续费率（如 Uniswap V3 5 bps），且价差不足以覆盖单笔交易 gas 成本。
- **离线可行性**: 高。仅需将已有的预言机日志表挂载至分流程序比对。

### 6.3 新池创建邻近套利 (`NEW_POOL_PROXIMITY`)
- **机制定义**: 新池创建初期由于做市资金不对称导致的初始定价偏差套利。
- **目标工厂**:
  - Uniswap V3 Factory: `0x1F98431c8aD98523631AE4a59f267346ea31F984`
  - Uniswap V4 PoolManager: `0x498581fF718922c3f8e6Ac144785458aeAd301cD`
- **所需数据**: 工厂合约的 `PoolCreated` 与 `Initialize` 日志，建立池地址到创建块号的映射表。
- **计算口径**: 统计新池创建后 $K \le 100$ 块内的交易笔数与滑点回补毛利。
- **可证伪条件**: 目标区段内新池创建数量为 0，或新池创建后 100 块内无后续交易交互。
- **离线可行性**: 高。工厂事件日志可从本地分片中直接离线抽取。

### 6.4 白名单外大额兑换 (`OUTSIDE_WHITELIST_LARGE_SWAP`)
- **机制定义**: 监测 60/300 池白名单之外的长尾大额交易（输入金额 $\ge \$10,000$）触发的即时价差回补。
- **所需数据**: 非白名单池交易回执、涉及代币的 decimals 与基础价格字典。
- **计算口径**: 模拟反向对冲执行路径与滑点冲击深度。
- **可证伪条件**: 非白名单池交易中 $95\%$ 以上为单向税币/蜜罐合约，或池深度过浅（滑点 $> 10\%$ 吞噬所有毛利）。
- **离线可行性**: 中。依赖非白名单代币有效价格字典的补充。

### 6.5 同币对跨协议跨费率精细化测算 (`SAME_TOKENPAIR_DIFF_FEE_CROSSPROTOCOL`)
- **机制定义**: 同币对在不同协议/费率间的固定价差套利。
- **所需数据**: 关联交易回执中的真实 gas 消耗（`gasUsed * effectiveGasPrice`），闭合净利润口径。
- **计算口径**:
  $$\text{Net Profit} = \text{Confirmed Gross USD} - \text{Gas USD}$$
- **可证伪条件**: 扣除 gas 成本后，跨协议交易的净利润获取速率下降至 $\le 0$ USD/h。
- **离线可行性**: 高。直接通过 `cw_reconcile` 关联已有回执 gas 数据即可完成。

---

## 7. 交付文件清单与核验指令

本次评审严格限制在以下 3 个允许交付的文件：
1. `tools/chain_census/t005_newclasses.py`：实现核心分流引擎、CLI、动态结论装配与退化隔离。
2. `tools/chain_census/test_t005_newclasses.py`：包含 10 项严密单测（Morpho 闪电贷非清算、未知池非新池、缺失汇率非 LST 套利、费率元数据要求、并集去重防虚增、退化隔离、动态结论翻转、严格状态过滤等）。
3. `ops/tri3/T005_NEWCLASSES_REVIEW_CN.md`：本评审报告文档。

所有测试夹具与临时输出均保存在外置磁盘 `scratch/` 目录中，严禁调用任何删除指令（NO shutil.rmtree, unlink, rm）。
