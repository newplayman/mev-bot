# T059 全量元数据 Venue 归一化与实际 Quote Adapter 调度契约普查报告

## 1. 任务背景与普查目标

本任务（T059）针对套利引擎的底层报价调度链路，开展全量元数据 Venue 归一化与实际 `LegQuote` 适配器调度契约（LegQuote Dispatcher Contract）的第一性原理普查。

本普查严格独立于 **T054 拓扑割集（Topology Cuts）** 与 **T053 V4 费率阶梯（V4 Fee Tiers）**：
- **与 T054 的区别**：T054 研究的是代币拓扑环组合数与子图萎缩比率；T059 研究的是物理池在 Rust 引擎中的元数据结构、Venue 枚举转换、调度器分支优先级以及 V2 费率表注册回退契约。
- **与 T053 的区别**：T053 研究的是 Uniswap V4 的有效费率提取来源（日志、Slot0、注册表）；T059 研究的是跨协议（V2 / V3 / V4）的适配器分发选择与静态覆盖守恒。

输入数据严格以本地既有资产为准，**不调用任何外部网络、RPC、构建命令或进程控制**。源码从 `T051_build_inputs/source_snapshot.tar` 内存安全读取，不解压至磁盘。

---

## 2. 源码基准证据与 SHA256 行锚点

经对固定源输入执行 SHA256 哈希校验与精确代码行分析，得到以下事实锚点：

| 源码文件路径 | 来源形态 | SHA256 哈希值 | 关键符号 / 结构体 | 精确代码行锚点 | 核心逻辑与语义摘要 |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `rh_core/src/types.rs` | Tar 内存读取 | `e947d2fe4774751c087122b5a3cc076ab6702e2c1ebece369af90fee741f3dd0` | `enum Venue` | L110-L129 | 核心 Venue 枚举仅定义了 `V2`, `V3`, `V4` 三个变体（serde lowercase），无具体协议字符串变体。 |
| `rh_core/src/types.rs` | Tar 内存读取 | `e947d2fe4774751c087122b5a3cc076ab6702e2c1ebece369af90fee741f3dd0` | `struct PoolMeta` | L155-L165 | 基础池元数据结构，包含 `is_v3: bool`, `is_v4: bool`, `fee`, `hooks`, `factory` 等，**无 venue 字符串字段**。 |
| `rh_quote/src/types.rs` | Tar 内存读取 | `751736bb56a32f8d5597c852816f7236469b6e2874ef5b8715c47374f39403cb` | `struct PoolQuoteMeta` | L504-L545 | 报价元数据，构造函数 `new` 显式设置 `is_v2: !is_v3 && !is_v4`，同样不包含特定 venue 字符串约束。 |
| `rh_quote/src/leg_quote.rs` | Tar 内存读取 | `96cd481362c020b278d826ee5b7d117ab3d508dea3b167196f722b77a36976fe` | `model_family` | L11-L19 | 适配器族选择函数。优先级：`if meta.is_v4 { 4 } else if meta.is_v3 { 3 } else { 2 }`。**V4 优先级高于 V3**。 |
| `rh_quote/src/leg_quote.rs` | Tar 内存读取 | `96cd481362c020b278d826ee5b7d117ab3d508dea3b167196f722b77a36976fe` | `quote_one_leg` | L227-L341 | 单腿报价总入口。`if !is_v3 && !is_v4` 分发至 V2 (`quote_leg_v2`)；否则读取 TickWindow 并按 `is_v4` 分发费率后调用 `quote_leg_v3_v4`。 |
| `rh_core/src/v2_math.rs` | Tar 内存读取 | `126221765d641e086724c9c8d1f9f935131745d6400e90c601a7cf13b4f54fed` | `resolve_v2_fee` | L135-L188 | V2 费率解析：首选匹配 `v2_fee_table.toml` 工厂地址；若未命中且 `pool_meta.fee < 10000` 则回退至元数据 fee；否则返回 `UNSUPPORTED_V2_FEE_UNKNOWN`。 |
| `rh_tri/src/graph.rs` | Tar 内存读取 | `5cc82097f6f0c20487ffd3ef39c0010692950caa99fef250576fdf890fa18259` | `build_token_graph` | L87-L128 | 拓扑图构建。L107-114 排除 `hooks != 0x0` 的 V4 池；L117-124 排除 `resolve_v2_fee_quote` 失败的 V2 池。 |
| `rh_engine/src/tri_runner.rs` | Tar 与 T028 | `14fa56bd5532769dd13dc22c7b505d56e053b53368a4e9b7df7a0e86666787b6` | `TriRunner::process_block` | L185-L197, L242-L260 | 运行时引擎：T028 与 Tar 中的代码 100% 一致（差值=0 字节）。L185 跳过建图时剔除的 Hooked 池；L242 检查集中流动性本地窗口初始化状态。 |

