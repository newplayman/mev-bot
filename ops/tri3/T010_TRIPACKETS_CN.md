# T010 3腿候选前向输入包与 Engine 执行能力边界审计报告

## 1. 任务背景与核心准则执行

本任务旨在基于已证的 `v3` 纯闭环数据，评估 3 腿候选（3 swaps, 3 distinct tokens, 3 distinct pools, non-hooked V3）的可执行前向输入包构造可行性，并审计当前 Engine 与合约执行器的能力边界。

执行过程中严格恪守以下底层准则：
- **事实为本与零粉饰**：不预先写死任何结论性句子，所有结论由计算变量动态拼装；明确接受「负结论」（例如元数据缺失导致合格候选为 0、执行器缺少 3 腿能力等事实），绝不粉饰。
- **禁止形容词替代计算**：所有结论必须附带精确数值与差值，无法折算处明确记录原因。
- **判据退化自动识别**：样本量 $n < 3$ 或分母趋于 0 的样本显式标记为 `DEGENERATE`，排除出最终优选裁决。
- **只读测量与零执行**：批请求计划仅作为只读离线设计，绝不向网络/RPC 发送真实请求，不修改 Engine 源码或部署配置。

---

## 2. 基础数据普查守恒核验

### 2.1 输入源与哈希
- **基础全量切片路径**：`/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T010_seg6_extraction/basis_final_six_segments.jsonl`
- **SHA256**：`52964ed7e507003005cb3083af2a944a67519f7f2ec80f864c6011bf20924ed5`
- **本地 Watchlist 路径**：`/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T007b_shadowinputs/extended_watchlist.json`
- **SHA256**：`0c467af3dfb756fd23e5faec2bc82938482d14f7d78ff9345342ea6a7b5d98da`

### 2.2 守恒统计与差值核算
从 14,459 行切片数据中，筛选满足以下判据的纯 V3 闭环候选：
- `swap_count == 3`
- `venue_combo == "v3"`
- `len(set(pools)) == 3`
- `len(set(tokens)) == 3`
- `touches_hooked == False`

| 指标项 | 预期基准值 | 脚本实测值 | 差值（实测 - 基准） | 判据状态 |
| :--- | :--- | :--- | :--- | :--- |
| **匹配候选笔数** | 1,914 笔 | 1,914 笔 | 0 | 完全守恒 |
| **已知净收益笔数** | 1,908 笔 | 1,908 笔 | 0 | 完全守恒 |
| **未知净收益笔数** | 6 笔 | 6 笔 | 0 | 完全守恒 |
| **已知净收益总和** | 302.79009375049 USD | 302.79009375048935 USD | $-6.25 \times 10^{-13}$ USD | 浮点机度守恒 |
| **负净收益笔数** | -- | 15 笔 | -- | 真实统计入账 |
| **负净收益总和** | -- | -1.54216892415 USD | -- | 不截断不隐匿 |
| **对手采样窗口** | 22.643017 小时 | 22.643017 小时 | 0.000000 小时 | 完全吻合 |

> [!NOTE]
> 对手在 22.643017 小时内的收益为对手观测收益，**对手收益 $\neq$ 我方预期收益**。

---

## 3. 候选闭环提取、去重与元数据完整性审计

### 3.1 去重与分组统计
在 1,914 笔交易中，按 `(sorted(pools), sorted(tokens))` 进行唯一性去重，共聚合出 **786 个** 独立的 3 腿闭环候选组合。

### 3.2 元数据完整性判据与「缺 spacing 不猜」
生成可供 CLI 直接消费的 shadow watchlist 输入副本，硬性要求每个候选必须具备完整元数据：
- `token0`（合约地址）
- `token1`（合约地址）
- `fee`（费率）
- `tick_spacing`（Tick 间距，**严格从实际 pool_details 或 local watchlist 提取，缺 spacing 绝不臆测**）

### 3.3 审计发现（负结论事实）
- 在 786 个组合中，涉及的 402 个唯一池中：
  - `token0`、`token1` 完整率：100%（402/402）
  - `fee` 完整率：100%（402/402）
  - `tick_spacing` 完整率：**0.00%（0/402）**
