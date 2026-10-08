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

### 2.2 核心第一性原理审视与数据边界

1. **子集嵌套关系（Strict Nesting）**：
   - 数据完全严格满足：$\text{Cohort 1} \subset \text{Cohort 2} \subset \text{Cohort 5}$。
   - **严禁将三档数据直接求和**（如 $13+24+178=215$ 是严重的重复计算错误）；三者为嵌套扩展关系。
2. **外部调用者别名与非独立竞争者（Caller Aliases Hazard）**：
   - `observed_from` 仅代表链上交易的发起 EOA 或代理合约地址。在自动化 MEV 领域，同一实体常使用批量钱包、轮换 EOA 或私有转发器发起交易。
   - 观测到 1 个或少于 5 个调用者**绝不能等同于只有极少独立竞争者**，别名归属同一实体的概率极高。
3. **收益留存率断崖式暴跌（Impulse Spike vs Steady Recurrence）**：
   - 在 Cohort 5 中，178 条路线在扣除各自收益最大的单一 4h 时段后，已知净利自 86.8880 USD 暴跌至 16.6592 USD，留存率仅为 **19.17%**（暴跌 70.2288 USD）。
   - 超过 66.85%（119/178）的路线在全部 5 个时段中单段交易次数 $n$ 均小于 5（属于统计退化样本 `DEGENERATE`）。
   - **事实**：收益高度依赖于偶然的单簇脉冲爆发，并不具备跨时段持续复现特征。

---

## 3. 路线结构分类与 9c 源码适配器谓词能力审计

### 3.1 9c 源码执行器对 3+ 腿路线的绝对硬限制

根据 9c 源码 `rh_engine/src/order_adapter.rs:275-285`、`rh_engine/src/order_adapter.rs:390` 以及 `rh_plan/src/plan.rs:170-175`：
```rust
// 9c rh_plan/src/plan.rs:170-174
if leg_a.is_empty() || leg_b.is_empty() {
    return Err(PlanRefusal {
        code: PlanRejectCode::PlanNotTwoLegLoop,
        detail: "both legA and legB must be non-empty (exactly two legs)".to_string(),
    });
}
```
- **架构事实**：9c 现行实盘执行器 `ArbExecutor` 严格基于**两腿空间套利（2-leg spatial arbitrage loop）**构建，即 `leg_a` 与 `leg_b` 交换同一代币对。
- **审计发现**：
  - 在 Cohort 5 的 178 条路线中，多达 **88 条路线（占比 49.44%）属于 3+ 腿多跳或三角套利（79 条 3 池三角，9 条 4 池多跳）**。
  - 在历史捕获价值最高的 Top 4 候选路线中，**100% 全部为 3 池三角套利**（如 Rank 1 净利 13.7641 USD，3 池；Rank 2 净利 6.0629 USD，3 池）。
  - **谓词阻碍结论**：这 88 条路线直接触发 9c 源码确认谓词障碍 `BARRIER_ADAPTER_UNSUPPORTED_3PLUS_LEGS`（对应 `PlanRejectCode::PlanNotTwoLegLoop`）。在未重构多腿三角执行引擎前，**源码级不可执行**。

### 3.2 逐池元数据、工厂与 Hook 谓词审计

对 178 条路线所涉及的全部 **226 个独立物理池**进行逐池元数据与配置门禁匹配：
1. **元数据缺失池**：226 个池中有 **61 个池在基线与扩展监控清单中完全缺失**（占比 26.99%）。在 Cohort 5 中导致 **76 条路线**因包含缺失元数据池而遭遇阻碍 `BARRIER_POOL_METADATA_MISSING`，适配器无法提取储备量或价格。
2. **Hook 谓词阻碍**：
   - 9c `plan_config.json` 明确配置 `"allow_hooked_v4": false`。
   - `rh_plan/src/plan.rs:252` 明确判定：`if info.hooks != ZERO_ADDRESS && !cfg.allow_hooked_v4 { return Err(PlanRejectCode::PlanPoolTypeHookedV4); }`。
   - 在候选池中实测发现 **5 个带 Hook 的 V4 池**（如 Hook `0x06a889870...`、`0xf4f48bf...` 等），在当前配置下严格触发阻断 `BARRIER_HOOKED_V4_RESTRICTED`。
3. **未认证工厂处理（遵循第一性原理准则）**：
   - 候选池中包含大量自定义 V3 工厂（如 `0x5481864d...`, `0xaa5865dc...`, `0x16494a80...`）。
   - **核心准则修正**：因 T018 填单模拟中 candidate seq 4/5/6/7 等自定义工厂已有正收益成交模拟记录（ArbExecuted），因此**严禁将未知工厂直接判定为 NOT_EXECUTABLE**；统一定义为 `SOURCE_IDENTITY_UNVERIFIED`，与确认的源码谓词阻碍隔离。
