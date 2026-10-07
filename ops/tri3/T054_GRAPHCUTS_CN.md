# T054 全图拓扑与运行时静态能力割集普查报告

## 1. 任务背景与普查目标

本普查任务（T054）旨在针对 Arbitrum/EVM 多协议套利引擎中的全图拓扑机会空间（Wide-Graph Topology），基于 Rust 生产引擎源码（`rh_tri/src/graph.rs`、`rh_tri/src/cycle.rs`、`rh_engine/src/tri_runner.rs`、`rh_quote/src/leg_quote.rs`）中的**显式静态过滤规则（Static Explicit Source Filters）**，系统性评估拓扑机会在不同割集（Capability Cuts）下的结构性萎缩情况。

区别于前序 T052 的全图纯拓扑环枚举与 T031 的严格现金流白名单，本普查执行以下核心核验：
1. **独立重算 Worker 拓扑指标**：独立复算全图 493 个代币三角形（Distinct Token Triangles）与 263,189 个物理池环乘积（Pool Cycle Multiplicity），拒绝盲信与复制。
2. **静态能力割集重构**：按协议 venue 支持、Hook 排除、动态费率剔除、Base Anchor 锚点约束及 Focus 白名单逐层拆解。
3. **识别 Hook 元数据不确定性**：区分明确无 Hook（`0x0` 原生零地址）、存在 Hook、格式畸变（Malformed）以及缺失（`None` / Absent），明确 `None` 不能等同于零地址。
4. **拓扑能力与运行时状态严格解耦**：静态边存在仅代表拓扑搜索空间，无法证明链上调用有效性、深度流动性、动态费率解析或 gas 盈利能力（`GAS_EV_UNKNOWN`）。

---

## 2. 输入源清单与校验摘要（Formal Input Manifest）

所有输入数据通过只读方式挂载与解析，SHA256 如下：

| 数据源类型 | 文件路径 | SHA256 校验和 | 规模 |
| :--- | :--- | :--- | :--- |
| 正式输入池元数据 | `ops/t2/feed/T002-capture/formal-inputs.jsonl` (line 3) | `60a731a11c27353765ef7644ea5181cadbba0b7ae5fd912c2b34c1909ac816bb` | 3,023 池 |
| 现金流白名单 | `ops/t2/census/T031_focus_inputs/tri3_focus_watchlist.json` | `5c6e8eaef6022e0e4c6c59b207559fa77237330752b07df13eb9e0f10cb99df8` | 1,080 池 |
| T052 Worker 报告 | `ops/t2/census/T052_widegraph/t052_widegraph_primary.json` | `1da92821df26ef539d99723ba6ecbdfef6f368bb30d9313cb90ce9c20a8db02b` | 3,413 池 |
| 源码快照 (Tar) | `ops/t2/census/T051_build_inputs/source_snapshot.tar` | `d72986df9568d4076707f152d1264c91f092301548a803a62867ef54972e3be4` | 源码基线 |
| 合并去重全集 | 内存归一化 Union Catalog | 独立合并校验，冲突数 = 0，格式错误 = 0 | 3,413 池 |

---

## 3. Worker 拓扑指标独立复算裁决（Independent Recalculation）

根据第一性原理图论算法，从底层 `formal_pools` 与 `focus_pools` 重新构建无向代币邻接图与拓扑环，严格重新计算无界物理池乘积 $\sum N_{AB} \times N_{BC} \times N_{CA}$：

```
[recalculation_verdict]: RECALC_VERIFIED: primary recalculated cycles=263189, worker cycles=263189, diff=0; triangles=493 vs 493, diff=0.
```

- **代币三角形数（Distinct Token Triangles）**：复算值 = 493，Worker 报告值 = 493，数值差 = 0；
- **物理池循环总数（Exact Pool Cycles Multiplicity）**：复算值 = 263,189，Worker 报告值 = 263,189，数值差 = 0；
- **裁决结论**：完全吻合（0 偏差），独立复算证实了拓扑计数的一致性。

