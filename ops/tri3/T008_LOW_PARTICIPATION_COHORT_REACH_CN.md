# T-008h 离线低参与度队列我方可达性独立审计报告 (T008 Low-Participation Cohort Reach Audit)

> **审计执行规范与元数据**
> - **执行模式**：前台独占执行（Foreground Only, Unattended），单次重试预算内闭环完成。
> - **执行角色**：`worker`（由一级主代理 Primary 独立复核并重估数值判据，严禁主观粉饰）。
> - **核心准则**：
>   1. **结论由判据变量驱动**：所有判定与结论句均由客观判据与阈值变量动态拼装，数据翻转则结论翻转；明确接受负向结论（Negative Findings 是可接受且预期的结果）。
>   2. **拒绝形容词替代计算**：所有评估严格基于数值计算与显式差值（Delta）；无法折算处显式阐明「无法折算，原因是 X」。
>   3. **退化判据严格排除**：分母接近零或单段样本小（$n < 5$）显式标注 `DEGENERATE` 并从总判中隔离，不得混入总裁决。
>   4. **静态清单不等于动态可达**：地址在监控目录不等于 full executable（默认 `UNKNOWN`）；未知工厂仅标记 `SOURCE_IDENTITY_UNVERIFIED` 而非 `NOT_EXECUTABLE`（T018 已有自定义工厂正向模拟成交）。
>   5. **历史捕获价值认知**：排名基于对手方历史已收割规模（captured value），绝非我方未收割市场（myEV）或剩余美元；严禁跨嵌套 Cohort 累加。

---

## 1. 证据输入清单与 SHA256 校验 (Evidence Manifest)

所有输入数据源均基于已归档的真实只读证据与源码检出，不依赖任何网络 RPC 或未到输入：

| 输入证据文件 | 物理状态 | 原始 SHA256 哈希 | 审计作用与分母范围 |
| :--- | :--- | :--- | :--- |
| `T005_basis.jsonl` | **PRESENT** | `2d51e3f6ace4e414740d8805e066c64b7adcaa64a94b8ec0af9c03ab38dbd3b1` | 历史真实对手交易基线（全量流式扫描 12,403 笔） |
| `primary_independent_cohorts.json` | **PRESENT** | `9d9049a675a14f5e51f5df2f05deafcd207c82b63be947b2734fc8b3f1ca22a8` | Primary 独立队列定义（5,463 路线组，13/24/178 队列） |
| `T008_diagnostic_cohorts.json` | **PRESENT** | `23e37e7d8a324f94ae8d964b8f617d1215db1ae9c30fc4a4c321d1feccd64cc3` | 诊断队列路线详情（含时段分布与退化标记） |
| `T008_primary_seed_static_inventory.json` | **PRESENT** | `d4403f7ceb32cca044b75723395807deaab56a7083e058e770f7f922346a633c` | 种子池静态清单字节级对照基准 |
| `baseline_watchlist.json` | **PRESENT** | `83d328569691e28a01cb691333fb8534e8fcb17a939bf344cd2850e8e8125ea3` | T007b 基线监控池元数据（3,023 池） |
| `extended_watchlist.json` | **PRESENT** | `0c467af3dfb756fd23e5faec2bc82938482d14f7d78ff9345342ea6a7b5d98da` | T007b 扩展监控池元数据（3,101 池） |
| `pool_whitelist.json` | **PRESENT** | `73ac9f5ce3550e8bd3a6d0a7b65bd99bdb037211dd53d99298c35c59db9d0308` | T007b 白名单准入池清单（3,674 池） |
| `tax_cache.json` | **PRESENT** | `69007d951fdd32e78a586a71867679391f0b3932232f047d1b33a968a0f9fafc` | 链上转账税率探测缓存（1,524 条记录） |
| `plan_config.json` | **PRESENT** | `bde4fd80e964a9c048f02768b24af46d63fb7a036fdea0dadeda9df09551f6ba` | 实盘执行门禁参数配置 |
| `9c Rust Source (git)` | **PRESENT** | `9c6884f0f1c923ffa84c197da8913b9856125939` | 节点核心源码只读快照 |

