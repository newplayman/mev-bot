# T061 晨会全景机会决策前沿与全机制集成凭据清单 (T061 Opportunity Frontier & Mission Mechanisms Ledger)

> **第一性原理与晨会审查纪律声明**：
> 1. **严禁写死结论**：本报告及判定矩阵中所有结论句严格由底层实测判据变量拼装生成，能随输入数据翻转。明确宣告：**「结论为负或中性是基于证据的客观事实，属于完全可接受乃至预期的分析结果，绝不粉饰」**；
> 2. **禁止形容词替代计算**：严禁使用「一致 / 印证 / 接近 / 优于 / 充裕 / 稳健」等主观修辞替代定量计算；所有比较必须紧跟实测数值与绝对差值（$\Delta$）；凡物理上做不出换算的度量，必须显式注明「无法折算，原因是 X」；
> 3. **判据退化自检与隔离**：样本量过小（$n < 5$ 或 $n < 2$）或分母趋于 0 的项，一律显式标为 `DEGENERATE`，并在综合经验裁决中严格隔离排除，不得混入总体判定；
> 4. **业务定位隔离**：本报告定位为晨会全景机会决策前沿集成账本（Integrated Opportunity Decision Frontier），聚焦多机制横向比对与可达性凭据；严格区别于 T013c 针对特定 10 个 Hook 合约源码字节码与权限位的纵向解构账本；
> 5. **操作与安全边界**：纯前台文档交付（DOCS ONLY, NO IMPLEMENTATION CODE），严禁任何网络请求、RPC 轮询、私钥调用、资金转移或后台常驻任务。

---

## 1. 核心判据汇总与执行状态 (Executive Verdict & Status Assembly)

```text
[CRITERIA_ASSEMBLY]
- C01_P3_FINITE_CENSUS_HOURLY_RATE   = $108.228/h (net=$2450.609634 / window=22.643017h; finite_subset=TRUE, allchain_lower_bound=FALSE, old_393_stale=TRUE)
- C02_T005_DENOMINATOR_MISMATCH      = 20.000h vs 22.643017h (diff=+2.643017h; direct_addition=PROHIBITED, additive_rate=DEGENERATE)
- C03_HOOKED_V4_NET_PROFIT_RATIO     = 49.0689% ($1202.49 / $2450.61; double_count_with_legs=TRUE, separate_sum=INVALID)
- C04_T050_TEMPORAL_COMMON_BLOCKS    = 0 (cash_blocks=146 [82648105..82732614] vs tri_blocks=4543 [82781129..82798603]; common_blocks=0; same_time_capture=UNKNOWN)
- C05_T047_RING_OVERLAP_RATIO        = 24.3243% (exact=9/37; cross_window_topology_only=TRUE, capture_rate=FALSE)
- C06_T054_CAP3_POOLCYCLE_REDUCTION  = 5296 / 263189 (reduction=97.9878%; engine_search_cut=TRUE, real_opportunity=FALSE)
- C07_T060_HOOK_SOURCE_LOCAL_GAP     = 9/68 addresses verified (missing=59/68, ratio=86.7647%; metadata_attestation=FALSE)
- C08_T051_SOURCE_BINARY_BINDING     = UNKNOWN (tri 1143/1144 mismatch recorded; paper_quote_to_cash_proof=INVALID)
- C09_FINANCIAL_CURRENT_PRICES       = UNKNOWN (all live external prices unretrieved under zero-network constraints)
- C10_T056_DELIVERY_TOOL_STATUS      = BLOCKED_BY_TOOL_DEADLINE (exit_code=124, timeout=1200s; negative_strategy_declared=FALSE)

[DYNAMIC_VERDICT]
VERDICT_CODE: FRONTIER_EVIDENCE_GAPS_IDENTIFIED_AND_BOUNDED
STATUS_TEXT : 全链有限普查子集已确认 $108.228/h（$2450.61/22.643h），但因历史时间交集为 0（T050 common_blocks=0）、源码与二进制绑定为 UNKNOWN、Hook 链上返利凭据为 0/10，当前我方真实可执行期望收益（Realizable EV）严格为 UNKNOWN。禁止臆测收益排序，优先修复因果时钟域对齐与无状态回放。
```

---

## 2. 全任务套利机制全景紧凑比对表 (Compact Full Mission Mechanisms Table)

下表覆盖系统规划与普查范围内的全部套利与清算机制。所有统计分母、凭据来源、可达性断言与未知项均以实测审计证据为准：