---

## 4. 全图池元数据分类守恒普查（Count Conservation Census）

针对合并后的 3,413 个物理池，执行互斥分类，分类总数严格守恒：

### 4.1 Hook 元数据状态分布
- **NATIVE_ZERO** (`hooks == 0x0000000000000000000000000000000000000000`)：2,446 池（确认无 hook 的 Uniswap V4 池）
- **HOOK_PRESENT** (`hooks != 0x0` 且为合法 20 字节地址)：164 池（包含明确 hook 逻辑的 Uniswap V4 池）
- **NOT_V4**（Uniswap V2 / V3 / Ramses / Pancake 等协议）：803 池（非 V4 池无 hook 机制）
- **UNKNOWN_ABSENT** (`hooks is None`)：0 池
- **MALFORMED**（格式畸变）：0 池
- **总和检验**：2446 + 164 + 803 + 0 + 0 = 3,413 池（守恒误差 = 0）

### 4.2 费率元数据状态分布
- **STATIC_KNOWN**（静态已知费率，`fee < 1000000` 且无动态位）：3,340 池
- **DYNAMIC_FLAG**（动态费率标志位，`fee & 0x800000 != 0`）：73 池
- **UNKNOWN_OR_MISSING**（费率缺失）：0 池
- **总和检验**：3340 + 73 = 3,413 池（守恒误差 = 0）
- **关联事实发现**：经全量核验，所有 73 个带有 `DYNAMIC_FLAG` 的池子，其 Hook 状态 100% 属于 `HOOK_PRESENT`（非零 Hook），无一例外。

---

## 5. 静态能力割集与结构性萎缩（Capability Cuts & Shrinkage）

基于 Rust 引擎源码中的显式规则重构各子图拓扑，量化各割集相对全图基线的差值与萎缩比率：

| 割集场景标识 | 过滤场景描述 | 池数量 (diff) | 交易对数 (diff) | 代币三角形 (diff) | 物理池环数 (diff) | 环数萎缩率 | 退化标记 |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **S0_full_widegraph** | 全图纯拓扑基线（无任何过滤） | 3,413 (0) | 947 (0) | 493 (0) | 263,189 (0) | 0.00% | 正常 |
| **S1_exclude_hook_present** | 排除有 Hook 池 (`graph.rs:109`) | 3,249 (-164) | 908 (-39) | 457 (-36) | 140,691 (-122,498) | -46.54% | 正常 |
| **S2_conservative_plain_hooks** | 保守 Hook 排除 (排除 Hook 与缺失) | 3,249 (-164) | 908 (-39) | 457 (-36) | 140,691 (-122,498) | -46.54% | 正常 |
| **S3_static_fee_known** | 排除动态费率池 (`leg_quote.rs:38`) | 3,340 (-73) | 945 (-2) | 491 (-2) | 184,578 (-78,611) | -29.87% | 正常 |
| **S4_token_anchor_bases** | 强制含 Base Anchor (USDG/WETH) | 3,413 (0) | 947 (0) | 493 (0) | 263,189 (0) | 0.00% | 正常 |
| **S5_engine_static_supported** | 引擎静态支持割集 (无Hook + 静态费率) | 3,249 (-164) | 908 (-39) | 457 (-36) | 140,691 (-122,498) | -46.54% | 正常 |
| **S6_focus_watchlist_only** | 严格限制在 T031 Focus 现金白名单内 | 1,080 (-2,333) | 539 (-408) | 288 (-205) | 48,098 (-215,091) | -81.72% | 正常 |
| **S7_focus_engine_supported** | Focus 白名单 + 引擎静态过滤 (S6 ∩ S5) | 928 (-2,485) | 484 (-463) | 236 (-257) | 31,883 (-231,306) | -87.89% | 正常 |

### 5.1 核心割集动态判据拼装结论
- **Hook 割集影响**：
  `HOOK_CUT_SHRINKAGE: full cycles=263189 -> no_hook cycles=140691, diff=-122498 (-46.54%), triangles=493 -> 457 (diff=-36).`
  仅排除 164 个 Hook 池，物理池环组合数即被削减近半（-46.54%），表明有 Hook 池在全图拓扑中具备极高的连接度重数。
