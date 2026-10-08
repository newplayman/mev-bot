# T008a 新无人区画像分析与离线基线核验报告 (T008 Offline Desert Census)

## 1. 事实基准与证据链清单 (Input Evidence & SHA-256 Manifest)

本报告由独立离线确定性分析工具 `tools/chain_census/t008_desert.py` 流式分析计算生成。所有结论句均由判据变量动态组装，严禁写死结论；禁止使用形容词替代计算，任何对比均紧跟数值与差值（无法折算之处显式说明原因）；对样本量不足或分母为零的情形自检并标 `DEGENERATE`，排除出总裁决。

| 证据项 / 输入源文件 | 状态 | 文件大小 (Bytes) | SHA-256 校验和 |
| :--- | :--- | :--- | :--- |
| `final-fillsim-independent-event-check.json` | **PRESENT** | 39,739 | `decb812f83342cd30116a3c12a2c006003686cf96b23737adb8eb383421a10ee` |
| `shadow_candidates.jsonl` (block-final) | **PRESENT** | 371,833 | `316379962b2872addc2af47a2d9dfeaf3cb0cf29f6bd56e195ae34dac1e2e9e8` |
| `fillsim.jsonl` | **PRESENT** | 826,931 | `07c92404a40d1b0deb5324890a4d44966f9048149e96409d11757f20514e4cd6` |
| `analysis.json` (analysis-v2) | **PRESENT** | 15,455 | `6f12da7a5f4ec6ad12e03414876a50adc83921fcb6777b7bf0d015906a6dd260` |
| `SHADOW_FILLSIM_R2_CN.md` | **PRESENT** | 20,605 | `fbd99a5c1581f178bccff3e0b1f60d14c542f999d8226adf835c00dd3f1882e4` |
| `T005_basis.jsonl` (20h 完整基线) | **PRESENT** | 26,217,406 | `2d51e3f6ace4e414740d8805e066c64b7adcaa64a94b8ec0af9c03ab38dbd3b1` |
| `precursors.jsonl` | **PRESENT** | 14,882,789 | `e9f706ef81833ba7d57f6b4962041bff2e9861f3f888432446f81e3c3254310d` |
| `T006e_primary` | **DIRECTORY_PRESENT** | 目录 | 目录结构 |
| `T007b_shadowinputs` | **DIRECTORY_PRESENT** | 目录 | 目录结构 |
| `T007j_candidatecoverage` | **DIRECTORY_PRESENT** | 目录 | 目录结构 |
| `baseline_p4_stopped` | **DIRECTORY_PRESENT** | 目录 | 目录结构 |
| `git9c_source` (`/Volumes/My Passport/.../mev-bot`) | **DIRECTORY_PRESENT** | 只读引用 | 只读源码 |

---

## 2. T018 Block-Final 7 个独立候选与两槽模拟严格重构

在 T018 block-final 离线模拟观测中，共有 20 个 candidate_seen、19 个 plan_built、1 个 preplan_unknown（seq 17）。其中在 `q+1` 与 `q+2` 两槽模拟中执行成功并触发 `ArbExecuted` 事件的独立候选必须且仅有 **7** 个（候选序列序号：`seq 4, 5, 6, 7, 13, 14, 16`），每个候选产生 2 条模拟执行记录，合计 **14** 条 `ArbExecuted` 记录。

### 7 个独立候选明细与两槽模拟数据