---

## 2. 全量低参与度队列（Low Observed From Cohorts）可达性全貌概览

本次普查基于完整的低参与度队列（`observed_from <= 1 / 2 / 5` 且 `tx >= 5`）展开，涵盖全部 13 / 24 / 178 条路线，而非仅局限于历史旧 7 个种子路线：

### 2.1 队列宏观数据对照表

| 诊断队列 | 入选条件 | 路线数 | 交易总数 | 队列已知对手净收益 (USD) | 未知收益交易笔数 | 2腿空间套利路线数 | 3+腿三角/多跳路线数 | 全时段退化路线数 ($n<5$) | 全时段退化率 | 剔除各自最大4h时段后留存 (USD) | 留存率 |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **Cohort 1** | $\text{from}\le 1, \text{tx}\ge 5$ | **13** | **92** | **21.3110** | **0** | 4 (30.77%) | 9 (69.23%) | 8 | **61.54%** | **8.2029** | **38.49%** |
| **Cohort 2** | $\text{from}\le 2, \text{tx}\ge 5$ | **24** | **203** | **21.8464** | **46** | 9 (37.50%) | 15 (62.50%) | 14 | **58.33%** | **8.2720** | **37.86%** |
| **Cohort 5** | $\text{from}\le 5, \text{tx}\ge 5$ | **178** | **1,244** | **86.8880** | **56** | 90 (50.56%) | 88 (49.44%) | 119 | **66.85%** | **16.6592** | **19.17%** |

#### 2.2 核心第一性原理审视与数据边界

1. **子集嵌套关系（Strict Nesting）**：
   - 数据完全严格满足：$\text{Cohort 1} \subset \text{Cohort 2} \subset \text{Cohort 5}$。
   - **严禁将三档数据直接求和**（如 $13+24+178=215$ 是严重的重复计算错误）；三者为嵌套扩展关系。
2. **外部调用者别名与非独立竞争者（Caller Aliases Hazard）**：
   - `observed_from` 仅代表链上交易的发起 EOA 或代理合约地址。在自动化 MEV 领域，同一实体常使用批量钱包、轮换 EOA 或私有转发器发起交易。
   - 观测到 1 个或少于 5 个调用者不证明为独立竞争者，别名可能归属同一实体，离线数据无法排查此可能性。
3. **收益留存与低样本段观测限制（Retention Delta & Low-n Evidence Limitation）**：
   - 在 Cohort 5 中，178 条路线在扣除各自收益最大的单一 4h 时段后，已知净利自 86.8880 USD 降至 16.6592 USD（数值差值为 **-70.2288 USD**），留存率为 **19.17%**。
   - 119/178 条路线（占比 66.85%）在全部 5 个时段中单段交易次数 $n$ 均小于 5（标记 `DEGENERATE`）。
   - **事实说明**：此现象属于低样本观测带来的离线证据限制（evidence limitation），退化段已从总判中隔离，不作经验主义定性推断。

---

## 3. 路线结构分类与 9c 源码适配器谓词能力审计

### 3.1 9c 源码真实查核凭据（Source Spans & Commits）

经对 9c 源码仓库只读快照（Commit `9c6884f0f1c923ffa84c197da8913b9856125939`）查核，核心谓词硬约束如下：

