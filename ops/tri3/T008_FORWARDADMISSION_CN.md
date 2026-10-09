# T008 离线前向准入诊断与源码锚点审计报告 (Forward Admission Diagnostics)

**审计执行环境与源码基准**:
* **代码库基准**: Git Commit `9c6884f0f1c923ffa84c197da8913b9856125939`
* **工作目录**: `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-census-t008-forwardadmission`
* **输出目录**: `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T008_offline_forwardadmission`
* **前序冷冻台账**: `T008_offline_sparsepairtaxkeys/primary_independent_exact_candidate_keys.json` (11 键 / 12 leg incidences)
* **冷冻税缓存快照**: `T007b_shadowinputs/tax_cache.json` (1,524 条既有探测条目)
* **审计状态**: `DATA_PROPOSAL_ONLY` / `NOT_RUNTIME_CERTIFIED` (结论为负是预期且完全可接受的结果，严禁粉饰)

---

## 1. 核心第一性原理与架构约束

本任务针对前期从 12,403 笔全量 Basis 交易中筛选出的 6 条低上下文双池并行候选路线（$n \ge 5, \text{from} \le 5, \text{ctx} \le 10$），依据 9c 生产与 Replay 引擎的实际执行链路，建立全流程前向准入诊断模型。

### 1.1 严禁修补通用门禁 (Do Not Patch Generic H/L Parser/Gate)
旧有通用路径（H genericroutegate / L taxbudget / generic parser）的阻断状态保持原状。本次诊断仅为前向实验（forward experiments）派生明确的准入检查点与诊断观测字段，绝不虚构运行期认证（RUNTIME_CERTIFIED），绝不伪造正向收益。

### 1.2 五大核心拒止检查点 (Source Rejection Checkpoints)
在 9c 代码中，候选交易在进入实际签名与上链之前，依次面临五大拒止检查点：
1. **Hooks Exclusion (V4 钩子排除与前置丢弃)**:
   * **启动预热 (`rh_replay/src/pipeline.rs:678`)**: 若 V4 池带有非零 hooks (`m.is_v4 && m.hooks.is_some()`)，直接从 `eager_pools` 中排除，不触发初始化槽位查询。
   * **流水线前置过滤 (`rh_replay/src/pipeline.rs:2443`)**: 在默认配置 `skip_hooked_signals = true` 下，涉及非零钩子的信号直接丢弃并记录 `signals_skipped_hooked`，不进行后续报价。
   * **计划门禁 (`rh_plan/src/plan.rs:252`)**: 若信号进入规划器且 `!cfg.allow_hooked_v4`，遇到非零钩子直接返回 `PlanRejectCode::PlanPoolTypeHookedV4` (Code 8)。
2. **V2 Factory Fee Lookup (V2 工厂费率检索)**:
   * **费率解析器 (`rh_core/src/v2_math.rs:135`)**: 针对 V2 池调用 `resolve_v2_fee`，优先检索 `config/v2_fee_table.toml`。
   * **已知工厂验证**: 候选包含的工厂 `0x8bceaa40b9acdfaedf85adf4ff01f5ad6517937f` 在表中明确定义为 30 bps (0.3%) 且 `verified = true`。原始元数据中提取的 `fee = 0` 不会覆盖已验证的 30 bps。
   * **未验证拒止 (`rh_quote/src/prescreen.rs:686`)**: 若工厂未收录或 `verified == false`，则预筛选阶段直接拒绝：`UNVERIFIED_V2_FEE:{side}:{r}`。
3. **Dynamic V4 Window Fee (V4 动态费率标志与未解析拒止)**:
   * **动态标志识别 (`rh_quote/src/types.rs:15`, `leg_quote.rs:80`)**: `V4_DYNAMIC_FEE_FLAG = 0x800000` (8388608) 表示动态费率标志而非绝对费率。
   * **有效费率计算 (`rh_quote/src/leg_quote.rs:55`)**: 若注册费率携带该标志，必须从本地动态窗口（slot0 的 protocol fee 和 lp fee）或链上 Swap 日志解析。若无动态窗口，返回 `None` 并报 `V4_DYNAMIC_FEE_UNRESOLVED`。
   * **计划器门禁 (`rh_plan/src/plan.rs:262`)**: 动态费率且未开启钩子支持时拒止：`PlanRejectCode::PlanPoolTypeHookedV4DynamicFee` (Code 9)。