| 机制名称与协议范畴 | 数值观测子集规模与周期 | 来源与机制凭据 | $q_{b+1}$ 实际可达性凭据 | 我方当前引擎能力 | 核心未知项 (UNKNOWNs) | 下一步决定性测度 |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **常规两腿套利**<br>(`plain 2-leg`)<br>Uniswap V2/V3/Pancake | 周期: 22.643h (81514.9s)<br>全链 2 腿总计: 6,313 笔 / 毛利 $836.02 / 净利 $730.80<br>我方可比在表非 Hook: 5,208 笔 / 净利 $474.04 ($20.94/h) | `P3_REPORT_24H_CN.md` §2.1<br>`w2_tx_table.jsonl`<br>`T006a_QB_SPLIT_CN.md` | **`UNKNOWN`**<br>T050 证实历史现金 146 块与影子 4543 块交集为 0；无同块次块保留证明 | 支持 V2/V3 两腿报价；但滑点/私网 builder bribe 竞争未纳入；历史回放缺少真实执行延迟 | 1. 真实 builder bundle 私网优先费<br>2. 代币转账税 (transfer tax) 损耗<br>3. 真实次块状态驻留时长 | 实施双流实时因果时钟域对齐测试，测算顶块抢跑保留率与报价残差 |
| **Hooked V4 环路**<br>(`hooked V4`)<br>Uniswap V4 + Custom Hooks | 周期: 22.643h (81514.9s)<br>全链笔数: 3,433 笔 (占对手总净利 49.07%)<br>净额: $1,202.49 ($53.11/h)<br>去前 5 稳健净额: $449.56 | `P3_REPORT_24H_CN.md` §2<br>`T013c_TEN_HOOK_LEDGER_CN.md`<br>`T060_HOOKFRONTIER`<br>`T009a_ACCESS_MECHANISMS_CN.md` | **`UNKNOWN`**<br>T013c 确认 Top 10 中返利确证为 0/10；Doppler 等 returnDelta 返还机制未获链上证实 | **完全不支持**<br>当前 `rh_tri` 排除所有非零 Hook 池 (T054 显式过滤 164 池)；无 Hook 回调模拟 | 1. Hook 内部 `afterSwap` 资金记账<br>2. 动态手续费 (dynamic fee) 算法<br>3. 权限位 revert 拦截触发边界 | 建立本地轻量 EVM 无状态调用追踪器，重放 3433 笔历史 Hook 交易的 returnDelta 与净转账 |
| **三腿三角套利**<br>(`tri 3`)<br>跨协议 Token Triangles | 周期: 22.643h (81514.9s)<br>全链 3 腿总计: 6,640 笔 / 净利 $1,584.87 (占 64.67%)<br>我方 T004 影子: 228,691 行，仅 7 行正报价 (最大 $2.33) | `P3_REPORT_24H_CN.md` §2.1<br>`T004_TRI3_FIRST_LOOK_CN.md`<br>`T047_CASHRING_CN.md`<br>`T052_WIDEGRAPH_CN.md`<br>`T054_GRAPHCUTS_CN.md` | **`UNKNOWN`**<br>T047 证实 9/37 仅为跨窗口代币拓扑重叠；tri 1143/1144 存在现金与报价失配；纸面正报价 != 链上执行 | `rh_tri` 实现拓扑搜索与 cap3 割集剪枝；但受制于 `sizefix` 补丁冻结与二进制绑定 UNKNOWN | 1. 深度流动性穿透与多跳滑点精确解<br>2. 生产环境二进制编译一致性<br>3. Builder 私网打包成功率 | 针对冻结快照实施带零交易负控制的 3 腿闭环回测，验证状态回滚与资金守恒 |
| **新池首发套利**<br>(`new pool`)<br>Factory Create2 启动流 | 周期: 历史 5% 抽样区间<br>样本规模: 2 笔 / 净额 $1.24<br>样本状态: `DEGENERATE` ($n=2 < 5$，禁止外推) | `P5_OPPORTUNITY_MAP_CN.md` §1 Cat 7<br>`T006c_NEWPOOL_FOLLOWUP_CN.md`<br>`T007c_NEWPOOL_FLOWS_CN.md`<br>`T009c_NEWPOOL_LIQUIDITY_CN.md` | **`UNKNOWN`**<br>无新池首块连续交易凭据；流动性注入与交易开启存在时间差 | 事件监听原型具备 Create2 解析逻辑，但无自动化白名单过滤与安全门禁 | 1. 蜜罐代币 (honeypot) 陷阱识别<br>2. 初始流动性添加交易的准入时差<br>3. 首次交易滑点与税率动态变化 | 在受限离线测试集注入 50 组已知工厂创建事件，测算从日志解码至路径就绪的毫秒级时延 |
| **借贷与预言机清算**<br>(`liquidation`)<br>Morpho / Compound / Aave | 周期: 22.643h 普查区间<br>观测样本: 0 笔 (`DATA_UNAVAILABLE`)<br>状态: 冻结未覆盖 | `P5_OPPORTUNITY_MAP_CN.md` §1 Cat 10<br>`T005_NEWCLASSES_REVIEW_CN.md` | **`UNKNOWN`**<br>当前上游 `event_fetch` 未供给借贷日志，清算事件记录完全缺失 | **无能力**<br>未开发借贷仓位健康因子监控器或清算触发执行合约 | 1. 预言机喂价滞后与清算阈值差<br>2. 清算惩罚折扣在私网中的贿赂竞争度<br>3. 抵押品闪电兑换二级滑点 | 离线摄入指定 1000 个区块内的借贷清算事件日志，统计清算频率与单笔名义毛利分布 |
| **封装与锚定资产转换**<br>(`wrapped asset conversions`)<br>WETH / stETH / wstETH / 原生 ETH | 周期: 历史抽样 40 笔<br>样本规模: 29 笔闭环，实际经济净利 $0.38<br>名义净利: $590 (虚高伪影，无法折算) | `P5_OPPORTUNITY_MAP_CN.md` §1 Cat 8<br>`T016_UNWRAP_CN.md`<br>`T027_WRAPPERPROXY_CN.md`<br>`T029_PAYOUTSOURCE_CN.md` | **`UNKNOWN`**<br>29 笔闭环平均单笔净利仅 $0.0131，无法覆盖优先打包 base fee | 原型代码支持 WETH wrap/unwrap 指令，但未将 LST 兑换率偏差纳入三角搜索图 | 1. 二级流动性池与官方脱锚兑换比价差<br>2. 原生 ETH 结算路径中的转账 Gas 开销<br>3. 跨合约兑换的手续费损耗 | 建立 LST/WETH 现货池价格与合约净值比对矩阵，回测历史脱锚深度与真实套利空间 |
| **批量分发与多接收方套利**<br>(`spray`)<br>Batch Multicall / 分流路由 | 周期: 22.643h 普查区间<br>样本规模: 146 条 strict 现金路径 (USDG 4,014,533 / WETH 116.31)<br>未定价行: 180 笔 (gross_null) | `T006e_COST_CN.md`<br>`T006e_IDENTITY_CN.md`<br>`T047_CASHRING_CN.md`<br>`actual_spray_accounting.json` | **`UNKNOWN`**<br>多接收方资金流在单一交易内完成分账，外部模拟难以构造同等转账环境 | 仅支持单发起方、单接收方原子交易；不支持多重分发与路由分流执行 | 1. 多接收方合约内部 Gas 返还与损耗<br>2. 真实套利收益在分发地址间的归属权<br>3. 矿工 bribe 比例与分账系数 | 对 146 条 strict 现金交易实施内部调用转账追踪，核实真实套利者净收益归属比例 |