4. **方向证明缺失与默认 UNKNOWN**：
   - basis 数据提供的池序与代币序仅为历史记录投影，无链上内联追踪（internal trace）与 Calldata 认证，方向为 `DIRECTION_UNKNOWN`。
   - **所谓 full executable 默认 UNKNOWN**，本审计绝不做实盘全路径利润断言。

---

## 4. Top 20 候选组优先级明细表 (Prioritized Candidates Table)

按历史基准窗口对手方已收割规模（`known_net_usd`）严格降序排列（绝非我方 EV 或未收割美元；每条路线扣除各自最大 4h 时段；孤立 $n<5$ 退化段）：

| 排名 | 路线 ID 缩略 | 结构类型 | 历史捕获价值 (USD) | 单位时间捕获 (USD/h) | 扣除各自最大4h段留存 (USD) | 交易笔数 | 未知净利笔数 | 调用者 n | 退化状态 ($n<5$) | 规范格式匹配 | 源码级谓词阻碍 (Confirmed Barriers) | 未认证工厂 | 全路径可达裁决 (Full Executable) |
| :---: | :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :--- | :---: | :---: |
| **1** | `0xc3fc...->0x00d2...->0xaae0...` | 3+legs (3池) | **13.7641** | 0.6882 | 5.5529 | 13 | 0 | 1 | 正常 | 否 | `BARRIER_ADAPTER_UNSUPPORTED_3PLUS_LEGS`, `METADATA_MISSING` | 0 | **UNKNOWN** |
| **2** | `0xec63...->0xa2ee...->0x4896...` | 3+legs (3池) | **6.0629** | 0.3031 | 2.1385 | 13 | 0 | 1 | 正常 | 否 | `BARRIER_ADAPTER_UNSUPPORTED_3PLUS_LEGS`, `METADATA_MISSING` | 0 | **UNKNOWN** |
| **3** | `0x2410...->0x8a90...->0x62a1...` | 3+legs (3池) | **5.5193** | 0.2760 | 0.0707 | 5 | 0 | 4 | 正常 | 否 | `BARRIER_ADAPTER_UNSUPPORTED_3PLUS_LEGS`, `METADATA_MISSING` | 0 | **UNKNOWN** |
| **4** | `0x3b0c...->0x315a...->0x1a70...` | 3+legs (3池) | **4.7422** | 0.2371 | 0.1104 | 5 | 0 | 5 | 正常 | 否 | `BARRIER_ADAPTER_UNSUPPORTED_3PLUS_LEGS`, `METADATA_MISSING` | 0 | **UNKNOWN** |
| **5** | `0x2410...->0x8132...` | 2legs (2池) | **4.3699** | 0.2185 | 0.0227 | 5 | 0 | 5 | 正常 | **是** | `BARRIER_TAX_NOT_KNOWN_CLEAR` | 1 | **UNKNOWN** |
| **6** | `0x39a2...->0x231e...->0x1945...` | 3+legs (3池) | **4.2649** | 0.2132 | 0.1753 | 6 | 0 | 4 | 正常 | 否 | `BARRIER_ADAPTER_UNSUPPORTED_3PLUS_LEGS`, `METADATA_MISSING` | 0 | **UNKNOWN** |
| **7** | `0x2180...->0xe2c1...` | 2legs (2池) | **3.8762** | 0.1938 | -0.0104 | 6 | 0 | 5 | 正常 | **是** | `BARRIER_TAX_NOT_KNOWN_CLEAR` | 0 | **UNKNOWN** |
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
| **20** | `0xfae6...->0x7a35...` | 2legs (2池) | **0.8511** | 0.0426 | 0.4291 | 5 | 0 | 5 | **DEGEN** | **是** | `BARRIER_TAX_NOT_KNOWN_CLEAR` | 2 | **UNKNOWN** |

---

## 5. 六大反例与数据保全审计 (Counterexamples Audit)

依据第一性原理，本普查显式审计并保全六大核心反例，拒绝任何经验主义假设：

### 5.1 反例 1：未知工厂模拟为正反例 (Unknown Factory Simulation Not Negative)
- **事实依据**：在 T018 原始填单模拟记录 `fillsim.jsonl` 中，Candidate Seq 4/5/6/7 虽采用自定义 V3 工厂（`0x5481864ddd...` 与 `0xaa5865dc...`），但模拟执行状态均为成功（`ArbExecuted`）。
- **反例意义**：**未知工厂不等于无法执行（Not Negative / Not Reverted）**。
- **判据处理**：在本次审计中，对自定义或未知工厂池仅标记为 `SOURCE_IDENTITY_UNVERIFIED`，**严禁武断判定为 NOT_EXECUTABLE**。