4. **Token Alias & Pair Index (报价资产优先级与对索引)**:
   * **报价代币顺序 (`rh_replay/src/pipeline.rs:2640-2646`)**: 严格按源码确定：若包含 USDG 则选 USDG；否则若包含 USDC 则选 USDC；否则选 WETH。基准代币 (Base) 设为对冲中的另一代币。
   * **对索引规范 (`rh_replay/src/types.rs:246`)**: 每条路线对应唯一的规整化对键 `min(t0, t1)/max(t0, t1)`，在 `pair_index` 中登记 1 对、1 组合、0 附属池。
5. **Tax Status: rawOK vs orderKNOWN finite zero (税状态语义分离)**:
   * **冷冻快照状态 (`tax_cache.json`)**: 探测结果中记录 `status: "OK"` 或 `null`，仅代表单腿探针交互未 revert。
   * **缓存查表转化 (`rh_replay/src/types.rs:585`)**: `TaxCache::lookup` 校验双腿的 `rule_version == 1` 且赤字有限数值存在。若满足则向订单赋予 `tax_status: "KNOWN"`，否则为 `UNKNOWN`。
   * **计划器零税门禁 (`rh_plan/src/tax.rs:11`, `plan.rs:310`)**: 只有 `tax_status == "KNOWN"` 才能进入赤字数值分类。若传入 raw 状态 `"OK"` 会被作为非法状态拒止（`PlanTaxUnknown`）。在 `"KNOWN"` 下，要求双腿赤字必须为有限数且 `abs() <= 0.0`。若赤字大于 0（如候选 C2 之 Leg 1 赤字 100 bps），则判定为 `BaseTaxVerdict::Nonzero`，阻断于 `PlanRejectCode::PlanTaxNonzero` (Code 20)。

---

## 2. 9c 源码精确锚点与校验台账

在 Commit `9c6884f0f1c923ffa84c197da8913b9856125939` 下，对涉及准入诊断的 17 个关键源文件提取精确字节数、SHA256 哈希及行号锚点：