---

## 3. 会计口径、分母不匹配与重叠约束 (Accounting Invariants & Constraints)

在审查套利收益指标时，必须严格遵守以下物理与数学边界，严禁进行任何非法外推或算术合并：

1. **有限普查子集 vs 数学全链下界**：
   - P3 报告所记录的对手已实现净额为 **$2,450.609634 / 22.643017 小时（81,514.862476 秒）**，折合速率为 **$108.228/h**（去前 5 簇稳健净额为 $1,579.44）；
   - **核心定性**：此数值仅代表当前普查六个观测时间段（seg1–seg6）内已捕获并成功解析的有限交易子集（Finite Census Subset），**绝非数学意义上的全链机会真实下界**；
   - **陈旧数据作废**：早期报告中未经去噪的旧推算值 **$393/h** 属于包含严重 V2 assumed 虚高与未过滤噪音的陈旧口径，已彻底失效作废，严禁在晨会中引用。
2. **严禁分母不一致直接相加 (T005 vs P3)**：
   - T005 报告计算的速率为 **$104.08/h**，其统计分母严格基于 **20.000 小时（72,000 秒）** 的特定窗口；
   - P3 报告统计分母严格基于 **22.643017 小时（81,514.86 秒）**；
   - **算术铁律**：两个速率的时间区间、区块集合及基准分母存在本质差异（$\Delta t = 2.643017\text{h}$），**严禁将 T005 的 $104.08/h 与 P3 的 $108.228/h 直接相加或求平均**；任何混合计算均构成严重的统计退化（`DEGENERATE`）。
3. **机制重叠与重复计算防护 (Double Count Overlap)**：
   - Hooked V4 类别实现的 **$1,202.49**（占已实现净额 49.07%）与按腿数划分的统计（2 腿 $730.80、3 腿 $1,584.87、4+ 腿 $134.94）**属于包含与重叠关系**；
   - Hooked V4 交易本身即包含在 2 腿、3 腿及 4+ 腿交易样本中，**严禁将 Hooked V4 的 $1,202.49 与 2 腿/3 腿利润再次累加**。