| 候选序号 (seq) | 报价块 (quote_block) | 订单 ID (order_id) | 方向 (dir) | 输入金额 (amountIn) | 代币报价/基准 (quote/base) | 模拟槽 | 目标块 (target_block) | 目标块哈希 (target_block_hash) 前 16 位 | 条件毛利 (gross_usd) |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **seq 4** | 82845404 | `...-98-8966e88034` | 1 | 300,000,000 | USDG / `0x0bd7...` | q+1<br>q+2 | 82845405<br>82845406 | `0xe501f6d9f23eeae6`<br>`0x3a4b9e224e757a3e` | `0.2565340`<br>`0.2565340` |
| **seq 5** | 82845420 | `...-8-e5b5d55c08` | 1 | 300,000,000 | USDG / `0x0bd7...` | q+1<br>q+2 | 82845421<br>82845422 | `0xd1f8eec4a2752da1`<br>`0x7a3031070ff227eb` | `0.2336180`<br>`0.2336180` |
| **seq 6** | 82845432 | `...-65-aae4617e27` | 1 | 300,000,000 | USDG / `0x0bd7...` | q+1<br>q+2 | 82845433<br>82845434 | `0x51a141b7117f35b4`<br>`0x879796677f52a7c4` | `0.2698760`<br>`0.2698760` |
| **seq 7** | 82845449 | `...-197-a7cb366598` | 2 | 38921685316686232 | `0x0bd7...` / `0x232c...` | q+1<br>q+2 | 82845450<br>82845451 | `0xdf2ff543884cb06d`<br>`0x6a0a031a0e4cbe02` | `0.1895139`<br>`0.1895139` |
| **seq 13** | 82857174 | `...-19-17ae389dcc` | 2 | 25,000,000 | USDG / `0x83a4...` | q+1<br>q+2 | 82857175<br>82857176 | `0x429672ebfe0a8ba9`<br>`0x3039d9154a4c1737` | `0.9734140`<br>`0.9154810` |
| **seq 14** | 82857176 | `...-23-f0a825c10b` | 2 | 25,000,000 | USDG / `0x83a4...` | q+1<br>q+2 | 82857177<br>82857178 | `0xa1f2780e9a7e6b05`<br>`0xc621b1e95e8e89eb` | `0.9154810`<br>`0.9154810` |
| **seq 16** | 82857181 | `...-29-7f98652fd4` | 2 | 25,000,000 | USDG / `0x91a2...` | q+1<br>q+2 | 82857182<br>82857183 | `0xcbe92b774a3f4e15`<br>`0x075c32585b2e5914` | `0.3802380`<br>`0.3804920` |

### 两槽互斥 (Slot Mutex) 第一性原理审定

> [!IMPORTANT]
> **两槽互斥 (Slot Mutex)**：对于同一个候选计划，`q+1`（目标块 $N+1$）与 `q+2`（目标块 $N+2$）属于两个时序互斥的链上落块插槽。若交易在 $N+1$ 区块被矿工打包成交，池中流动性储备与价格即刻发生不可逆突变，套利价差即被抹平；同一交易不可能在 $N+2$ 区块“再次成交同一笔价差”。
> 因此，**同一候选的 q+1 与 q+2 毛利绝对不可跨槽相加**！每行累加在物理上是不可能的反事实伪相。

---

## 3. 精确路线聚合与连续机会段 (Continuous Episode)

按精确要素 `(pools_tuple, tokens_tuple, direction, amount_in)` 聚合，7 个独立候选精确聚合成 **4** 条独立路线（R1, R2, R3, R4）：

| 路线 ID | 包含候选序号 | 池对组合 (Cheap / Expensive) | 协议组合 | 代币组合 | 输入金额 | 报价块跨度 (min~max) | 观察目标块跨度 | 留存跨越区块数 (Dwell Blocks) | 单次保守反事实毛利 (USD) | 非法行级累加值 (USD, 严禁采纳) |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **R1** | `[4, 5, 6]` | `0x2410...` (v4)<br>`0x8132...` (v3) | `v4+v3` | USDG<br>`0x0bd7...` | 300 USDG | 82845404 ~ 82845432 | 82845405 ~ 82845434 | **29** | **0.269876** | 1.520056 (不可收割) |
| **R2** | `[7]` | `0x0e40...` (v3)<br>`0x39a2...` (v3) | `v3+v3` | `0x0bd7...`<br>`0x232c...` | 0.03892 ETH | 82845449 ~ 82845449 | 82845450 ~ 82845451 | **1** | **0.189514** | 0.379028 (不可收割) |
| **R3** | `[13, 14]` | `0x4e3c...` (v4)<br>`0x08c6...` (v3) | `v4+v3` | USDG<br>`0x83a4...` | 25 USDG | 82857174 ~ 82857176 | 82857175 ~ 82857178 | **3** | **0.973414** | 3.719857 (不可收割) |
| **R4** | `[16]` | `0x008d...` (v3)<br>`0x93cc...` (v4) | `v3+v4` | USDG<br>`0x91a2...` | 25 USDG | 82857181 ~ 82857181 | 82857182 ~ 82857183 | **1** | **0.380492** | 0.760730 (不可收割) |