| 源文件路径 | 字节数 (Bytes) | 总行数 (Lines) | SHA256 哈希值 | 关键行号锚点及函数/结构定义 |
| :--- | :---: | :---: | :--- | :--- |
| `rh_engine/src/main.rs` | 50,664 | 1,318 | `5f757aaf6c7fb7ff2d17085380fc0ba68a41ee23a4550a3c914af115b2eea555` | L117-184: `ShadowArgs`<br>L162-164: `skip_hooked_signals` CLI 标志 |
| `rh_engine/src/runner.rs` | 113,881 | 2,588 | `74fe3bd933278da6542bc4bd88a0aa13532374e18cb1b445debeb4011b47fd81` | L156-400: `RunArgs`<br>L166-168: `shadow_candidates_out`<br>L346-348: `plan_config` 路径 |
| `rh_engine/src/order_adapter.rs` | 48,870 | 1,042 | `bbc50809ac9dea95eed184f13c8a4dc1d11bb9a5179a2d70459075626fed0a41` | L100-137: `plan_observation`<br>L113-122: 钩子额外 Gas<br>L135-136: `missing_reason_id` 分类 |
| `rh_engine/src/order_flow.rs` | 36,996 | 916 | `eceb2744d93f36ee6bc66639d0394ae3bb9f81f0f0fe4fa88a4eedc52bf19150` | L513-522: `refuse_with_plan_obs`<br>L525-545: `handle_order` 订单入口 |
| `rh_engine/src/diag_writer.rs` | 53,707 | 1,439 | `fc77d15d0e5c89a78c431642c5bccd6d1f51ee29edef4ef7c77fd4f6d09c4367` | L44-71: `EngineDiagRecord`<br>L99-126: `plan_reject_code_to_id`<br>L265-288: `DiagJsonLine` |
| `rh_replay/src/types.rs` | 36,372 | 1,057 | `b31d845139d3d2c2443fce0e78139db47896a13b8876612e2d2f7aa646842adb` | L173-178: `ExportedPool.hooks` 解析<br>L431-444: 规整化代币常量<br>L538-610: `TaxCache::lookup` |
| `rh_replay/src/pipeline.rs` | 156,809 | 3,300 | `73d5ee2921fbb1c05e491dc4eb6875a08ee94c7d0baf72ae5d298baff730f4c0` | L672-684: Hooked V4 预热排除<br>L2440-2450: `signals_skipped_hooked`<br>L2640-2646: 报价代币优先级 |
| `rh_replay/src/config.rs` | 13,117 | 337 | `45196b07dac29a8fe697e7dcd2afe66f7b4c7aaa1d306aa5d38f56b296ec028d` | L60-61: `skip_hooked_signals` 定义 |
| `rh_plan/src/plan.rs` | 28,362 | 784 | `daad0bc09852fd0b52affb9e3bc8d31bc9eb2bb03dcb4de0ce87a8150e35d44b` | L250-275: V4 钩子与动态费率拒止<br>L301-335: 税门禁分类拒止<br>L337-375: `minProfit` 可达性校验 |
| `rh_plan/src/tax.rs` | 2,237 | 49 | `d6247f17484a7bcb1e018a1ae9298cf4e35194119bb37b47e71647d3fca17fb4` | L3-9: `BaseTaxVerdict`<br>L11-28: `classify_base_tax` 双腿有限零校验 |
| `rh_plan/src/types.rs` | 22,171 | 542 | `d45c47c18a461afd542051db7198b44d917b085a5c439e76f70081aed9ca59a4` | L128-151: `LivePlanConfig`<br>L275-296: `IMPLEMENTED_KEYS`<br>L300-309: `UNIMPLEMENTED_KEYS` |
| `rh_quote/src/types.rs` | 16,967 | 602 | `751736bb56a32f8d5597c852816f7236469b6e2874ef5b8715c47374f39403cb` | L15: `V4_DYNAMIC_FEE_FLAG = 0x800000` |
| `rh_quote/src/two_leg.rs` | 10,279 | 363 | `d43528480d273164c04c401595d1ff83ae58fdd5720b138c2cc218bda07be7e6` | L275-310: `leg_fee_fraction` 双腿费率折算 |
| `rh_quote/src/leg_quote.rs` | 10,100 | 341 | `96cd481362c020b278d826ee5b7d117ab3d508dea3b167196f722b77a36976fe` | L55-86: `v4_effective_fee_pips` 动态标志捕获 |
| `rh_quote/src/prescreen.rs` | 32,817 | 1,027 | `009a0a1563336cd731dabca9b8e2bfb71185e3ca0ce87ce6f03bf25c6aed4cdf` | L640-705: V2 费率未验证拒止<br>L707-720: 本地 Tick 窗口未初始化拒止 |
| `rh_core/src/v2_math.rs` | 9,244 | 288 | `126221765d641e086724c9c8d1f9f935131745d6400e90c601a7cf13b4f54fed` | L135-185: `resolve_v2_fee` 检索逻辑 |
| `config/v2_fee_table.toml` | 6,444 | 82 | `5595032fe63830f9b976f82cc8f074e874984e06904c698d02162063b437dd65` | L38-44: 工厂 `0x8bceaa40...` (30 bps, verified=true) |

---

## 3. 6 条双池并行候选路线准入诊断全景

依据上述 5 大检查点对 6 条候选路线进行逐项静态推演：

### 3.1 候选路线全景审计对照表