---

## 3. 调度器契约分析与四层架构分离

基于第一性原理，Rust 套利引擎对池子的处理在架构上被严格划分为四个独立层次，不得相互混淆：

```
+-------------------------------------------------------------------------------+
| 1. 元数据标记层 (Metadata Flags)                                               |
|    - 原始输入字段：is_v3 (bool), is_v4 (bool), fee (Option<u32>), venue (str)  |
|    - 核心结构：rh_core::types::PoolMeta 不存 venue 字符串，仅存 is_v3, is_v4   |
+-------------------------------------------------------------------------------+
                                      |
                                      v
+-------------------------------------------------------------------------------+
| 2. 静态调度器选择层 (Static Dispatcher Selection)                             |
|    - rh_quote::leg_quote::model_family & quote_one_leg                        |
|    - 判定规则：纯由 (is_v3, is_v4) 布尔值驱动，完全不依赖 venue 字符串          |
|    - 冲突优先级：is_v4 == true 优先于 is_v3 == true (V4 > V3 > V2)              |
+-------------------------------------------------------------------------------+
                                      |
                                      v
+-------------------------------------------------------------------------------+
| 3. 图构建准入过滤层 (Graph Build Admission Filter)                            |
|    - rh_tri::graph::build_token_graph (独立于 LegQuote 调度器)                |
|    - 规则 A: is_v4 && hooks != Some(0x0) -> 剔除 (stats.excluded_hooked_v4)    |
|    - 规则 B: is_v2 && !resolve_v2_fee.ok -> 剔除 (stats.excluded_v2_fee_unknown)|
+-------------------------------------------------------------------------------+
                                      |
                                      v
+-------------------------------------------------------------------------------+
| 4. 实际报价执行层 (Runtime Quote Execution)                                    |
|    - 依赖实时动态状态：LocalTickWindow.initialized、sqrt_price_x96、reserves     |
|    - 历史逐行执行原始证明缺失 => 状态判定为 UNKNOWN                           |
+-------------------------------------------------------------------------------+
```

### 3.1 核心发现：Venue 字符串与调度器选择完全正交
在全量元数据中，存在如 `ramses_v3`, `pancakeswap_v3`, `other_v3_factory_0x1ac9db4a`, `other_v2_factory_0x8bceaa40` 等丰富 venue 字符串。
- **事实证明**：Rust 引擎中的 `LegQuote` 调度器与 `build_token_graph` **从未针对这些 venue 字符串设置黑名单或白名单**。
- **归一化契约**：只要池子的 `is_v3 == true`，无论其 venue 字符串是 `uniswap_v3` 还是 `ramses_v3`，一律由 V3 集中流动性适配器（`v3_step_loop`）统一调度。仅凭 venue 字符串不同而称其为“未支持（unsupported）”属于严重谬误。

---

## 4. V2 费率表注册契约解析（`v2_fee_table.toml` 与回退机制）

根据 `rh_core/src/v2_math.rs` 中的 `resolve_v2_fee`（L135-L188），V2 费率的解析契约包含两级机制：
1. **优先匹配 Factory 表**：检查工厂地址是否存在于 `v2_fee_table.toml` 中；
2. **回退至元数据 Fee**：若工厂不在表中，但元数据包含 `fee < 10000`（即有效基点），则直接接受该 fee，标记 `verified: false`；
3. **彻底失败**：仅当工厂不在表内且元数据无有效 fee 时，才返回 `UNSUPPORTED_V2_FEE_UNKNOWN`。

### 4.1 两种费率表在 50 个 V2 池上的实测命中对比

| 费率表版本 | 文件 SHA256 哈希值 | 工厂表内直接命中 | 回退至元数据 Fee 命中 | 未能解析失败数 | V2 费率总成功率 |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `config/v2_fee_table.toml` | `3959436cbb8b4abd9b79beae4923b7548ad0f35b9e5e76a24d073aaf2dd92e13` | 33 池 (66.00%) | 17 池 (34.00%) | 0 池 (0.00%) | 100.00% (50/50) |
| `T051_build_inputs/v2_fee_table.toml` | `5595032fe63830f9b976f82cc8f074e874984e06904c698d02162063b437dd65` | 42 池 (84.00%) | 8 池 (16.00%) | 0 池 (0.00%) | 100.00% (50/50) |