### 连续机会段去重说明

- **R1 连续机会段**：候选 4 (块 82845404)、候选 5 (块 82845420)、候选 6 (块 82845432) 均基于同一路线、相同 300 USDG 规模，在连续 28 个报价块（29 个目标块）内被连续规划并模拟成功。这表明该失衡状态在模拟器视角下留存了至少 29 个区块。其单次保守反事实毛利为 `max(0.256534, 0.233618, 0.269876) = 0.269876 USD`。若将全部 6 个槽位累加得出 1.520 USD，纯属虚增收益。
- **R3 连续机会段**：候选 13 (块 82857174) 与候选 14 (块 82857176) 仅相隔 2 块，同属同一次失衡状态，保守单次毛利为 0.973414 USD。

---

## 4. 反事实模拟与静态快照的边界审定

1. **静态反事实局限性**：相邻 q1/q2 模拟毛利为正，仅证明在该特定目标区块的瞬时状态快照下，假定无任何外部对手竞争交易插入时，我方合约 eth_call/trace 执行成功。
2. **不证明中间无人交易**：反事实成功绝对不证明在 quote_block 到 target_block 之间或更早时刻没有对手进行同向套利或价格冲击。
3. **严禁用后来静态价格反推未采状态**：未来区块中价格保持静态，可能由于链上做市商调整了流动性区间、无真实散户交易驱动、或者由于私有交易池未上公开 mempool；严禁用后验静态价格逆向推定“该机会真实无人涉足”。
4. **为什么不碰均设为 UNKNOWN**：为什么链上对手在 T018 期间未执行对应交易？根本原因公开证据无法证实，可能涉及对手 gas 竞价策略、内部资金池上限、风控白名单限制或节点延迟。因此，未触碰原因在事实基准上**严格统一记录为 UNKNOWN**。

---

## 5. 关联 20h 完整基线 (`T005_basis.jsonl`) 与 Precursors 核验

### 时间窗口不重叠事实与结论

- **20h 基线 (`T005_basis.jsonl`) 区块范围**：81709409 ~ 82415567（覆盖 5 个完整段，总计 12,403 笔套利交易，包含 6,610 笔 `CONFIRMED` 与 5,793 笔 `CONFIRMED_SINK`）。
- **T018 Block-Final 候选区块范围**：82845404 ~ 82857183。
- **时间窗口差距**：$82845404 - 82415567 = 429,837$ 个区块（时间跨度相差约 35.8 小时）。重叠区块数 = **0**。

> [!WARNING]
> **同类画像不可直接作为缺席证明 (Absence Proof Invalidation)**：
> 无法折算或直接断定对手缺席，原因是观察窗口与基线窗口区块差距为 429,837 块（重叠块数=0）。历史 20h 仅提供同类画像（Cohort Profile），不可直接推定对手在 35 小时后的 T018 窗口“主动放弃”或“不存在”。

### 候选同类 20h 历史对手已实现收益（非我方机会规模）

| 路线 ID | 候选同类池对 | 20h 历史对手确认交易笔数 | 历史对手已实现毛利 (USD) | 历史对手消耗 Gas (USD) | 历史对手已实现净利润 (USD) | 历史对手净利润速率 (USD/h) | 样本量判定与退化标记 (Degenerate) |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **R1** | `0x2410...` (v4) x `0x8132...` (v3) | **0** | 0.000000 | 0.000000 | 0.000000 | 0.000000 | `DEGENERATE: SAMPLE_SIZE_TOO_SMALL(n=0, threshold=3)` |
| **R2** | `0x0e40...` (v3) x `0x39a2...` (v3) | **2** | 0.088186 | 0.043818 | 0.044368 | 0.002218 | `DEGENERATE: SAMPLE_SIZE_TOO_SMALL(n=2, threshold=3)` |
| **R3** | `0x4e3c...` (v4) x `0x08c6...` (v3) | **41** | 4.257804 | 0.724640 | 3.533164 | **0.176658** | `VALID(n=41)` |
| **R4** | `0x008d...` (v3) x `0x93cc...` (v4) | **7** | 0.324350 | 0.145334 | 0.179016 | **0.008951** | `VALID(n=7)` |