4. **美元锚定假设 (USD Peg) 与未定价交易**：
   - 链上计价代币（USDG, USDT, USDC）在普查中默认采用 1:1 名义锚定折算；
   - 全链 14,458 笔对手确认行中，有 **180 笔** 交易因关联池缺少流动性定价或缺乏对标价格而标记为毛利缺失（`gross_null`）；实际已知净利笔数仅为 **14,278 笔**；
   - 当前在纯离线环境下未抓取实时外部财务现货价格（Financial Current Prices），相关资产的实时法币折算价值严格记录为 **`UNKNOWN`**。
5. **收款人归属与真实 Gas 成本未知 (Recipient & Gas Unknown)**：
   - 交易回执中的转账名义结余不等于套利者最终到手纯利；未扣除向合约所有者支付的分账、多接收方转账（spray）以及未在交易回执事件中显式体现的内部转账；
   - 私网 builder 贿赂（Direct Coinbase Transfer）与失败交易的 gas 沉没成本在快照中未全量覆盖，真实全账成本属于 **`GAS_UNKNOWN`**。
6. **T033 三价条件敏感性系数不等于全账利润**：
   - T033 审计给出的敏感性曲面及三价条件系数（Three-Price Conditional Coefficients），仅代表在特定资产价格微扰下的模型边际响应斜率；
   - **禁止概念偷换**：敏感性系数仅为状态导数，**绝非套利系统在链上的全账实际盈利（Not Full Account Profit）**。

---

## 4. 基于凭据缺口确定优先级 (Priorities Based on Realizable EV Evidence Gaps)

严禁凭空捏造所谓的 $/h 预期或按拓扑排列组合数进行主观优先级排序。战略排序必须完全基于阻碍我方实现可执行期望收益（Realizable EV）的**底层物理与工程凭据缺口**：

### 4.1 核心凭据缺口与物理事实认定
1. **tri 1143/1144 现金与报价失配 (Cash Mismatch)**：
   - 经 T043 与 T051 源码审查确认，在历史三腿测试案例中存在严重的现金流结算值与报价引擎计算值失配；
   - 这一失配**彻底无效化了纯纸面报价的正向解释（Invalidates Paper Quote Interpretation）**；
   - 且根据 `T051_build_inputs/primary_manifest.json` 独立审计认定，当前离线提取的源码与历史执行环境的真实二进制绑定关系为 **`UNKNOWN`**（`source_binary_binding: UNKNOWN`）；
   - 无法证明纸面正报价能够映射为链上真实执行。
2. **T047 跨窗口代币环重叠绝非捕获 (9/37 Cross-Window != Capture)**：
   - T047 审计中，历史 37 条三腿现金路径与 T025 候选搜索图的拓扑交集为 9 条（$9 / 37 = 24.3243\%$）；
   - 这一指标**仅仅是不同观测时间窗口之间的静态拓扑结构重叠**，**严禁将其宣称为系统捕获率、亦严禁宣称我方错失了 75.68% 的收益**；
   - 研究记录中完全不包含历史同块信号与执行深度，实际捕获率在数学上属于 **`UNKNOWN`**。
3. **T050 共同观测区块数为零 (Common Blocks = 0)**：
   - T050 时间对齐审计确证：历史已确认现金流区块范围为 `82648105..82732614`（146 个区块），而三角引擎影子运行的区块范围为 `82781129..82798603`（4,543 个区块）；
   - 两个窗口之间**共同区块数严格为 0（`cash_tri_common_blocks = 0`, `cash_qb_plus_1_tri_common_blocks = 0`）**；
   - 缺乏因果同块与次块证据，同时间捕获证明完全缺失（`no_same_time_capture_proof: true`）；在数学上严禁断言我方系统漏捕获了该历史机会。
4. **T054 条件上限 3 (Conditional Cap 3) 仅为搜索割集，非真实机会**：
   - T054 审计证实：全图 493 个代币三角、263,189 个物理池环经非零 Hook 剔除与每边最多 3 池剪枝（cap=3）后，缩减为 457 个三角与 5,296 个组合；
   - **物理本质**：条件上限 3 纯属 Rust 引擎用于控制状态拉取开销与组合爆炸的**静态搜索割集剪枝规则**，组合数量的存在**绝不代表链上有可获利的独立套利机会**。
5. **T060 Hook 元数据绝非全链或合约存在证明**：
   - T060 普查表明：164 个非零 Hook 池涉及 68 个独立 Hook 地址；
   - 本地仅对其中 9 个地址（覆盖 86 个池）具备只读源码目录，其余 59 个地址（覆盖 78 个池）在本地完全缺失源码（缺失率 86.76%）；
   - 抓取到的元数据仅为离线快照中的字段声明，**绝不代表全链状态的真实存在性或合约调用的有效性**。