| 源码模块与文件 | 精确行跨度 (Span) | 规则与谓词内容 | 审计影响 |
| :--- | :--- | :--- | :--- |
| `rh_plan/src/plan.rs` | lines 170-175 | `PlanRejectCode::PlanNotTwoLegLoop`：要求 exactly two legs。 | 现行执行器为 2-leg 空间套利；88 条多池路线存在全列池集复刻的结构缺口。 |
| `rh_plan/src/plan.rs` | lines 302-337 | `tokenBase transfer-tax gate (require_base_tax_clear=true)`。 | **仅对 tokenBase 门控**，绝不要求两池两代币全部 clear。 |
| `rh_plan/src/tax.rs` | lines 1-35 | `classify_base_tax`：要求有限数，`nonzero |= number.abs() > 0.0`。 | 负 deficit（含 refund）按源码判定为 Nonzero；缺新鲜度判定为 Unknown。 |
| `tools/live/tax_gate.py` | lines 90-111 | `check_base_token_tax`：逐腿校验 token_base，非零 deficit 报 NONZERO。 | 严格对齐 9c 实盘门禁。 |
| `tools/shadow/quote.py` | lines 275-288 | `_recipient_kind_and_addr_for_leg`：解析 V4_POOLMANAGER 等。 | V4 单例路由，V3/V2 采用池地址。 |
| `tools/shadow/pool_watchlist.py` | line 35 | `V4_POOL_MANAGER_ADDRESS = "0x8366a39cc670b4001a1121b8f6a443a643e40951"`。 | 官方 PoolManager 物理地址常量。 |

### 3.2 路线分类、结构缺口与 pairclosure 核验

1. **>2 stored pools 仅为列表投影（Structural Gap vs Not Executable）**：
   - 在 Cohort 5 中，88 条路线（占比 49.44%）在历史交易记录中涉及 3 个或更多池（如 Top 4 候选组均为 3 池）。
   - **事实准则**：存储的池序列仅为涉及池列表的静态投影，不认证链上实际走完完整 3+legs 三角；9c 现行两腿 ABI 是确定的，这 88 条路线属于**若要完整复刻全列池集的结构覆盖缺口（STRUCTURAL_GAP_MULTI_POOL_INVENTORY）**，不能断言为“全部源码级不可执行/需要完整重构”。
2. **两池两代币必须 metadata 实际 pairclosure 闭合才判定 FORMAT_MATCH**：
   - 仅仅池数与代币数等于 2 不代表格式匹配。
   - 必须进一步核验两池在 metadata 中登记的 `{token0, token1}` 集合是否完全相同且等于路线的两个代币。
   - 只有实际 pairclosure 闭合且包含报价代币、无缺失元数据时，才判定为 `NORMALIZED_FORMAT_MATCH`。
3. **逐池元数据与工厂核验**：
   - 226 个独立物理池中，**61 个池在当前快照中缺失元数据**（占比 26.99%）。快照缺失属于当前离线数据不完备性，后续链上能否补齐未知，**不作为永久路线负判**。
   - 源码身份默认 `SOURCE_IDENTITY_UNVERIFIED`（在监控目录不等于 bytecode proof；缺 factory/未知 venue 必须 UNVERIFIED）。
   - 未知工厂池仅标 `SOURCE_IDENTITY_UNVERIFIED`，**严禁标记为 NOT_EXECUTABLE**（T018 已有自定义工厂正向成交模拟）。
4. **税门控：tokenBase 方向未知时不确认 BARRIER**：
   - 9c 源码仅门控 `tokenBase`。在离线普查中，由于缺失链上 Calldata/内联 Trace 重放凭证，实际买卖方向未知（哪条腿进出、哪条腿为 base 未定）。
   - 因此税门控状态判定为 `UNKNOWN`（`TAX_GATE_UNKNOWN_DIRECTION_UNPROVED`），**绝不确认 BARRIER**（不将税率问题作为已确认的源码硬障碍）。
   - 所谓 full executable 严格默认为 `UNKNOWN`。

---

## 4. Top 20 候选组优先级明细表 (Prioritized Candidates Table)

按历史基准窗口对手方已收割规模（`known_net_usd`）严格降序排列（每条路线扣除各自最大 4h 时段；孤立 $n<5$ 退化段）：