### 5.2 反例 2：被排除 Hook 源码谓词反例 (Excluded Hook Source Predicate)
- **事实依据**：9c `rh_plan/src/plan.rs:252` 明确约束 `allow_hooked_v4 == false` 时拒绝任何非零 Hook 地址。在 Cohort 5 中共识别出 5 个带 Hook 的物理池（如 `0x06a889...`, `0xf4f48b...`）。
- **反例意义**：**不能脱离当前引擎参数去凭空猜测 Hook 分类的潜在利润**。在未开启 Hook 支持的前提下，所有带 Hook 池在源码层均被硬性拦截（`BARRIER_HOOKED_V4_RESTRICTED`）。

### 5.3 反例 3：三池多跳非两腿空间套利反例 (3-Pool Group Not 2-Leg)
- **事实依据**：在 Cohort 5 中，高达 88 条路线（占比 49.44%）及历史捕获净利前 4 名全部由 3 个或更多池组成。
- **反例意义**：**不能将多池路线等同于现行 2 腿空间套利**。9c `rh_engine` 与 `rh_plan` 的适配器无法直接处理三角或多跳闭环，必须标记 `BARRIER_ADAPTER_UNSUPPORTED_3PLUS_LEGS`。

### 5.4 反例 4：零重复路线哈希反例 (Zero Duplicate Route Hash)
- **事实依据**：读取的 12,403 笔基准交易在按精确有序元组 `(pools, tokens, direction=UNKNOWN)` 分组后，哈希分配严格一一对应，哈希冲突数为 **0**。
- **反例意义**：彻底纠正传统按池（Per-Pool）累加导致的重复记账偏差（曾虚增 3,645.9736 USD / 175.15% 净利）。

### 5.5 反例 5：未知收益不补零反例 (Unknown Net Transactions Not Zero-Filled)
- **事实依据**：历史基准交易中共有 149 笔交易 `net_usd` 为 `null`（Cohort 1 有 0 笔，Cohort 2 有 46 笔，Cohort 5 有 56 笔）。
- **反例意义**：**未知收益严禁填零或使用默认 18 位精度猜测**。填零会导致虚假收缩或掩盖偿付风险；所有统计中显式单列 `unknown_net_count` 并剔除出已知收益求和。

### 5.6 反例 6：元数据缺失阻断反例 (Metadata Missing Prevents Observation Adapter)
- **事实依据**：226 个池中有 61 个池缺失基线与扩展清单元数据。
- **反例意义**：`rh_engine/src/order_adapter.rs:275-285` 要求池必须具备明确的 venue、reserves 或 sqrt_price_x96，否则直接返回 `None`。元数据缺失是确定性的系统级阻碍，无法进入执行阶段。

---

## 6. 动态裁决总结与一级主代理复核提示

1. **动态变量组装裁决**：
   - 经审计全部 178 条队列路线：90 条为两腿空间套利路线，88 条为 3+ 腿多跳/三角套利路线（受限于 9c 现行适配器而不可达）。
   - 76 条路线包含至少一个监控清单元数据缺失池。
   - 全时段单段交易样本不足（$n<5$）的退化路线多达 119/178 条（占比 66.85%）。
   - 扣除各自最大 4h 段后收益留存率仅为 19.17%（留存 16.6592 USD）。
   - 所有候选路线的最终可达性判定默认为 `UNKNOWN`，严禁在缺少链上 Calldata/内联 Trace 重放凭据的情况下断言实盘利润。
2. **负向结论确认（Negative Findings Accepted）**：
   - 本次审计揭示所谓低参与度路线不仅退化率极高（66.85%）、收益集中于单一时段脉冲（留存不足 20%），而且半数属于现行引擎不可达的 3+ 腿三角路线。
   - 这一负向评估结果受客观数据支持，为工程决策提供了坚实的事实护栏。
3. **交付物哈希与 worker 署名**：
   - 本工件及配套工件 `worker_delivery.json`、`T008_counterexamples.json`、`input_sha256_manifest.json`、`t008_low_participation_cohort_reach_analysis.json` 已全部生成在 `OUT_DIR`，署名均为 `worker`。
   - 最终数值裁决供一级主代理（Primary）独立复核裁决。

*(报告结束 - STOPwrites)*
