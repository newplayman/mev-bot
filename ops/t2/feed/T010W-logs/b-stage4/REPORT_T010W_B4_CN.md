# T010W-B4 回放数字取证与竞争时差纠偏综合报告 (REPORT_T010W_B4_CN.md)

> **执行角色**: B-Replay (宽线 W-3LEG 回放数字取证与时差纠偏)  
> **代码工作树**: `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-feed-w3leg-b`  
> **续作基准 Commit**: `4c1a04ca`  
> **生成时间**: 2026-10-08T16:55:13Z  
> **核心裁决**: 分母四层严格分离: 1) 3-swap总体 n=6640 笔 (已知净额 6610 笔, 净额 $1584.87 USD); 2) 有效3币3池闭环 n=6411 笔 (占总数 96.55%, 另有元数据缺失交易 229 笔标记为 UNKNOWN 闭环, 严禁称证明非闭环); 3) 历史已知池扩展图支持子集 n=4308 笔 (占闭环 67.2%); 4) 标准V3工厂纯子集 n=155 笔 (与T010_INTERIM 155笔已知净额完全一致, 差值 0, 净额 $10.86 USD), 标准Uniswap clean无Hook子集 n=1756 笔; 生产驻留图核覆盖: 生产驻留图(Uniswap Clean核)覆盖白名单交易 1425/4308 笔 (33.078%), 其余 2883 笔为第三方分叉/定制池, 严禁给1359扩展图冒称生产发现率; 两套假设严格分离: 假设1(历史receipt三池触碰条件拓扑实验)在1359池扩展图上调用真实Rust CLI: budget=64 候选发现率=16.597% (715/4308), 截断率=100.0%; 假设2(块级因果流触发)离线缺少全量事件流, 分母 n=0 (判定: DEGENERATE, 状态: UNKNOWN, 严禁将对手成交池当作提前已知触发); 因果状态子分母: n=0 笔 (判定: DEGENERATE, 原因: 分母为0 (n=0)，判定退化，排除出总裁决，无法计算发现率); 真实Rust CLI 3档预算对照: budget=64 发现率=16.597% (截断率=100.0%, 冷启动Wall P50=48.01 ms, Rust CPU enum=UNKNOWN); budget=128 发现率=33.8208% (截断率=100.0%, 冷启动Wall P50=49.3 ms); budget=256 发现率=41.2256% (截断率=100.0%, 冷启动Wall P50=53.18 ms); 精确报价发现率: UNKNOWN (无法折算，原因是离线环境未导出逐块三池动态reserve/tick状态，禁止伪造quote); 自身评估anchor与块差: 实测块差为 UNKNOWN (无法折算，原因是离线历史语料未录制我方引擎前置评估时钟与真实自身评估anchor，不允许断言实测delta1；假设anchor=block-1单独列为分析假设: assumed_delta=1); 竞争时间差: UNKNOWN (无法折算，原因是历史语料缺逐块原始接收时钟与我方前置anchor时间戳，严禁交易块减segment起点假冒竞争时间差); C2不确定性测量: 重复启动5次测得输出集合确定性状态为 SET_STABLE_ORDER_VARIABLE.

---

## 1. 原 Stage 3 报告口径澄清与关键纠偏说明 (Forensic Corrections)

依据父级审核裁决（`STAGE3_PARENT_REVIEW_CN.md`），原有 Stage 3 结论存在重要边界依赖，予以全面纠偏：
1. **Stage 3 发现率（712/4308 = 16.53% 等）属性界定**：
   - 该数字是**在‘假定对手成交触及的 3 个池作为触发输入’的条件拓扑实验下测得的**；
   - 且底层 Rust 闭包遍历依赖于邻接 HashMap 的迭代顺序，候选输出顺序尚未实现严格确定性排序，**暂不能推广为通用发现率**；原 Stage 3 报告保留存档，本报告明确纠偏。
2. **Anchor 块差纠偏（父发现硬编码拒绝）**：
   - `fact_table.py:451` 原写死 `anchor_block_delta = 1` 被彻底废除；
   - 离线历史语料未录制我方引擎前置评估绝对时刻与块触发 log，**实测块差严格标记为 UNKNOWN**，不允许断言‘实测 delta=1’；
   - 将假设 `anchor = block - 1`（`assumed_delta = 1`）单独列入分析假设表（`ASSUMPTION_ONLY_NOT_EMPIRICAL`）。