- **Base Anchor 覆盖事实**：
  在全图 493 个代币三角形中，包含 USDG 的三角形为 350 个（仅含 USDG 200 个，同时含 USDG/WETH 150 个），包含 WETH 的三角形为 293 个（仅含 WETH 143 个）。**493 个三角形 100% 至少包含一个 Base Anchor，不含任何 Base 的孤立三角形数量为 0。**
- **引擎静态可行解空间**：
  `ENGINE_STATIC_CUT: supported cycles=140691 vs full=263189, diff=-122498 (-46.54%), triangles=457 vs 493 (diff=-36).`
- **白名单约束空间**：
  `FOCUS_WATCHLIST_CUT: focus cycles=48098 vs full=263189, diff=-215091 (-81.72%), triangles=288 vs 493 (diff=-205).`

---

## 6. 有界采样输出与排序规则（Bounded Sampled Outputs, Cap=500）

为避免组合爆炸，普查对候选池循环执行了上限 500 的确定性有界采样，并按以下显式优先级排序：
1. **Plain Known Fee 优先**：三条边均无 Hook 且具备静态明确费率（优先级加权 +10）；
2. **Cross-Venue 优先**：三条边跨越至少两个不同协议 venue（如 V4 与 V3 组合，多协议套利价值更高，优先级加权 +5）；
3. **Outside-Focus 优先**：包含白名单之外的全新候选池（拓扑增量价值，加权 +2）；
4. **Hook 惩罚**：带有 Hook 的池子被降权（-20）。

所有 500 个样本均已序列化输出至 `t054_graphcuts_primary.json` 的 `sampled_cycles_ranked_s5` 与 `sampled_cycles_ranked_s0` 字段中。

---

## 7. 负面与中立结论声明（Negative Findings & Operational Boundaries）

遵循用户指令及第一性原理，明确披露以下客观边界与负面结论：

1. **静态拓扑能力 ≠ 运行时完整性（Capability Not State Complete）**：
   静态图割集仅证明了代币拓扑和元数据的连接可能性。在实际生产环境（`tri_runner.rs`）中，执行前必须验证实时 tick window 初始化、订单簿有效深度、动态 fee 落地值、市场 `eth_price` 以及 `base_fee_wei`。静态图无法推导这些运行时状态，`state_complete` 目前为 UNKNOWN。
2. **“大图”不等于“更多利润”（Not Bigger Graph = More Profit）**：
   虽然静态全图有 140,691 个引擎可识别环，但套利利润受滑点、三腿净费率磨损与链上 Gas 竞争直接制约。拓扑环的增加往往伴随低流动性长尾币对，无法推定任何确定性盈利增长。
3. **生产引擎运行时吞吐预算截断（Engine Budget Truncation）**：
   生产引擎配置了硬性延迟预算：`DEFAULT_MAX_CYCLES_PER_POOL = 12` 与 `DEFAULT_TIME_BUDGET_US = 2000`（2毫秒）。面对上万量级的候选环，引擎在每个区块处理时会发生显著的截断（`budget_truncated_blocks`），绝不可能全量遍历这 140,691 个环。
4. **Gas 期望价值未知（Gas EV UNKNOWN）**：
   在静态拓扑割集阶段，因脱离实时区块 gas 基准与 ETH 报价，无法计算真实 gas EV，所有与盈亏相关的换算均因缺少实时数据而无法折算。

---

## 8. 成果文件清单（Delivery Manifest）

- 核心工具：`tools/chain_census/t054_graphcuts.py`
- 测试套件：`test_t054_graphcuts.py`（9 项单元与集成测试通过，耗时 0.003s）
- 报告文档：`ops/tri3/T054_GRAPHCUTS_CN.md`
- 产物数据：`/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T054_graphcuts/t054_graphcuts_primary.json`