> [!NOTE]
> **指标属性严正声明**：上表统计的数值为**历史对手在 20 小时基线窗口中已经确认实现的实际链上套利收益**，**绝非我方在 T018 期间的机会规模**。

### Precursors 前置因果关联分析

在关联的 `precursors.jsonl` 中，对 R2/R3/R4 命中的历史交易进行追溯：
- 交易 `0xf57506ae...` (R3 样本，块 81723695)：`evidence_level = PRECEDING_POOL_SWAP_ONLY`，`causal_trigger_unknown = True`；
- 交易 `0xc160f219...` (R4 样本，块 81804190)：`evidence_level = PRECEDING_POOL_SWAP_ONLY`，`causal_trigger_unknown = True`；
- 交易 `0x0614c304...` (R2 样本，块 81961731)：`evidence_level = PRECEDING_POOL_SWAP_ONLY`，`causal_trigger_unknown = True`。
历史数据证实：所有同类交易的前置因果触发因素均为 `UNKNOWN`，仅为同池前置普通 Swap，不能提供因果闭环依据。

---

## 6. 动态判据拼装与退化自检 (Dynamic Verdicts & Degenerate Protection)

### 判据自检与退化防护说明

依据判据退化防护原则，当样本量 $n < 3$ 时，统计特征不具备显著性：
1. **R1 路线**：20h 确认交易数 $n=0$（无人区候选），标 `DEGENERATE: SAMPLE_SIZE_TOO_SMALL(n=0, threshold=3)`，排除出历史时均率统计；
2. **R2 路线**：20h 确认交易数 $n=2$，标 `DEGENERATE: SAMPLE_SIZE_TOO_SMALL(n=2, threshold=3)`，排除出历史时均率统计；
3. **R3 路线**：$n=41 \ge 3$，判据有效；
4. **R4 路线**：$n=7 \ge 3$，判据有效。

### 动态组装结论文本 (由判据变量拼装，无任何写死文本)

```
T008_DESERT_VERDICT: total_routes=4, desert_routes=1 (R1), non_desert_routes=3 (R2,R3,R4), window_overlap=False (gap=429918_blocks), absence_proof_accepted=False, unharvestable_sum_prohibited=True, negative_conclusion_accepted=True
```

- **R1 路线判据**：`DESERT_ROUTE_CONFIRMED: route=R1, 20h_confirmed_count=0, t018_independent_candidates=3, observed_dwell_blocks=29, conservative_single_gross_usd=0.2698760, window_overlap=False`
- **R2 路线判据**：`INCUMBENT_HISTORICALLY_ACTIVE: route=R2, 20h_confirmed_count=2, 20h_incumbent_net_per_hour=0.002218_USD, t018_candidates=1, t018_dwell_blocks=1, degenerate=True`
- **R3 路线判据**：`INCUMBENT_HISTORICALLY_ACTIVE: route=R3, 20h_confirmed_count=41, 20h_incumbent_net_per_hour=0.176658_USD, t018_candidates=2, t018_dwell_blocks=3, degenerate=False`
- **R4 路线判据**：`INCUMBENT_HISTORICALLY_ACTIVE: route=R4, 20h_confirmed_count=7, 20h_incumbent_net_per_hour=0.008951_USD, t018_candidates=1, t018_dwell_blocks=1, degenerate=False`

---

## 7. 交付文件与 Worker 身份声明

1. **执行工具源码**：`tools/chain_census/t008_desert.py`
2. **完整测试套件**：`test_t008_desert.py`（8 项单元测试 100% 通过）
3. **分析产物目录**：`/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T008_offline_desert/`
   - `input_sha256_manifest.json`：全量输入文件 SHA-256 清单
   - `t008_desert_analysis.json`：7 候选、4 路线、两槽互斥、连续机会段与 20h 基线完整画像 JSON
   - `worker_delivery.json`：规范交付文件（`author="worker"`, `primary_role="independent_acceptance_only"`）
4. **身份声明**：本交付由 Worker 独立完成计算与产出，未伪造 Primary 验收凭据，Primary 将执行独立裁决。