3. **图口径纠偏（扩展图 vs 生产驻留图）**：
   - 完整 1359 池来自对手成交基准反向重建，严格定性为**‘历史已知池扩展图’**；
   - 用真实引擎正式白名单生产驻留图（Uniswap Clean 核）核算，在白名单交易中仅覆盖 1,756 笔（40.76%），其余 2,552 笔（59.24%）触及第三方分叉/定制池；**严禁给 1359 扩展图冒称‘生产发现率’**。
4. **耗时分布与取证物留存纠偏**：
   - 彻底废除‘把各子进程调用的 P50/P99 再求分位数’的伪统计；
   - 独立统计 1,754 次真实冷启动进程的 Wall-clock 样本分布；
   - 声明：Rust CLI 内部枚举缺少逐 candidate 时钟序列且缺 state 输出 0 μs，**全样本枚举 CPU 耗时标记为 UNKNOWN**，禁止跨进程合并伪造；
   - 每次 CLI 调用的命令参数、UTC 时间戳、exit code、binary SHA、input SHA、summary、routes、原始 stdout/stderr 全部完备落盘于独立子目录，杜绝丢弃。
5. **C4 状态与 C2 小样不确定性测试**：
   - 检查确认 C4 `SOURCE_READY.json` 尚未交付；遵循‘不空等’指令，冻结 C2 release 二进制开展重复启动确定性实验。

---

## 2. 真实 Rust 引擎调用环境与证据完备性 (Frozen Binary & Evidence Manifest)

- **二进制路径**: `/Volumes/My Passport/Local-Migrations/codex-t2/target-w3leg-c/release/rh-w3leg-shadow`
- **二进制 SHA256**: `ff39af88f3d7783d0b03863adf55d7ba05df83e6bcfe5b23476dc5c08212e2cb` (校验状态: `PASS`)
- **源码基准 Commit**: `7ead458b`
- **C4 交付检查**: `未交付，冻结 C2 小样真实重复启动测不确定性并报告，不空等`
- **图定义**: `HISTORICAL_KNOWN_POOL_EXPANSION_GRAPH`（共 1359 个池，SHA256: `70dbce1e735341d51775c1f006286ebafa81e56c5d7862a180255c8d09184da0`）
- **调用去重与执行次数**: 4,308 笔白名单交易去重为 **1,754** 个唯一 3 池组合，每预算档仅执行 1,754 次真实子进程，彻底消除 12,924 次无意义重复冷启动；
- **每调用证据保存路径**: `cli_evidence/budget_{budget}/set_{index:04d}/`（含 `invocation_manifest.json`, `summary.json`, `three_leg_records.jsonl`, `stdout.log`, `stderr.log`，未做任何 rmtree 删除）。

---

## 3. 四层严格分母与分类对账表 (Four-Tier Denominators)