| 候选编号 | 路线 ID | 样本 $n$ | 报价代币 (Quote) | 基准代币 (Base) | Leg 0 协议与池 / 费率 / 钩子 | Leg 1 协议与池 / 费率 / 钩子 | 钩子排除状态 | 动态 V4 费率 | 冷冻快照税键覆盖 | 计划器首要拒止代码与 ID |
| :---: | :--- | :---: | :--- | :--- | :--- | :--- | :---: | :---: | :---: | :---: |
| **C1** | `route_parallel_886122d4ea085944` | 59 | WETH (`0x0bd7...`) | `0xc72c...` | V4 (`0x590e...`)<br>Fee: `0x800000`<br>Hook: `0x4e34...` | V2 (`0xec63...`)<br>Fee: 30 bps (0x8bce...)<br>Hook: None | **EXCLUDED**<br>(非零钩子) | **FLAG_SET**<br>(0x800000 未解析) | **2 键缺失**<br>(Coverage: 0/2) | `PlanPoolTypeHookedV4`<br>(Code ID: 8) |
| **C2** | `route_parallel_f4c8061878bb52a2` | 11 | WETH (`0x0bd7...`) | `0x56a9...` | V3 (`0x0d3a...`)<br>Fee: 10000 (1%)<br>Hook: None | V2 (`0xe533...`)<br>Fee: 30 bps (0x8bce...)<br>Hook: None | **PASS**<br>(无钩子) | **NONE**<br>(静态费率) | **2 键存在**<br>(Leg1 赤字=100.0) | `PlanTaxNonzero`<br>(Code ID: 20) |
| **C3** | `route_parallel_1d4b1271708466af` | 5 | USDG (`0x5fc5...`) | `0x3df3...` | V3 (`0x7d84...`)<br>Fee: 10000 (1%)<br>Hook: None | V4 (`0xfbad...`)<br>Fee: 0 (0 bps)<br>Hook: `0xe5e7...` | **EXCLUDED**<br>(非零钩子) | **NONE**<br>(静态 0 bps) | **1 键缺失 / 1 键存在**<br>(Coverage: 1/2) | `PlanPoolTypeHookedV4`<br>(Code ID: 8) |
| **C4** | `route_parallel_829276de8d02a278` | 5 | USDG (`0x5fc5...`) | `0x9b23...` | V3 (`0x1cd6...`)<br>Fee: 3000 (0.3%)<br>Hook: None | V3 (`0x9b97...`)<br>Fee: 10000 (1%)<br>Hook: None | **PASS**<br>(无钩子) | **NONE**<br>(静态费率) | **2 键存在**<br>(双腿赤字=0.0) | **PASS_STATIC_GATES**<br>(运行期参数未知) |
| **C5** | `route_parallel_902627fb21951149` | 5 | WETH (`0x0bd7...`) | `0xc0f1...` | V4 (`0xd77d...`)<br>Fee: 10000 (1%)<br>Hook: `0xd2f7...` | V3 (`0xf501...`)<br>Fee: 10000 (1%)<br>Hook: None | **EXCLUDED**<br>(非零钩子) | **NONE**<br>(静态费率) | **2 键缺失**<br>(Coverage: 0/2) | `PlanPoolTypeHookedV4`<br>(Code ID: 8) |
| **C6** | `route_parallel_be2b65bec9da925d` | 5 | USDG (`0x5fc5...`) | `0x238e...` | V4 (`0x0a81...`)<br>Fee: 27000 (2.7%)<br>Hook: `0x0000...` | V4 (`0xcf49...`)<br>Fee: 70000 (7.0%)<br>Hook: `0x0000...` | **PASS**<br>(双池零钩子) | **NONE**<br>(静态费率) | **1 键共享存在**<br>(双腿共享，赤字=0.0) | **PASS_STATIC_GATES**<br>(运行期参数未知) |

---

## 4. 运行时观察者机制与显式观测缺口分析

### 4.1 核心观察者字段映射
在 9c `rh_engine/src/diag_writer.rs` 中，辅助诊断记录器（Aux Diag Writer）定义了 `EngineDiagRecord`（二进制定长小于 256 字节）与 `DiagJsonLine`（JSON 输出）：
* `plan_reject_code`: 规划器拒止原因字符串（映射自 `PlanRejectCode`）。
* `reject_code_id`: 数值型拒止枚举 ID（1 至 21）。
* `missing_reason_id`: 数据缺失原因 ID（1: `missing_arb_plan_or_inputs`, 2: `token_quote_not_whitelisted_or_unknown`, 3: `math_computation_failed`, 4: `order_estimate_fields_missing`, 5: `partial_data_early_rejection`）。
* `expected_net_usd`: 预期净收益（USD）。
* `min_profit_floor_quote_units`: 规划器要求的最小毛利门槛（报价资产最小单位字符串）。
* `gas_cost_usd`: 估算 Gas 成本（USD）。
* `excess_bps`: 订单超额利润基点。

### 4.2 显式前置丢弃观测缺口 (The Missing Per-Order Observer Reason Explicit Gap)
在 9c 生产与 Replay 架构中存在**核心设计边界**：
* 辅助诊断记录器的触发点位于 `rh_engine/src/order_flow.rs:517` 的 `OrderFlow::handle_order`。
* 只有成功由 `Pipeline::handle_log` 完成报价并构建出完整订单（Order）时，才会进入 `OrderFlow` 并在遭遇拒止时调用 `refuse_with_plan_obs`，向 `engine_diag.jsonl` 写入携带具体拒止原因与观察者字段的记录。
* **显式缺口事实**: 对于候选 C1、C3、C5，由于包含非零 V4 钩子（`hooks != 0`），其在 `rh_replay/src/pipeline.rs:2443` 的 `judge_pair` 阶段即被 `skip_hooked_signals` 直接截断，或者在预筛选阶段由于没有初始化 Tick 窗口被丢弃（`LOCAL_STATE_NOT_INITIALIZED`）。此时**根本不会构建订单**，因此**绝不会触发 `OrderFlow::handle_order`**！
* **观测结果**: 该失败仅累计在 Pipeline 全局计数器中（`stats.signals_skipped_hooked += 1`），而在离线或实时日志 `engine_diag.jsonl` 中**完全缺失每订单细粒度记录**。这是当前 9c 架构的既有事实缺口。