| 排名 | 路线 ID 缩略 | 结构类型 | 历史捕获价值 (USD) | 单位时间捕获 (USD/h) | 扣除各自最大4h段留存 (USD) | 交易笔数 | 未知净利笔数 | 调用者 n | 退化状态 ($n<5$) | 规范格式匹配 | 源码级谓词阻碍 (Confirmed Barriers) | 未认证工厂 | 全路径可达裁决 (Full Executable) |
| :---: | :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :--- | :---: | :---: |
| **1** | `0xc3fc...->0x00d2...->0xaae0...` | 3+legs (3池) | **13.7641** | 0.6882 | 5.5529 | 13 | 0 | 1 | 正常 | 否 | `BARRIER_ADAPTER_UNSUPPORTED_3PLUS_LEGS`, `METADATA_MISSING` | 0 | **UNKNOWN** |
| **2** | `0xec63...->0xa2ee...->0x4896...` | 3+legs (3池) | **6.0629** | 0.3031 | 2.1385 | 13 | 0 | 1 | 正常 | 否 | `BARRIER_ADAPTER_UNSUPPORTED_3PLUS_LEGS`, `METADATA_MISSING` | 0 | **UNKNOWN** |
| **3** | `0x2410...->0x8a90...->0x62a1...` | 3+legs (3池) | **5.5193** | 0.2760 | 0.0707 | 5 | 0 | 4 | 正常 | 否 | `BARRIER_ADAPTER_UNSUPPORTED_3PLUS_LEGS`, `METADATA_MISSING` | 0 | **UNKNOWN** |
| **4** | `0x3b0c...->0x315a...->0x1a70...` | 3+legs (3池) | **4.7422** | 0.2371 | 0.1104 | 5 | 0 | 5 | 正常 | 否 | `BARRIER_ADAPTER_UNSUPPORTED_3PLUS_LEGS`, `METADATA_MISSING` | 0 | **UNKNOWN** |
| **5** | `0x2410...->0x8132...` | 2legs (2池) | **4.3699** | 0.2185 | 0.0227 | 5 | 0 | 5 | 正常 | **是** | 无确认阻碍（税门控方向待定 UNKNOWN） | 1 | **UNKNOWN** |
| **6** | `0x39a2...->0x231e...->0x1945...` | 3+legs (3池) | **4.2649** | 0.2132 | 0.1753 | 6 | 0 | 4 | 正常 | 否 | `BARRIER_ADAPTER_UNSUPPORTED_3PLUS_LEGS`, `METADATA_MISSING` | 0 | **UNKNOWN** |
| **7** | `0x2180...->0xe2c1...` | 2legs (2池) | **3.8762** | 0.1938 | -0.0104 | 6 | 0 | 5 | 正常 | **是** | 无确认阻碍（税门控方向待定 UNKNOWN） | 0 | **UNKNOWN** |
| **8** | `0x2410...->0x59de...->0x501a...` | 3+legs (3池) | **3.6663** | 0.1833 | 1.7505 | 5 | 0 | 5 | 正常 | 否 | `BARRIER_ADAPTER_UNSUPPORTED_3PLUS_LEGS`, `METADATA_MISSING` | 0 | **UNKNOWN** |
| **9** | `0x2410...->0x4652...->0x92f0...` | 3+legs (3池) | **2.6823** | 0.1341 | 0.0000 | 5 | 0 | 5 | **DEGEN** | 否 | `BARRIER_ADAPTER_UNSUPPORTED_3PLUS_LEGS`, `METADATA_MISSING` | 0 | **UNKNOWN** |
| **10** | `0x2410...->0x43fe...->0x3b0c...` | 3+legs (3池) | **2.2420** | 0.1121 | 0.0000 | 5 | 0 | 5 | **DEGEN** | 否 | `BARRIER_ADAPTER_UNSUPPORTED_3PLUS_LEGS`, `METADATA_MISSING` | 0 | **UNKNOWN** |
| **11** | `0x592e...->0x0ade...->0x59de...` | 3+legs (3池) | **2.0917** | 0.1046 | 0.8109 | 8 | 0 | 5 | **DEGEN** | 否 | `BARRIER_ADAPTER_UNSUPPORTED_3PLUS_LEGS`, `METADATA_MISSING` | 0 | **UNKNOWN** |
| **12** | `0x52e6...->0xe2c1...->0x4652...` | 3+legs (3池) | **1.8265** | 0.0913 | 0.2000 | 5 | 0 | 5 | **DEGEN** | 否 | `BARRIER_ADAPTER_UNSUPPORTED_3PLUS_LEGS` | 0 | **UNKNOWN** |
| **13** | `0x2410...->0x4327...->0x367f...` | 3+legs (3池) | **1.3315** | 0.0666 | 0.0000 | 5 | 0 | 4 | 正常 | 否 | `BARRIER_ADAPTER_UNSUPPORTED_3PLUS_LEGS`, `METADATA_MISSING` | 0 | **UNKNOWN** |
| **14** | `0x8674...->0x05e1...` | 2legs (2池) | **1.3150** | 0.0657 | 0.0000 | 5 | 0 | 4 | 正常 | 否 | `BARRIER_METADATA_MISSING:0x8674...` | 1 | **UNKNOWN** |
| **15** | `0x9be7...->0x8d26...->0x4052...` | 3+legs (3池) | **1.2517** | 0.0626 | 0.0000 | 5 | 0 | 5 | 正常 | 否 | `BARRIER_ADAPTER_UNSUPPORTED_3PLUS_LEGS`, `METADATA_MISSING` | 1 | **UNKNOWN** |
| **16** | `0x5480...->0xc5cf...` | 2legs (2池) | **1.2116** | 0.0606 | 0.0542 | 5 | 0 | 5 | **DEGEN** | 否 | `BARRIER_POOL_NOT_WHITELISTED:0x5480...` | 2 | **UNKNOWN** |
| **17** | `0xe9f0...->0x6d56...` | 2legs (2池) | **1.1846** | 0.0592 | 0.5719 | 5 | 0 | 5 | **DEGEN** | 否 | `BARRIER_METADATA_MISSING:0xe9f0...` | 0 | **UNKNOWN** |
| **18** | `0xec63...->0x590e...` | 2legs (2池) | **1.1112** | 0.0556 | 0.2463 | 59 | 0 | 5 | 正常 | 否 | `BARRIER_METADATA_MISSING:0x590e...` | 1 | **UNKNOWN** |
| **19** | `0x293d...->0x43fe...->0x2410...` | 3+legs (3池) | **1.1003** | 0.0550 | 0.0000 | 5 | 0 | 5 | 正常 | 否 | `BARRIER_ADAPTER_UNSUPPORTED_3PLUS_LEGS`, `METADATA_MISSING` | 0 | **UNKNOWN** |
| **20** | `0xfae6...->0x7a35...` | 2legs (2池) | **0.8511** | 0.0426 | 0.4291 | 5 | 0 | 5 | **DEGEN** | **是** | 无确认阻碍（税门控方向待定 UNKNOWN） | 2 | **UNKNOWN** |