- **差值分析**：T051 补丁版本增加了 `0xc802a440` (8 池) 与 `0xa95da9b9` (1 池) 的 bytecode 常量与链上对齐记录，直接表内命中数增加 9 池（42 - 33 = 9，+18.00%）。
- **底线保障**：由于并集 3,413 中的所有 50 个 V2 池在 `watchlist.json` 中均带有 `fee = 0`（明确数值且 < 10,000），**即使在基线 config 表下，未命中工厂的 17 个池也 100% 成功通过元数据回退机制解析，无一失效（失败数 = 0）**。

---

## 5. 三大样本群（Formal 3023 / Focus 1080 / Union 3413）全量普查

### 5.1 严格类型与标识符核验（Type Validation）
普查对所有池记录实施了严格的 Python `isinstance(x, bool)` 与正则表达式检验：
- `formal3023`：格式合法池 = 3,023，畸变池 = 0；
- `focus1080`：格式合法池 = 1,080，畸变池 = 0；
- `union3413`：格式合法池 = 3,413，畸变池 = 0；
- **标识符长度守恒**：
  - 32 字节 Hash PoolId（V4）：2,610 池
  - 20 字节 Contract Address（V2/V3）：803 池
  - 2610 + 803 = 3,413 池（守恒误差 = 0）。

### 5.2 集合交并差与冲突普查（Overlap & Conflicts）
- `formal_only`：2,333 池
- `focus_only`：390 池
- `intersection`（两集合重叠）：690 池
- `union_total`：2333 + 390 + 690 = 3,413 池
- **交叉字段冲突检测**（比对 `token0`, `token1`, `fee`, `is_v3`, `is_v4`, `venue`, `hooks`, `tick_spacing`）：**冲突数 = 0**。

### 5.3 标志位与 Venue 组合全量守恒分布表

全量 3,413 个物理池按照协议标志位及 Venue 分布的互斥分解如下表所示：

| 协议族分类 | `(is_v3, is_v4)` 标志位组合 | 匹配的原始 Venue 字符串列表 | Formal 3023 计数 | Focus 1080 计数 | Union 3413 计数 | 静态调度器分发适配器 |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **Uniswap V4** | `(False, True)` | `uniswap_v4` | 2,303 | 616 | 2,610 | `v4_step_loop` (`MODEL_V4_EXACT`) |
| **Concentrated V3** | `(True, False)` | `uniswap_v3` (364), `ramses_v3` (92), `other_v3_factory_*` (293), `pancakeswap_v3` (4) | 682 | 429 | 753 | `v3_step_loop` (`MODEL_V3_EXACT`) |
| **Constant Product V2** | `(False, False)` | `other_v2_factory_0x8bceaa40` (31), `0xc802a440` (8), `0x00000000` (3), `0x3f9010f8` (2), `0xe0799417` (2), `0xd8495e39` (2), `0xa95da9b9` (1), `0x82fe4e8b` (1) | 38 | 35 | 50 | `v2_constant_product` (`MODEL_V2_ADAPTER_VERIFIED_FEE`) |
| **矛盾标志位** | `(True, True)` | 无 | 0 | 0 | 0 | (理论上回退至 V4，因 is_v4 优先) |
| **未知或无效** | 其他组合 | 无 | 0 | 0 | 0 | 显式标记 UNKNOWN |
| **总计（守恒检验）** | - | 共 34 种 distinct venue 字符串 | **3,023** (diff=0) | **1,080** (diff=0) | **3,413** (diff=0) | **3,413** (diff=0) |

### 5.4 命名约定与调度器矛盾核查
- **核查范围**：全量 3,413 个池；
- **命名指示协议族与结构标志位协议族比对**：
  - Venue 字符串包含 `v4` 且标志位为 V4 的池数：2,610（100.00%）；
  - Venue 字符串包含 `v3` 且标志位为 V3 的池数：753（100.00%）；
  - Venue 字符串包含 `v2` 且标志位为 V2 的池数：50（100.00%）；
  - **命名与标志位存在矛盾的池数**：**0 池**。

### 5.5 V4 Hook 分布与图构建割集区分
- 在 2,610 个 V4 池中：
  - `NATIVE_ZERO` (`hooks == 0x0000000000000000000000000000000000000000`)：2,446 池 (93.72%)
  - `HOOK_PRESENT` (`hooks != 0x0`)：164 池 (6.28%)