---

## 5. Shadow 模式诊断保留配置方案 (非旁路安全门禁)

为了使 Primary 在研究与前向实验中能够捕获并观测到这些候选路线的执行表现，同时**严格不触碰实盘安全防护、不篡改税缓存、不伪造注资**，可通过 9c 原生支持的 Shadow 专用配置选项实现诊断保留：

1. **命令行预置参数切换**:
   * `--mode shadow`: 保持影子模式，不连接物理签名机与广播通道。
   * `--skip-hooked-signals false`: 在 `rh_engine` 与 `rh_replay` 中将 `skip_hooked_signals` 显式设为 `false`，阻止流水线在 pre-gate 阶段静默丢弃非零钩子信号。
   * `--pair-persist-unknown allow`: 允许未知持续性的对在影子模式中保留观测，避免在 pre-judge 阶段被 drop。
   * `--min-pool-usd-volume 0.0` 与 `--min-net-profit-usd 0.0`: 调低门槛以便记录边缘信号。
2. **影子规划器配置解耦 (`--plan-config`)**:
   * 在影子配置 JSON 文件中设置 `allow_hooked_v4 = true`，使规划器越过 `PlanPoolTypeHookedV4` 静态检查，令订单顺利推进至报价与利润评估阶段。
   * **严格保持实盘防护**: 实盘限制文件 `config/live_limits.engine.toml` 中的 `allow_hooked_v4 = false` 保持不变，生产环境严禁绕过。
   * **严禁虚构不支持配置**: `LivePlanConfig::UNIMPLEMENTED_KEYS` 明确禁止 `allowed_v4_hooks`、`effective_fee_hurdle` 等未实现键，传参将被严格拒绝（`from_json_strict` 报错），不得凭空猜测。
3. **未签名候选导出 (`--shadow-candidates-out`)**:
   * 启动参数指定 `--shadow-candidates-out <path>`，引擎将在影子模式下将完整报价与未签名候选导出为 JSONL 文件，供离线归因与诊断分析。

---

## 6. 冷冻快照存在性核对与独立 Primary 台账审计

将 6 条候选路线包含的 12 个执行腿事件与 11 个独立去重税缓存键与 Primary 台账 `primary_independent_exact_candidate_keys.json` 进行对照核验：

| 序号 | 提案缓存键 (Tax Cache Key) | 所属协议与接收方 | 冷冻快照状态 | 原始 Deficit (bps) | 计划器分类预期 | Primary 台账期望值 | 数值差值 (Diff) | 审计判定 |
| :---: | :--- | :--- | :---: | :---: | :---: | :---: | :---: | :---: |
| **1** | `0xc72c01aa...\|V4_POOLMANAGER\|0x8366...` | V4 (0x8366...) | **缺失** | `null` | `PlanTaxUnknown` | 缺失 | 0 | 完全匹配 |
| **2** | `0xc72c01aa...\|V2_PAIR\|0xec63...` | V2 (`0xec63...`) | **缺失** | `null` | `PlanTaxUnknown` | 缺失 | 0 | 完全匹配 |
| **3** | `0x56a98db1...\|V3_POOL\|0x0d3a...` | V3 (`0x0d3a...`) | **已存在** | `0.0` | `BaseTaxVerdict::Clear` | 已存在 | 0 | 完全匹配 |
| **4** | `0x56a98db1...\|V2_PAIR\|0xe533...` | V2 (`0xe533...`) | **已存在** | `100.0` | `BaseTaxVerdict::Nonzero` | 已存在 | 0 | 完全匹配 |
| **5** | `0x238e40b7...\|V4_POOLMANAGER\|0x8366...` | V4 (0x8366...) | **已存在** | `0.0` | `BaseTaxVerdict::Clear` | 已存在 | 0 | 完全匹配 |
| **6** | `0x9b23573b...\|V3_POOL\|0x1cd6...` | V3 (`0x1cd6...`) | **已存在** | `0.0` | `BaseTaxVerdict::Clear` | 已存在 | 0 | 完全匹配 |
| **7** | `0x9b23573b...\|V3_POOL\|0x9b97...` | V3 (`0x9b97...`) | **已存在** | `0.0` | `BaseTaxVerdict::Clear` | 已存在 | 0 | 完全匹配 |
| **8** | `0xc0f1a405...\|V4_POOLMANAGER\|0x8366...` | V4 (0x8366...) | **缺失** | `null` | `PlanTaxUnknown` | 缺失 | 0 | 完全匹配 |
| **9** | `0xc0f1a405...\|V3_POOL\|0xf501...` | V3 (`0xf501...`) | **缺失** | `null` | `PlanTaxUnknown` | 缺失 | 0 | 完全匹配 |
| **10** | `0x3df3644b...\|V3_POOL\|0x7d84...` | V3 (`0x7d84...`) | **缺失** | `null` | `PlanTaxUnknown` | 缺失 | 0 | 完全匹配 |
| **11** | `0x3df3644b...\|V4_POOLMANAGER\|0x8366...` | V4 (0x8366...) | **已存在** | `0.0` | `BaseTaxVerdict::Clear` | 已存在 | 0 | 完全匹配 |