- **原因分析**：Uniswap V3 池元数据在当前 `extended_watchlist.json` 和 `basis_final_six_segments.jsonl` 的 `pool_details` 中均未记录 `tickSpacing`/`tick_spacing`（字段为 `null` 或未提供，该字段仅在 V4 池中捕获）。
- **裁决执行**：
  - 依据明确规则：**「选无可支持则0并UNKNOWN，不造inputdata」**。
  - 合格候选数量：`0`。
  - 状态裁决：`UNKNOWN_MISSING_METADATA`。
  - 绝不凭空编造假输入包数据，关联全部 1,914 笔原交易哈希导出至 `original_tx_hashes.json`，供独立核验。

---

## 4. 潜在高净收益候选组合的数值排除分析

虽然因 `tick_spacing` 全局缺失导致所有候选均无法直接生成输入副本，但对净收益最高的前 5 个候选组合进行多维量化竞争度与退化审计：

| 排名 | 候选池组合（前缀缩写） | 笔数 $n$ | 已知收益 (USD) | 对手 From 数 | 竞争分散度 | 负收益笔数 | 判据退化 / 排除原因 |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **#1** | `0x6bbaaa39... / 0x9b977d50... / 0xcec34dbf...` | 2 | 28.1468 | 2 | 1.0000 | 0 | `DEGENERATE_SAMPLE (n=2 < 3)`；`METADATA_INCOMPLETE (3 pools lack spacing)` |
| **#2** | `0xed50bdee... / 0xf2a0be59... / 0xfae65eaa...` | 1 | 19.3803 | 1 | 1.0000 | 0 | `DEGENERATE_SAMPLE (n=1 < 3)`；`METADATA_INCOMPLETE (3 pools lack spacing)` |
| **#3** | `0x3319caf9... / 0x52e65b17... / 0x9cd74d59...` | 1 | 12.6750 | 1 | 1.0000 | 0 | `DEGENERATE_SAMPLE (n=1 < 3)`；`METADATA_INCOMPLETE (3 pools lack spacing)` |
| **#4** | `0x5c0eaa89... / 0x8fb93015... / 0xfae65eaa...` | 1 | 12.3111 | 1 | 1.0000 | 0 | `DEGENERATE_SAMPLE (n=1 < 3)`；`METADATA_INCOMPLETE (3 pools lack spacing)` |
| **#5** | `0x16679e2a... / 0x34f73f48... / 0x40521592...` | 13 | 10.2973 | 13 | 1.0000 | 0 | `HIGH_COMPETITOR_COUNT (13对手/13笔，高度分散竞逐)`；`METADATA_INCOMPLETE` |

> [!WARNING]
> 绝不能仅凭 $n$ 小（如 $n=1$ 或 $n=2$）判定为「低竞争」，因为 $n < 3$ 属于偶发退化样本（`DEGENERATE`）；而 $n=13$ 时竞争者地址多达 13 个（分散度 100%），证明其属于完全公开且激烈竞逐的公共路径。

---

## 5. Engine 源码比对与 Executor 路径能力边界

### 5.1 源码文件与 SHA256 锚点
1. **Engine 3 腿测算源码**：`/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T028_engine_source/tri_runner.rs`
   - **SHA256**：`14fa56bd5532769dd13dc22c7b505d56e053b53368a4e9b7df7a0e86666787b6`
   - **Quote 闭包关键实现**：
     - `Line 120`：`build_token_graph(&pool_metas, v2_fee_table, 3)` 构建 3 腿代币拓扑图；
     - `Line 200`：`enumerate_cycles(&self.graph, &meta, &self.bases, 3, self.config.max_cycles_per_pool)` 穷举 3 腿环路；
     - `Line 216-260`：状态完整性检查（本地 tick window、价格引用、底池状态）；
     - `Line 310`：`best_size_with_deadline(...)` 基于本地 Tick 窗口执行 3 腿网格精准报价；
     - `Line 348-376`：组装 `TriDecisionRecord` 输出决策。
   - **能力定级**：`IMPLEMENTED_LOCAL_QUOTE_CLOSURE`（具备本地 3 腿 Quote 闭包计算能力）。