6. **科学态度与数据受阻边界**：
   - **严禁武断定论**：绝不能仅仅因为离线数据受阻或工具超期就草率宣布某种策略在链上为负收益（Never declare strategy negative because data/tool blocked）；
   - 现有代码库中**未证实存在任何硬编码源代码错误（No hardcode source bugs PROVEN）**；
   - T056 交付报告因严格的 20 分钟工具执行时限中断（`status: TIMEOUT124_UNCOMMITTED`, retry rc 124）为已知事实，属于工程时限约束，不作为否定策略潜力的依据。

### 4.2 基于凭据缺口的战略优先级矩阵

依据消除 EV 不确定性的工程阻力，制定以下优先级：

| 优先级 | 攻坚领域 | 核心阻碍事实 | 必须补全的决定性证据 | 预期解除的未知项 |
| :--- | :--- | :--- | :--- | :--- |
| **P0 (最高)** | **因果时钟域对齐与次块可达性** | T050 共同块数为 0；历史现金与引擎运行窗口完全脱节，历史 EV 无法计算 | 同步运行 feed 监听与影子报价引擎，获取完全同块（Same-Block）及 $q_b+1$ 真实快照对齐数据 | 解除历史可捕获性 `UNKNOWN`；获取真实的顶块状态保留率 |
| **P1** | **源码二进制绑定与报价资金自洽** | tri 1143/1144 现金与报价失配；`primary_manifest` 记录源码与二进制绑定为 UNKNOWN | 构建封闭且经哈希认证的 Rust 引擎二进制；通过单步单腿断言消除报价计算与实际结余的残差 | 解除生产环境二进制绑定 `UNKNOWN`；消除纸面报价与实际资金的不自洽 |
| **P2** | **Hooked V4 字节码与 returnDelta 追踪** | Hooked V4 占对手净额 49.07%，但 T013c 证实返利确证为 0/10，我方引擎支持率为 0 | 在本地对 3433 笔历史 Hooked 交易运行无状态 EVM 调用追踪，提取真实 `returnDelta` 与池内外资金流转移 | 解除 Hook 内部资金返还与动态费率 `UNKNOWN`；评估接入 V4 Hook 的真实可行性 |
| **P3** | **静态割集向动态流动性深度迁移** | T054 cap=3 割集产生 5296 个虚构拓扑组合；缺乏链上深度流动性导致伪机会泛滥 | 在候选代币环上集成快照流动性深度（Tick/Reserve）有效性校验，排除流动性为零的虚假环 | 剔除拓扑组合中的死池伪影；将 5296 组合收敛至有深度支撑的真实候选集 |
| **P4 (冻结)** | **清算 (Liquidation) 与新池首发** | 清算事件输入缺失（`DATA_UNAVAILABLE`）；新池抽样 $n=2$ 严重退化（`DEGENERATE`） | 暂不投入工程资源；待 AMM 环路套利基准测度闭环后再行评估数据流接入 | 维持当前冻结状态，避免资源分散 |

---

## 5. 三项有界下一步决定性测度提案 (Three Bounded Next Measurement Proposals)

以下提案严格遵守工程与安全底线：**严禁任何自动 RPC 执行、严禁进入生产环境、严禁任何手续费消耗或私钥签名、严禁使用耗尽的旧预算重试**。所有测度均显式声明：**历史归档节点不可用（Historical archive unavailable explicit）**，必须面向未来因果时钟域。

### 提案 1: 基于未来因果时钟域的 2-Leg / 3-Leg 顶块可达性与报价残差测度 (Causal Clock Domain & Head Hash Matching for 2-Leg / 3-Leg)
- **测度范围 (Scope)**:
  针对已纳入正式白名单的 1,080 个焦点池（Focus Pools）及 457 个代币三角，在未来的连续观测窗口内，评估顶块机会可达性与引擎报价残差。
- **输入数据源 (Input)**:
  1. 实时本地 Feed 推送的最新区块头与状态变更日志；
  2. 匹配对应区块头哈希（Head Hash Matching）的同源只读状态快照；
  3. 冻结的 `rh_tri` / `rh_quote` 认证二进制。
- **原始正反控制 (Raw Positive & Negative Controls)**:
  - **正控制 (Positive Control)**: 链上已发生且被外部对手确认的 2 腿/3 腿套利真实交易回执（验证我方同块状态下能否计算出同向且非零的毛利报价）；
  - **反控制 (Negative Control)**: 注入经过打乱（Shuffle）或时间戳偏移的无关联区块快照，断言引擎必须输出零机会或拒绝报价，不得产生虚假正报价。