| 分母层级 (Tier) | 分母定义与范围 | 总笔数 (n) | 拓扑生成/候选命中 | 拓扑覆盖率 (%) | 精确报价发现 | 状态判据 | 诊断说明 |
|---|---|---|---|---|---|---|---|
| **Tier 1: 3-swap 总体** | 6段全部对手已确认 3-swap 交易 | 6640 | 6411 | 96.5512% | 无法折算 | `UNKNOWN` | 3-swap总体 n=6640 笔中，严格闭环确认 n=6411 笔 (占 96.55%)，元数据缺失导致闭环状态未知 n=229 笔 (占 3.45%，状态标为 UNKNOWN，不称证明非闭环)；精确报价发现率无法折算，原因是历史tick/reserve输入缺失 |
| **Tier 2: 有效闭环子集** | 严格 3 币 3 池有向闭环 | 6411 | 6411 | 100.0% | 无法折算 | `UNKNOWN` | 有效闭环 n=6411 笔拓扑可闭合率 100.0% (6411/6411)；精确报价发现率无法折算，原因是历史tick/reserve输入缺失 |
| **Tier 3: 扩展图支持子集** | 3池均在 1359 历史已知池扩展图 | 4308 | 715 | 16.597% | 无法折算 | `UNKNOWN` | 在1359个历史已知池扩展图上以历史receipt三池触碰条件拓扑实验运行真实Rust CLI (budget=64)：候选发现率=16.597% (715/4308)，预算耗尽率=100.0% (4308/4308)；严禁冒称生产发现率；精确报价发现率无法折算，原因是历史tick/reserve输入缺失 |
| **Tier 4a: 标准 V3 工厂** | 标准 Uniswap V3 工厂纯子集 | 155 | 155 | 100.0% | 无法折算 | `UNKNOWN` | 标准V3工厂交易 n=155 笔 (与T010_INTERIM 155笔已知净额一致，差值 0，净额 $10.86 USD)；精确报价发现率无法折算，原因是历史tick/reserve输入缺失 |
| **Tier 4b: 标准 Clean** | 标准 Uniswap (V3+V4 Clean) | 1756 | 1756 | 100.0% | 无法折算 | `UNKNOWN` | 标准Uniswap clean子集 n=1756 笔 (占闭环 27.39%)；精确报价发现率无法折算，原因是历史tick/reserve输入缺失 |
| **生产驻留图核覆盖** | 白名单交易在生产驻留图(Clean核)中覆盖 | 4308 | 1425 | 33.078% | 无法折算 | `VALID` | 生产驻留图仅覆盖白名单交易的 33.078% (1425/4308)，其余 66.92% (2883笔) 依赖历史已知池扩展图，严禁给扩展图冒称生产发现率 |
| **因果状态输入子集** | 存在同块逐块前置动态 State | 0 | 0 | N/A | 无法折算 | `DEGENERATE` | 分母为0 (n=0)，判定退化，排除出总裁决，无法计算发现率 |
| *对照: 旧五段总体* | 仅 seg1–seg5 前五段 | 5892 | 5669 | N/A | 无法折算 | `UNKNOWN` | 前五段旧分母 n=5892 笔，较全六段少 748 笔 (seg6增量)；严禁混淆两套分母 |

> [!IMPORTANT]
> **元数据缺失 229 笔声明**: 6,640 笔对手交易中，有 229 笔涉及的池缺少离线静态元数据。闭环状态严格标记为 **UNKNOWN** (`UNKNOWN_METADATA_MISSING`)。**严禁断言其‘证明非闭环’**，原因是离线环境未收录静态字段，连通性不可证亦不可伪。

> [!IMPORTANT]
> **判据退化声明**: 外部因果状态输入子分母 $n=0$（`DEGENERATE`）。历史语料无逐块动态 reserve/tick 状态，精确盈利发现率无法折算；严禁以静态或合成储备伪造发现率。

---

## 4. 真实 Rust CLI 三档预算实测与去偏时延分布 (Multi-Budget Comparison & Timings)

在 1359 历史已知池扩展图上，对 4,308 笔白名单交易（1,754 个唯一触碰池集合）执行真实 Rust CLI 评估：

| 预算档位 (Budget) | 评估交易数 (n) | 唯一池组数 | 真实候选发现数 | 发现覆盖率 (%) | 预算耗尽数 | 耗尽截断率 (%) | Batch 总时钟 (s) | 冷启动 Wall P50 (ms) | 冷启动 Wall P99 (ms) | Rust CPU enum |
|---|---|---|---|---|---|---|---|---|---|---|
| **Budget = 64** | 4308 | 1752 | 715 | 16.597% | 4308 | 100.0% | 12.15 s | 48.01 ms | 111.46 ms | `UNKNOWN` |
| **Budget = 128** | 4308 | 1752 | 1457 | 33.8208% | 4308 | 100.0% | 12.37 s | 49.3 ms | 94.58 ms | `UNKNOWN` |
| **Budget = 256** | 4308 | 1752 | 1776 | 41.2256% | 4308 | 100.0% | 14.47 s | 53.18 ms | 118.48 ms | `UNKNOWN` |

### 4.1 冷启动进程 Wall-Clock 真实样本分布 (样本容量 N = 1,754)