2. **On-Chain Executor 源码**：`contracts/ArbExecutorV2.sol`
   - **SHA256**：`1ea5f71b909ffb7a855c8cf435dbe607a64befcafa5a2eba78dcc36e6f9b86bd`
   - **架构约束**：
     - `ArbPlan` 结构体仅支持 2 条腿：`bytes legA; bytes legB;`
     - 执行入口仅有 `executeArb(ArbPlan)` 与 `executeArbGuarded(ArbPlan, PoolGuard[])`；
     - 链上无 3 腿原子路由执行器，不存在 3 腿 `executeArbTriangular` 选择器。
   - **能力定级**：**`PLANNED_MISSING_EXECUTOR_CAPABILITY`**。

3. **Engine 执行器调度**：`rh_engine/src/runner.rs`
   - **SHA256**：`74fe3bd933278da6542bc4bd88a0aa13532374e18cb1b445debeb4011b47fd81`
   - 调度流水线仅适配向 `ArbExecutorV2` 组装双腿 `ArbPlan` 订单。

### 5.2 边界审计结论
- **严禁标记 CERTIFIED**：虽然 Engine 在算法与本地状态层已实现 3 腿 Quote 测算，但合约层完全缺乏 3 腿执行能力。
- **fill call 裁决**：`PLANNED_MISSING_EXECUTOR_CAPABILITY`。

---

## 6. Readonly 相同 Hash 3×6 Getter 批请求计划

针对 3 腿闭环候选（3 pools: $P_1, P_2, P_3$），构建无需网络执行的纯离线批请求计划（共 24 个 RPC 调用）：

### 6.1 底池状态只读调用（$3 \times 6 = 18$ 个 State RPC）
每个池执行 6 项标准 Uniswap V3 Getter：
1. `slot0()`：选择器 `0x3850c777`（获取 sqrtPriceX96、tick 等）
2. `liquidity()`：选择器 `0x1a684256`（获取当前池流动性）
3. `fee()`：选择器 `0xddca3f43`（获取池费率）
4. `tickSpacing()`：选择器 `0xd0c93a7c`（获取 Tick 步长）
5. `token0()`：选择器 `0x0dfe1681`（获取 token0 地址）
6. `token1()`：选择器 `0xd21220a7`（获取 token1 地址）

### 6.2 区块头与链状态调用（6 个 Header/Chain RPC）
7. `eth_getBlockByNumber("latest", false)`：确保快照区块一致性
8. `eth_chainId`：链 ID 校验
9. `eth_gasPrice`：Gas 基础报价
10. `eth_feeHistory`：EIP-1559 费用历史
11. `eth_syncing`：节点同步状态
12. `net_version`：网络版本

**网络执行约束**：`network_execution_performed = False`（纯静态批计划模板导出至 `readonly_batch_plan.json`）。

---

## 7. 测试套件验证结果

配套测试位于 `tests/test_t010_tripackets.py`，全部 8 项测试均通过：
- `test_closed3graph_and_bidirectional_routes`：验证 3 代币 3 池闭环图及顺时针/逆时针路径生成；
- `test_poolduplicate_rejection`：验证池重复样本的严格剔除；
- `test_unknown_fee_and_spacing_strictness`：验证缺 fee/spacing 绝不猜测的强校验；
- `test_native_vs_wrapped_address_differentiation`：验证 WETH（`0x82af...`）与原生 ETH（`address(0)`）的显式区分；
- `test_negative_net_retention`：验证负收益笔数及金额不截断保留；
- `test_source_support_vs_code_string_distinction`：验证 Quote 闭包支持与 Executor 3 腿能力缺失的严格区分；
- `test_readonly_batch_plan_rpc_count_and_no_network`：验证 18 State + 6 Chain RPC 调用总量与零网络执行约束；
- `test_conservation_of_real_census`：验证真实 1,914 笔数据及 302.79009375049 USD 的守恒。

---

## 8. 输出工件清单（OUT_DIR）

工件输出目录：`/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T010_tripackets`

1. `candidate_summary.json`：全量守恒数据、786 个闭环组聚合统计及 Top 候选排除数值原因；
2. `original_tx_hashes.json`：全部 1,914 笔原交易哈希按分组完整导出；
3. `readonly_batch_plan.json`：18 state + 6 header/chain RPC 只读请求批计划；
4. `engine_boundary_audit.json`：Engine 与 Executor 源码比对及能力边界审计；
5. `status.json`：汇总状态、差值与执行器能力判定。