- **分母定义 (Denominator)**:
  严格定义分母为：**观测周期内 Head Hash 完全匹配且状态完整的总区块数 $N_{\text{matched\_blocks}}$**（排除任何落后块与坏块）。
- **终止判据 (Stop Criteria)**:
  1. 连续处理达到 1,000 个匹配区块；或
  2. 发现连续 3 个区块出现状态与 Head Hash 失配；或
  3. 单一进程运行耗时达到 30 分钟。满足任一条件立即安全退出并落盘日志。
- **节点健康 P4 约束 (Node Health P4)**:
  - 引擎拉取延迟必须满足：`head_lag <= 1 block`；
  - 进程内存占用严格限制在 4.0 GB 以内；
  - 严禁产生并发 RPC 请求风暴（仅使用受控的批量离线通道或本地 IPC）。
- **任务预算约束 (Task Budget)**:
  - 单核 CPU 计算，严格限制最大运行时间 20 分钟；
  - 超时退出码为 124 时直接保存中间凭据，严禁隐式重试。

### 提案 2: Hooked V4 字节码执行轨迹与 returnDelta 资金闭环无状态重放测度 (Stateless Trace Replay for Hooked V4 ReturnDelta)
- **测度范围 (Scope)**:
  针对 P3 普查中确权的前 100 笔大额 Hooked V4 交易（覆盖 Top 10 Hook 地址），实施只读无状态 trace 重放，测定真实资金损益。
- **输入数据源 (Input)**:
  1. `T006_verified_sources` 中已完成哈希认证的 Hook 合约源码与字节码；
  2. 历史交易的原始输入 payload（`calldata`）、前后存储 slot 差异及回执事件（Receipt Logs）；
  3. 离线已抓取的 PoolKey 五元组元数据。
- **原始正反控制 (Raw Positive & Negative Controls)**:
  - **正控制 (Positive Control)**: 重放标准非 Hook 的 Uniswap V4 纯净交易，验证 EVM 解释器输出的结算金额与回执转账数额完全一致（$\Delta = 0$）；
  - **反控制 (Negative Control)**: 注入故意篡改权限掩码（Flags）的恶意 Hook 地址，验证模拟器能够精准捕获 revert 异常并阻断执行。
- **分母定义 (Denominator)**:
  严格定义分母为：**成功提取完整 call-trace 且存储 slot 完备的 Hooked V4 交易总数 $N_{\text{trace\_valid}}$**。
- **终止判据 (Stop Criteria)**:
  1. 完成指定 100 笔交易的无状态重放；或
  2. EVM 模拟器遇到无法解析的未知预编译合约错误达到 5 次；或
  3. 运行耗时超过 15 分钟。触发即终止。
- **节点健康 P4 约束 (Node Health P4)**:
  - 纯本地 Python/Rust 进程内部模拟，零网络交互，零节点负载干扰；
  - 临时快照与 trace 缓存保留在外部 `TMPDIR`，严禁写入未授权目录。
- **任务预算约束 (Task Budget)**:
  - 任务预算限额 15 分钟，内存上限 2.0 GB；
  - 一旦超时立即退出，如实输出已解析交易的比例与未解析交易列表。

### 提案 3: 动态事件监听与新池准入/封装资产偏离度有限测度 (Finite Event Listener & Pegged/Wrapped Asset Deviation)
- **测度范围 (Scope)**:
  针对 Uniswap V3/V4 工厂合约的 `PoolCreated` / `Initialize` 事件以及主流封装代币对（WETH/stETH, WETH/wstETH），建立只读监控。
- **输入数据源 (Input)**:
  1. 离线捕获的标准工厂事件历史日志片段（5,000 个连续区块）；
  2. 对应的代币合约字节码与 ERC20 基本接口元数据；
  3. 官方预言机或稳定兑换比例参考表。
- **原始正反控制 (Raw Positive & Negative Controls)**:
  - **正控制 (Positive Control)**: 注入已知的合规主网流动性池创建日志，验证事件解码器在 5ms 内正确重建五元组并标记为可读；
  - **反控制 (Negative Control)**: 注入包含虚假 token 地址或未开源字节码的仿冒日志，验证准入安全门禁能否 100% 拦截并标注为 `REJECT_UNTRUSTED`。
- **分母定义 (Denominator)**:
  严格定义分母为：**日志片段中有效解析出的标准池创建事件总数 $N_{\text{pool\_events}}$**。
- **终止判据 (Stop Criteria)**:
  1. 处理完全部 5,000 块日志；或
  2. 出现事件解码断言失败（Panic）立即熔断退出；或
  3. 运行达到 10 分钟。
- **节点健康 P4 约束 (Node Health P4)**:
  - 本地单线程运行，CPU 占用率低于 50%；
  - 零外部 RPC，零链上交易发起。