---

## 5. 六大反例与数据保全审计 (Counterexamples Audit)

依据第一性原理，本普查显式审计并保全六大核心反例，拒绝任何经验主义假设：

### 5.1 反例 1：未知工厂模拟为正反例 (Unknown Factory Simulation Not Negative)
- **事实依据**：在 T018 原始填单模拟记录中，Candidate Seq 4/5/6/7 虽采用自定义 V3 工厂（`0x5481864ddd...` 与 `0xaa5865dc...`），但模拟执行状态均为成功（`ArbExecuted`）。
- **反例意义**：**未知工厂不等于无法执行（Not Negative / Not Reverted）**。
- **判据处理**：对自定义或未知工厂池仅标记为 `SOURCE_IDENTITY_UNVERIFIED`，**严禁武断判定为 NOT_EXECUTABLE**。

### 5.2 反例 2：被排除 Hook 源码谓词反例 (Excluded Hook Source Predicate)
- **事实依据**：9c `rh_plan/src/plan.rs:252` 明确约束 `allow_hooked_v4 == false` 时拒绝任何非零 Hook 地址。在 Cohort 5 中共识别出 5 个带 Hook 的物理池（如 `0x06a889...`, `0xf4f48b...`）。
- **反例意义**：**不能脱离当前引擎参数去凭空猜测 Hook 分类的潜在利润**。在未开启 Hook 支持的前提下，所有带 Hook 池在源码层均被硬性拦截（`BARRIER_HOOKED_V4_RESTRICTED`）。