- **架构事实强调**：
  - 在 `rh_quote::leg_quote::quote_one_leg`（报价调度器）中，并没有对 `HOOK_PRESENT` 的硬剔除代码（其仅尝试获取动态 fee）。
  - **对这 164 个 Hook 池的物理排除，发生在 `rh_tri::graph::build_token_graph`（L107-L114）**。这一区别证实了图构建阶段割集与单腿报价调度器契约的相互独立性。

---

## 6. 负面与中立结论、退化分析与操作边界

遵循用户指令及第一性原理，在此明确列出客观边界与负面结论，坚决杜绝无依据粉饰：

1. **历史逐行运行时报价执行证明缺失（Per-Row Runtime Proof UNKNOWN）**：
   离线输入的 `watchlist.json` 和 `formal-inputs.jsonl` 仅提供了池子的静态元数据配置。关于每一个具体池子在历史实时区块中调用 Rust 适配器的实际成功率、revert 原因及 tick window 缺失率，**由于缺少历史逐行运行时日志证据，一律判定为 UNKNOWN**。
2. **结构性适配器覆盖率 ≠ 预期盈利价值（Coverage != EV）**：
   全量 3,413 个池子在静态调度器层面均具备对应的执行分支（2,610 V4 + 753 V3 + 50 V2 = 3,413，覆盖率 100%）。但这仅代表**代码分发通路的存在性**，绝不代表这些池子能够产生正向预期收益（EV > 0），亦不代表其能被实际执行流水线准入。
3. **收益指标无法折算声明**：
   在离线元数据普查阶段，缺乏实时撮合时的 Gas 竞价基准、BaseFee 变动及滑点深度曲线，因此「**无法折算预期收益（USD/h），原因是缺少实时链上状态与竞价环境数据**」。
4. **判据退化（DEGENERATE）监控**：
   针对小样本区间（$n < 5$），例如单池工厂或样本极小的测试切片，自动标记为 `DEGENERATE` 并排除在宏观统计判据之外。在全量 Formal (3023)、Focus (1080) 与 Union (3413) 宏观尺度下，样本容量充足，$n \ge 1080$，退化标记为 `False`。

---

## 7. 动态拼装判据裁决（Dynamically Assembled Verdicts）

以下判据文本完全由代码中的度量变量动态生成，无任何预先写死的结论：

```
[verdict_overlap]: OVERLAP_CONSERVATION_VERDICT: formal=3023, focus=1080, intersection=690, union=3413 (formula_diff=0), field_conflicts=0. Conflict status=ZERO_CONFLICT.
[verdict_conservation]: COUNT_CONSERVATION_VERDICT: union_total=3413 vs sum_families=3413 (diff=0); v4_count=2610, v3_count=753, v2_count=50; conservation=CONSERVED.
[verdict_dispatch]: DISPATCH_CONTRADICTION_VERDICT: checked_pools=3413, naming_flag_contradictions=0. Rust LegQuote dispatcher strictly checks (is_v3, is_v4) structural booleans, and does not reject custom venue strings (e.g. ramses_v3, other_v3_factory, other_v2_factory). Status=ZERO_CONTRADICTIONS_FOUND.
[verdict_v2_fee]: V2_FEE_RESOLUTION_VERDICT: total_v2_pools=50; under_config_table(sha=3959436c): in_table=33, registry_fallback=17, unresolved=0; under_t051_table(sha=5595032f): in_table=42, registry_fallback=8, unresolved=0. All 50 V2 pools have valid metadata fee field (<10000 bps) guaranteeing 100% resolution even when factory is absent from table.
[verdict_boundaries]: OPERATIONAL_BOUNDARY_VERDICT: Historical per-row runtime adapter/error rawproofs are missing in offline inputs => UNKNOWN. Structural coverage counts represent static dispatch compatibility, NOT executable admission or positive EV. Hooked pools (n=164) are excluded during TokenGraph building (rh_tri/src/graph.rs:107-114), outside the LegQuote dispatcher contract.
```

---

## 8. 成果文件清单与测试状态

- **核心分析工具**：`tools/chain_census/t059_adaptercoverage.py`
- **单元与集成测试**：`test_t059_adaptercoverage.py`
  - 测试用例数：9 项全部通过（耗时 0.094s，0 失败，0 错误）
- **普查报告文档**：`ops/tri3/T059_ADAPTERCOVERAGE_CN.md`
- **产物数据文件**：`/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T059_adaptercoverage/t059_adaptercoverage_primary.json`
- **环境安全合规**：前台单主进程执行，未触发任何网络/RPC/后台任务，无任何文件删除操作。