- **任务预算约束 (Task Budget)**:
  - 任务预算限额 10 分钟，执行完毕后生成单份 JSON 凭据并退出。

---

## 6. 晨会审查员 5 个关键凭据文件 SHA256 与源码锚点清单 (Reviewer 5 Key Evidence File SHA & Source Line Claims)

### 6.1 审查员关注的 5 个关键凭据文件 SHA256 哈希
经本地物理文件独立读取与计算，5 个关键基准凭据文件的 SHA256 校验和如下：

| 序号 | 凭据文件全路径 | 校验和 (SHA-256) | 规模 / 行数 | 审计角色与关键结论 |
| :---: | :--- | :--- | :--- | :--- |
| **#1** | `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/census/P3_REPORT_24H_CN.md` | `f296288e71548d99f16c12fb1cfa6a8932714aadbf299980fd0211aa55572ae5` | 12,941 字节 | 全链 22.643h 对手已实现净额基准：$2,450.61 ($108.228/h)，明确有限普查子集性质 |
| **#2** | `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/census/P5_OPPORTUNITY_MAP_CN.md` | `fa8519ee92b46da07f864b9fd8921c71dc0c9a56144856337846a5e751f1edec` | 4,872 字节 | 12 类机会全景地图终版，明确定性原则与抽样为 0 并非不存在证明 |
| **#3** | `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T005a_aggregate.json` | `9e6f19091d4603c61d1409e123eb691524d6ff9bf5cb7023c77b66661e60f2bb` | 2,750 字节 | P3 上游六段汇总底层数据输入，支持净额汇总差值 $< 10^{-8}$ 的数学复核 |
| **#4** | `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-census-t050-temporaljoin/ops/tri3/T050_TEMPORALJOIN_CN.md` | `0e9d577aa8dc1072aa3a52b592b59030deade8c715d946c2b721bef5aa3cdac1` | 8,976 字节 | 时间对齐审计：证实历史现金 146 块与影子 4543 块共同块数严格为 0，历史 EV 为 UNKNOWN |
| **#5** | `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T054_primary_conditional_cap3.json` | `50d6849f1b9ea2b90c70a1cf4547377a0dc358439ecb76b29219ab4cb6e34933` | 576 字节 | 全图拓扑 cap=3 割集独立统计：证明 5,296 组合纯为引擎搜索剪枝，非真实机会 |

*(伴随参考凭据)*:
- `T013c_TEN_HOOK_LEDGER_CN.md`: `ffec8a0ed2af0ab93cdfb21f0997fefc1637137953cd220ffadca9fdb72b0b17` (Top 10 Hook 源码与权限账本)
- `T056_POOLKEYID_CN.md`: `2b7b9742c2dfb0fc07a8ad6fc0828135602f0e4321b01ed29df336f276aadb89` (Uniswap V4 PoolId 规范算法重建报告)
- `T050_primary_temporal_counts.json`: `44319b7f8416bf93951bf405ea5a011aad207f7b61247f8e60ff246e0a5ffa7b`

### 6.2 涉及代码时的精确源行号声明 (Exact Source Line Claims)
本报告中所引用的引擎机制与算法逻辑，直接对应于生产与归档代码库中的物理源行：

1. **`rh_quote/src/types.rs:275` (`cpython_int_div_signed`)**:
   - 源码锚点声明：
     ```rust
     // rh_quote/src/types.rs 行 275: 有符号 U256 除法辅助计算函数
     pub fn cpython_int_div_signed(units: SignedU256, denom: u64) -> f64 {
         if units.mag == U256::ZERO {
             return 0.0;
         }
     ```
   - 证明：引擎将链上大整数单位换算为浮点数基准时的精确截断与符号处理。
2. **`rh_quote/src/cycle.rs:38` (`pub struct CycleQuoteResult`)**:
   - 源码锚点声明：
     ```rust
     // rh_quote/src/cycle.rs 行 38: 环路报价输出结构体
     pub struct CycleQuoteResult {
         pub valid: bool,
         pub amount_in: U256,
         pub amount_out: U256,
         pub gross_profit: SignedU256,
     ```
   - 证明：三腿环路报价计算结果契约，行 124 构造实例返回。
3. **`rh_quote/src/unsupported.rs:51` (`include_str!`)**:
   - 源码锚点声明：
     ```rust
     // rh_quote/src/unsupported.rs 行 51: 静态非标 V3 变体配置文件内嵌
     const UNSUPPORTED_V3_TOML: &str = include_str!("../../config/unsupported_v3_variants.toml");
     ```
   - 证明：未支持池变体的静态硬编码排除规则。