* **总独立税键数**: 11 个（完全匹配，差值 $= 0$）。
* **快照已存在键数**: 6 个（覆盖率 $= 6 / 11 \times 100\% = 54.55\%$）。
* **快照缺失键数**: 5 个（缺失率 $= 5 / 11 \times 100\% = 45.45\%$）。
* **非零税率赤字发现**: 键 4（`0x56a9...|V2_PAIR|0xe533...`）录得明确非零税率赤字 `100.0 bps`（扣税 1.0%）。依据 `rh_plan/src/tax.rs`，即使该条目在快照中存在，也将被严格判定为 `BaseTaxVerdict::Nonzero`，阻断于 `PlanTaxNonzero`。

---

## 7. 退化判据审计与最终组装裁决

### 7.1 退化判据状态报告 (Degeneracy Audit)
1. **样本量退化检查 (Sample N Degeneracy)**:
   * 候选路线样本量集合: $\{59, 11, 5, 5, 5, 5\}$。
   * 最小样本量 $\min(n) = 5$。
   * 退化阈值 $n < 5$。
   * 判定状态: `NON_DEGENERATE`（所有 6 条候选路线 $n \ge 5$，无样本量退化）。
2. **除零与空集合退化检查 (Zero Denominator Degeneracy)**:
   * 候选路线总数 $= 6 > 0$。
   * 提案键数 $= 11 > 0$。
   * 执行腿事件数 $= 12 > 0$。
   * 判定状态: `NON_DEGENERATE`。

### 7.2 动态裁决语句拼装 (Rule 1 / Rule 2 / Rule 3 履约)

依据前述判据变量，最终裁决语句由计算值与枚举状态动态拼装输出如下：

```
NON_DEGENERATE_SAMPLE(all_n>=5, total=6); HOOKS(nonzero=3, zero=3); TAX_SNAPSHOT(missing=3, nonzero=1, clear=2); REJECTIONS(PASS_STATIC_GATES=2,PlanPoolTypeHookedV4=3,PlanTaxNonzero=1); SCOPE_STATUS(DATA_PROPOSAL_ONLY_NOT_RUNTIME_CERTIFIED)
```

**裁决总结说明**:
1. 6 条双池并行路线中，3 条路线（C1, C3, C5）首要阻断于非零 V4 钩子排除（`PlanPoolTypeHookedV4`）；1 条路线（C2）首要阻断于冷冻快照中录得的 100 bps 转移税赤字（`PlanTaxNonzero`）；其余 2 条路线（C4, C6）顺利通过全部静态门禁校验（`PASS_STATIC_GATES`）。
2. 通过静态门禁的 C4 与 C6，其链上流动性深度、Tick 窗口、动态 Gas 价格及净收益门槛（`minProfit`）在离线环境下属于 `LIVE_UNKNOWN` 参数，严格保持 `DATA_PROPOSAL_ONLY`，绝不推导为 `RUNTIME_CERTIFIED`。
3. 辅助记录器存在既有架构缺口：在 pre-gate 丢弃的信号不会进入 `OrderFlow`，故不会在 `engine_diag.jsonl` 中留下每订单记录。Primary 在后续影子实验中可利用 `--skip-hooked-signals false` 与 `allow_hooked_v4 = true` 组合保留诊断样本，以进行无实盘资金风险的深入前向观测。