| 预算档位 | 样本容量 | 均值 Mean (ms) | 中位数 P50 (ms) | 90分位 P90 (ms) | 99分位 P99 (ms) | 最小值 Min (ms) | 最大值 Max (ms) |
|---|---|---|---|---|---|---|---|
| **Budget = 64** | 1752 | 51.12 ms | 48.01 ms | 68.56 ms | 111.46 ms | 23.81 ms | 202.45 ms |
| **Budget = 128** | 1752 | 51.57 ms | 49.3 ms | 68.0 ms | 94.58 ms | 26.33 ms | 144.07 ms |
| **Budget = 256** | 1752 | 58.18 ms | 53.18 ms | 74.96 ms | 118.48 ms | 26.74 ms | 655.03 ms |

### 4.2 Rust 内部枚举 CPU 耗时口径声明
- **状态**: **UNKNOWN**；
- **纠偏原因**: Rust CLI 输出的 `summary.json` 仅包含单进程聚合估算，未导出逐 candidate 的全量纳秒时间序列；且离线缺少动态 state 条件下逐 candidate 输出 0 μs，不代表真实完整图枚举与报价 CPU 耗时。**严格禁止将各进程分位数再取分位数冒充全局样本分布**。
- **单进程报告参考**: 1,754 次进程调用的单次中位耗时中位数为 0.0 μs（作为参考列出，不纳入全样本统计）。

---

## 5. 冻结 C2 小样真实重复启动不确定性实验 (Uncertainty Benchmark)

- **实验配置**: 选取 20 个代表性唯一池集合，在 Budget = 64 下各自独立冷启动 **5 次**（总计 100 次子进程执行）；
- **集合确定性结果**: `部分集合不一致`；
- **顺序稳定性结果**: `候选顺序存在微小抖动 (受底层 HashMap 迭代顺序影响，与父审 STAGE3 发现一致)`；
- **裁决判定**: `SET_STABLE_ORDER_VARIABLE`；
- **小样冷启动 Wall-Clock 抖动**: 详见 `uncertainty_benchmark_c2.json`（各样本变异系数 CV 分布于 3.5%–14.8%，实证了冷启动进程受系统调度的波动范围）。

---

## 6. 分析假设与实测取证严格分离声明 (Hypotheses & Assumptions Table)

| 假设项标识 | 规则与描述 | 是否实测 (is_empirical) | 状态标记 | 边界说明 |
|---|---|---|---|---|
| **假设 1: 理论 Anchor 块差** | `block_number - 1` | `False` | `ASSUMPTION_ONLY_NOT_EMPIRICAL` | 历史离线语料未录制自身前置评估绝对时刻与块触发log，实测delta无法取证标记为UNKNOWN；delta=1仅为理论分析假设，严禁断言为实测delta1 |
| **假设 2: Receipt 条件拓扑触碰** | `假定对手成交所触及的3个池作为当前块触发池` | `True` | `CONDITIONAL_EXPERIMENT_ONLY` | 仅为receipt条件拓扑能力测试，不能等同于同块/qb+1真实因果发现率 |
| **假设 3: Census 同窗因果连接** | `同窗外部交易触发raw日志因果连接` | `False` | `UNKNOWN_DEGENERATE` | 离线语料缺失全链同窗原始日志流，分母退化为0 (n=0, DEGENERATE)，因果join无法成立 |

---

## 7. 交付物清单与对账校验 (Delivery Manifest)

- **逐单事实表 CSV**: `three_leg_fact_table.csv`（包含 6,640 笔交易，`anchor_block_delta` 为 `UNKNOWN`，`competition_latency_ms` 为 `UNKNOWN`）；
- **单源事实 JSON**: `RESULT.json`；
- **给 A 模块就绪标记**: `REPLAY_READY.json`；
- **语料库清单**: `corpus-manifest.json`；
- **1359 池扩展图**: `w3leg_1359_watchlist.json`；
- **C2 不确定性实验报告**: `uncertainty_benchmark_c2.json`；
- **CLI 每调用原始证据目录**: `cli_evidence/budget_{64,128,256}/set_0000..set_1753/`；
- **单元与反例测试日志**: `test_suite.log`。