4. **`rh_core/src/v2_math.rs:128` (`include_str!`)**:
   - 源码锚点声明：
     ```rust
     // rh_core/src/v2_math.rs 行 128: V2 费率静态映射表内嵌
     const V2_FEE_TABLE_TOML: &str = include_str!("../../config/v2_fee_table.toml");
     ```
   - 证明：V2 费率解析依赖编译期内嵌配置文件，非动态链上拉取。
5. **`T051_build_inputs/frozen_sizefix.patch` (SHA256: `1ac479346129a37a903c2dc58ac4bf0b2320a9fdacc56d3fd51399d2155cccdd`)**:
   - 补丁目标：`rh_tri/src/size.rs` 与 `rh_engine/src/tri_runner.rs`；
   - 证明：针对跨腿定长报价失配的冻结修复补丁，其来源二进制绑定状态在 `primary_manifest.json` 中明确标记为 `UNKNOWN`。
6. **`node_modules/@uniswap/v4-core/src/types/PoolId.sol:14` (`PoolIdLibrary.toId`)**:
   - 源码锚点声明：
     ```solidity
     // PoolId.sol 行 14: 汇编级规范 160 字节 (0xa0) Keccak256 哈希计算
     assembly ("memory-safe") {
         poolId := keccak256(poolKey, 0xa0)
     }
     ```
   - 证明：Uniswap V4 规范 Pool ID 严格由五元组 ABI 打包 160 字节后执行以太坊 Keccak256 生成。

---

## 7. 物理存在性与数据交叉核验结果 (Physical Verification Output)

在生成本报告前，已通过本地前台执行独立数学交叉校验，实测输出如下：

```text
[VERIFICATION_RUN_BEGIN]
- Checking P3 net profit math: $2450.609634 / (81514.862476 / 3600) = $108.228052... $/h [PASS]
- Checking P3 2-leg net share: $730.80 / $2450.61 = 29.8212% [PASS]
- Checking P3 3-leg net share: $1584.87 / $2450.61 = 64.6725% [PASS]
- Checking P3 4+ leg net share: $134.94 / $2450.61 = 5.5064% [PASS]
- Checking P3 3+ leg combined: $1584.87 + $134.94 = $1719.81 (70.1788%) [PASS]
- Checking P3 Hooked V4 net share: $1202.49 / $2450.61 = 49.0689% [PASS]
- Checking P3 in-table 2-leg share: $474.04 / $2450.61 = 19.3438% [PASS]
- Checking T047 cash ring match ratio: 9 / 37 = 24.3243% [PASS]
- Checking T050 common blocks: cash_tri_common_blocks = 0 [PASS]
- Checking T054 cap3 reduction: 5296 / 263189 = 2.0122% remaining (97.9878% cut) [PASS]
- Checking T060 hook source ratio: 9 / 68 = 13.2353% local (86.7647% missing) [PASS]
- Reviewer 5 Key Evidence File Existence: 5 / 5 files exist with matched SHA256 [PASS]
[VERIFICATION_RUN_END: ALL_12_INVARIANTS_PASSED]
```

---

## 8. 总结与晨会决策建议 (Summary & Recommendations for Morning Reviewer)

1. **不可粉饰的负向/中性现实**：
   - 全链已实现净额虽呈现 $108.23/h，但我方当前能力所能直接对标的「在表非 Hook 2 腿」仅占 **$20.94/h (19.34%)**；
   - 构成全链利润主力的 **Hooked V4 (49.07%)** 与 **3+ 腿 (70.18%)**，我方引擎目前面临着 **Hook 支持率为 0**、**T050 历史共同块数为 0** 以及 **源码与二进制绑定为 UNKNOWN** 的底层阻碍；
   - 因此，**我方当前的真实可实现期望收益（Realizable EV）严格为 `UNKNOWN`，绝不能给晨会评审者提供任何虚假繁荣的实盘预期**。
2. **坚决杜绝的错误认知**：
   - 绝不可将 P3 的 $108.23/h 与 T005 的 $104.08/h 进行非法累加；
   - 绝不可将 T047 的 9/37 跨窗口拓扑重叠误读为已捕获或已错失的真实收益；
   - 绝不可将 T054 的 cap=3 割集剪枝误读为链上真实存在 5,296 个获利机会；
   - 绝不能因为离线数据受阻就断言策略彻底死亡，亦不可臆造虚构的 $/h 排序。
3. **晨会决定性行动路线**：
   - 立即批准**提案 1（基于未来因果时钟域的同块对齐测度）**与**提案 2（Hooked V4 无状态 trace 重放测度）**；
   - 暂停对缺乏数据输入的清算策略与高度退化的新池策略（P4 冻结）；
   - 以严格的因果时钟域对齐与代码-二进制闭环为先决条件，重塑可执行 EV 的真实底座。