### 5.3 反例 3：三池多跳非两腿空间套利反例 (3-Pool Group Not 2-Leg)
- **事实依据**：在 Cohort 5 中，88 条路线（占比 49.44%）及历史捕获净利前 4 名全部涉及 3 个或更多池。
- **反例意义**：多池存储记录仅为列表投影，不证明链上实际完成三角执行；但若要完整复刻该全列池集，现行 2-leg 适配器存在结构覆盖缺口（`BARRIER_ADAPTER_UNSUPPORTED_3PLUS_LEGS`）。

### 5.4 反例 4：零重复路线哈希反例 (Zero Duplicate Route Hash)
- **事实依据**：读取的 12,403 笔基准交易在按精确有序元组 `(pools, tokens, direction=UNKNOWN)` 分组后，哈希分配严格一一对应，哈希冲突数为 **0**。
- **反例意义**：彻底纠正传统按池（Per-Pool）累加导致的重复记账偏差（曾虚增 3,645.9736 USD / 175.15% 净利）。

### 5.5 反例 5：未知收益不补零反例 (Unknown Net Transactions Not Zero-Filled)
- **事实依据**：历史基准交易中共有 149 笔交易 `net_usd` 为 `null`（Cohort 1 有 0 笔，Cohort 2 有 46 笔，Cohort 5 有 56 笔）。
- **反例意义**：**未知收益严禁填零或使用默认 18 位精度猜测**。填零会导致虚假收缩或掩盖偿付风险；所有统计中显式单列 `unknown_net_count` 并剔除出已知收益求和。

### 5.6 反例 6：快照元数据缺失反例 (Metadata Missing in Snapshot)
- **事实依据**：226 个池中有 **61 个池在当前快照中缺失元数据**（代码动态核验统计严格为 61）。
- **反例意义**：快照元数据缺失反映当前离线数据的不完备性，未知链上后续探测能否补齐，**不作为永久路线负判**；在当前快照下 order_adapter 暂时无法提取储备量或价格。

---

## 6. 动态裁决总结与一级主代理复核提示

1. **动态变量组装裁决**：
   - 经审计全部 178 条队列路线：90 条为两腿空间套利路线，88 条为多池存储投影（若复刻全池集存在 2 腿适配器结构覆盖缺口）。
   - 76 条路线包含至少一个当前快照元数据缺失池。
   - 全时段单段交易样本不足（$n<5$）的退化路线为 119/178 条（占比 66.85%），仅反映离线样本观测在低频交易上的证据限制。
   - 扣除各自最大 4h 段后收益留存率为 19.17%（留存 16.6592 USD，差值 -70.2288 USD）。
   - 所有候选路线的最终可达性判定默认为 `UNKNOWN`，严禁在缺少链上 Calldata/内联 Trace 重放凭据的情况下断言实盘利润。
2. **负向结论确认（Negative Findings Accepted）**：
   - 本次审计揭示所谓低参与度路线不仅存在高退化比例（66.85% 路线 $n<5$）、单段峰值剔除后留存不足 20%，而且半数属于 2-leg 适配器存在结构覆盖缺口的多池路线。
   - 这一负向评估结果受客观数据支持，为工程决策提供了坚实的事实护栏。
3. **交付物哈希与 worker 署名**：
   - 本工件及配套工件 `worker_delivery.json`、`T008_counterexamples.json`、`input_sha256_manifest.json`、`t008_low_participation_cohort_reach_analysis.json` 已全部生成在 `OUT_DIR`，署名均为 `worker`。
   - 最终数值裁决供一级主代理（Primary）独立复核裁决。

*(报告结束 - STOPwrites)*

