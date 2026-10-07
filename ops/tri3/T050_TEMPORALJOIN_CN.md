# T050 时间对齐与观测窗口连接审计报告 (T050 Temporal Join & Observation Window Audit)

> **审计执行规范**：纯前台执行（FOREGROUND ONLY）、严格只读/无文件删除/无外部网络与 RPC、所有结论由判据变量与数值差值动态拼装；分母退化显式标记为 `DEGENERATE`；原生计价代币独立单次核算，严禁使用形容词替代计算。明确宣告：**结论为负是基于证据的客观事实，不予粉饰**。

---

## 1. 审计背景与核心假说 (First Principles & Core Hypothesis)

在先前的 T018（Run3 vs Run4 运行期对比）与 T047（实际现金流有向代币环拓扑认证）审计中，我们分别确认了三角套利引擎的运行时健康度与静态代币环拓扑重构。然而，在衡量「我们对历史真实套利机会的覆盖率」或「系统漏掉的历史现金（Missed Historical Cash）」之前，存在一个必须先行满足的第一性原理前置条件：**时间对齐（Temporal Alignment）**。

### 核心假说（NEW Hypothesis）
若历史已确认现金流（Cash 146）所发生的区块集合与研究引擎影子运行（Tri 56,354）所观测的区块集合**处于完全不相交的离散时间窗口（Disjoint Windows）**，则：
1. **历史可捕获性（Actionable Historical Capture）与历史期望收益（Historical EV）在数学上为 `UNKNOWN`（未知），严禁粗暴定为 0**；
2. **严禁将「区块集不存在交集」归咎为「系统运行时漏掉了历史真实交易」**：因为本次对比的 run4 记录没有覆盖该区块；其它会话或其它 run 当时是否运行不能由本文件推出；
3. **不能仅凭当前系统快照配置来反向证明历史运行期配置**；
4. 任何对历史覆盖率或捕获潜力的量化评估，必须建立在严格同块（Same-Block）或因果触发次块（$q_b+1$）的共同观测窗口之上。

---

## 2. 证据源与输入清单快照 (Input Manifest & Checksums)

所有输入数据源均在本地计算 SHA256 哈希及文件字节长度，未进行任何外部网络请求或动态篡改：

| 证据输入文件 | 规范路径 | SHA256 校验和 | 文件大小 (Bytes) | 来源与角色说明 |
| :--- | :--- | :--- | :--- | :--- |
| `actual_spray_accounting.json` | `mev-bot-artifacts/ops/t2/census/T006e_primary/actual_spray_accounting.json` | `5fb3a56b5c71a65948c29c1175a9d7efda0803332ccae7a2879c6a34fd9e44cd` | 3,771,209 | T006e 产出的全量 146 条已确认现金流路径 |
| `T025_run4_tri_decisions.jsonl` | `mev-bot-artifacts/ops/t2/census/T025_run4_tri_decisions.jsonl` | `2a71313fd9894bf90b7db54d16baa5bc5b2eb926d3721d41d2aff232a4d0f1df` | 47,913,689 | Run4 产出的全量 56,354 条三角决策记录 |
| `T047_primary_independent.json` | `mev-bot-artifacts/ops/t2/census/T047_primary_independent.json` | `25a3b8b27dacb4056029b202c62db32fd3dc3a36748176282d65eabaae22b66c` | 54,960 | T047 独立分类的 146 条结构分桶用例 |
| `T015_run4_final_runtime.log` | `mev-bot-artifacts/ops/t2/census/T015_run4_final_runtime.log` | `f888a349af8ceaa0bb9fd932a2305f2e862fdd49245fbda8d2e30c2173475920` | 1,054 | Run4 只读影子运行 1800s 结束日志证据 |
| `REPORT-T015.md` | `mev-bot-artifacts/ops/t2/census/REPORT-T015.md` | `cf9520f0eb2c9346c6191f597afc374b8edf6211892bd53757614b4cc2f2b3fa` | 1,971 | Run4 有限研究窗口部署与收尾记录 |

---

## 3. 区块区间与集合离散性精确测算 (Block Intervals & Set Intersection)

### 3.1 严格整数非布尔区块校验
在以太坊/EVM 分析中，Python 中 `isinstance(True, int)` 为真，故必须使用严格判据排除布尔值、浮点数与缺失值。
- 现金流 146 条记录：有效严格整数区块数 = `146/146`，无效/缺失数 = `0`。
- 三角决策 56,354 行记录：有效严格整数区块数 = `56354/56354`，无效/缺失数 = `0`。

### 3.2 现金流与三角研究运行期区块区间对比

```mermaid
flowchart LR
    subgraph CashWindow ["历史现金流区间 (Cash 146)"]
        C1["min_block: 82648105"] --> C2["max_block: 82732614"]
    end
    subgraph Gap ["首尾离散空隙 (Head Gap)"]
        G["48,515 个区块绝对空隙\n(交集 = 0 块)"]
    end
    subgraph TriWindow ["三角影子研究区间 (Tri Run4)"]
        T1["min_block: 82781129"] --> T2["max_block: 82798603"]
    end
    CashWindow --> Gap --> TriWindow
```

| 维度指标 | 历史现金流 (Cash 146) | 三角套利影子决策 (Tri Run4) | 两者差值 / 比较判据 |
| :--- | :--- | :--- | :--- |
| **记录条数** | 146 笔真实落袋现金交易 | 56,354 行实时评估决策 | 无法直接比对（分母性质不同） |
| **独立区块总数** | 146 块（此现金子集中每块仅一条样本，非全块只有一笔交易） | 4,543 个唯一定位区块 | 差值 = 4,397 块 |
| **最小区块高度 (Min Block)** | 82,648,105 | 82,781,129 | 差值 = +133,024 块 |
| **最大区块高度 (Max Block)** | 82,732,614 | 82,798,603 | 差值 = +65,989 块 |
| **区块区间跨度 (Block Span)** | 84,510 块 | 17,475 块 | 差值 = -67,035 块 |
| **时间戳来源** | `UNSUPPLIED`（原始现金行未附带） | `block_ts` 字段逐行记录 | 严禁从区块号臆造墙上时间 |
| **时间跨度 (Time Span)** | `UNKNOWN`（原因：源数据未提供） | 1798.59 秒 (~30.0 分钟) | Run4 影子观测精确运行 1800 秒 |
| **首尾绝对空隙 (Head Gap)** | $\text{Tri}_{\min} - \text{Cash}_{\max} = 82781129 - 82732614 = \mathbf{48,515}$ 块 | 存在绝对时间断层 |

### 3.3 离散性与交集结果
1. **同块交集数量（Same-Block Intersection）**：$\mathbf{0}$ 块（交集为空集 $\emptyset$）。
2. **同块精确重合（tx / block / cycle-token-ring Overlap）**：$\mathbf{0}$ 条。
3. **相邻次块（$q_b+1$）关系匹配**：$\mathbf{0}$ 条（$\text{Cash}_{\max}+1 = 82732615 \ll 82781129$，相差 48,514 块）。且根据因果律判据，即使存在 $q_b+1$ 也属于时序共现，严禁直接断言为因果触发。
4. **区间数字重叠检查（Misleading Interval Overlap）**：数值区间重叠为 `False`（两区间无任何数值交叉）。

---

## 4. 分母严格隔离原则 (Distinct Denominators)

为防止将不同维度的统计数据相互混淆导致错误推论，本审计强制实行分母隔离：

| 分母标识符 | 离散数值 | 统计实体定义与范围 | 严禁推导的错误结论 |
| :--- | :--- | :--- | :--- |
| `actual_cash_denominator` | **146** | T006e 确认的真实落袋现金三腿交易总数 | 严禁作为 Run4 的漏单分母 |
| `tri_candidates_evaluated_denominator` | **56,354** | Run4 引擎实时产出的原始套利评估行数 | 严禁作为链上实际发起的交易分母 |
| `tri_unique_candidates_denominator` | **56,131** | 去除 223 行重复报价后的唯一定位决策数 | 包含重复报价的去重基准 |
| `tri_unique_blocks_denominator` | **4,543** | Run4 影子运行期间覆盖的唯一定位区块数 | 严禁与全链区块总数混为一谈 |
| `fill_denominator` | **0** | 实盘真实成交笔数（只读影子模式，无撮合成交） | 无法计算实盘滑点与成交率 |
| `captured_historical_cash_denominator` | **0** | Run4 运行期内同块重合的历史现金事件数 | 因窗口不相交，必须标记可捕获性为 UNKNOWN |

---

## 5. T047 结构分桶的时间同块观测性与单次资产守恒 (Structural Buckets & Conservation)

### 5.1 各结构分桶同块观测性量化
针对 T047 确立的 6 类结构分桶（涵盖 146 笔全量现金用例），在 Run4 区块集合下量化其同块观测性。当样本量 $n < 5$ 时显式标记为 `DEGENERATE`：

| 结构分桶 (Bucket) | 样本量 $n$ | 退化标记 ($n < 5$) | 同块观测条数 | 同块未观测条数 | 观测率 (%) | 历史可捕获性评级 | 历史期望收益 (EV) |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| `exact` (精确重合) | 9 | `SAMPLE_VALID` | 0 | 9 | 0.0% | `UNKNOWN` | `UNKNOWN` |
| `rotation` (前向轮转) | 3 | `DEGENERATE` | 0 | 3 | 0.0% | `UNKNOWN` | `UNKNOWN` |
| `reverse` (逆向流向) | 2 | `DEGENERATE` | 0 | 2 | 0.0% | `UNKNOWN` | `UNKNOWN` |
| `absent_poolset` (池缺失) | 23 | `SAMPLE_VALID` | 0 | 23 | 0.0% | `UNKNOWN` | `UNKNOWN` |
| `2leg_shape` (两腿变形) | 108 | `SAMPLE_VALID` | 0 | 108 | 0.0% | `UNKNOWN` | `UNKNOWN` |
| `4leg_shape` (四腿变形) | 1 | `DEGENERATE` | 0 | 1 | 0.0% | `UNKNOWN` | `UNKNOWN` |
| **总计 / 宏观汇总** | **146** | - | **0** | **146** | **0.0%** | **UNKNOWN** | **UNKNOWN** |

> **关键事实**：全量 146 笔用例在 Run4 期间的同块观测条数全部为 0，但这**完全是由于时间窗口断层（48,515 区块空隙）导致的**。在两段不相交的时间窗口中，无法断言历史交易是否可被捕获，因此必须定性为 `UNKNOWN`，严禁写成 0。

### 5.2 原生货币单次记账与分区守恒验证 (Partition Conservation)
严格保持原生代币离散整数核算，不进行无依据的跨币种估值折算：
- **用例总数守恒**：$9 + 3 + 2 + 23 + 108 + 1 = 146$，偏差 $\Delta = 0$。
- **USDG 原生金额守恒**（135 笔）：
  $$\text{absent}(715,145) + \text{2leg}(2,856,225) + \text{rot}(101,816) + \text{exact}(232,844) + \text{4leg}(35,916) + \text{rev}(72,587) = \mathbf{4,014,533}$$
- **WETH 原生金额守恒**（11 笔，单位 wei）：
  $$\text{absent}(17,932,458,677,954) + \text{2leg}(98,377,953,491,163) = \mathbf{116,310,412,169,117}$$
- **跨币种折算**：无法折算，原因是缺少该历史区间经过链上已验证的双向即时清算汇率。

---

## 6. 预注册未来观测设计规范 (Preregistered Matched Future Observation Design)

为了在后续研究中能够科学测量真实捕获率与可行动性（Actionability），在此预注册一套极小化匹配未来观测协议（Preregistered Minimal Matched Observation Design）：

```mermaid
sequenceDiagram
    autonumber
    participant DEX as 链上DEX事件 (Block qb)
    participant State as 原始状态快照 (Raw State at qb)
    participant Engine as 只读影子引擎 (Shadow Engine)
    participant Block as 区块头与回执 (Block qb+1)

    DEX->>State: 触发交易造成流动性池失衡 (Dislocation)
    State->>Engine: 输入 slot0 tick / sqrtPriceX96 / reserves
    Engine->>Engine: 报价计算 (Quote Input) & 确定性利润验证 (Profit Proof)
    Engine-->>Block: 影子模式下记录目标 top_of_block 预期
    Block->>Engine: 匹配 qb+1 区块头哈希、实际 gasUsed、Swap回执事件
    Note over Engine,Block: 四维一体严格匹配 (4-Way Matched Verification)
```

### 6.1 四维一体严格匹配协议 (4-Way Matched Prerequisites)
必须在同一区块窗口内，完整满足以下四项联合匹配条件：
1. **原始状态（Raw State at $q_b$）**：
   - 流动性池的 `slot0.tick` 与 `sqrtPriceX96`；
   - 两侧代币储备金 $(R_0, R_1)$ 与费用等级参数 `feeTier`。
2. **报价输入（Quote Input at $q_b$）**：
   - 确定性有序代币路径 $[T_0, T_1, T_2]$；
   - 原生整数输入金额 $A_{\text{in}}$ 与滑点上限 $A_{\text{out\_min}}$；
   - 遍历流动性刻度（Tick Crossings）的数学有效性。
3. **利润证明（Profit Proof at $q_b$）**：
   - 模拟计算的毛收益 $\text{Gross} > \text{GasCost} + \text{Slippage}$；
   - 扣除所有交换费用后净收益严格大于 0。
4. **协同区块头与回执（Coherent Headers & Receipts at $q_b+1$）**：
   - 区块头哈希 `block_hash` 与严格递增区块号 $q_b+1$；
   - 严格整数块级时间戳 `block_timestamp`；
   - 包含成功执行状态 `receipt.status == 1` 与消耗气量 `gas_used`。

### 6.2 因果触发认证字段 vs 仅时序共现指标
为防止将偶然的时序相邻误判为因果驱动，定义判据边界：

| 判定类别 | 必需字段与判定条件 | 逻辑本质 |
| :--- | :--- | :--- |
| **因果触发认证**<br>*(Causal Trigger Attestation)* | 1. 触发交易在 $q_b$ 中的交易索引 `trigger_tx_index`<br>2. 触发交易执行前状态哈希 `pre_trigger_pool_state_hash`<br>3. 触发交易执行后状态哈希 `post_trigger_pool_state_hash`（证明正是该交易拉偏了储备池）<br>4. 引擎日志摄取单调时间戳严格小于出块时间 `engine_ingest_mono_ns < block_commit_mono_ns`<br>5. 目标套利交易在 $q_b+1$ 的顶部定位 `top_of_block_target_index` | **具有状态迁移因果依赖** |
| **仅时序共现**<br>*(Ordered Co-occurrence Only)* | 1. 仅区块高度相同但无状态差异轨迹 (`same_block_number_without_state_delta`)<br>2. 仅区块相邻但无事件日志依赖关系 (`adjacent_block_without_event_log_dependency`)<br>3. 伴随代币转账但未触发流动性池交换 (`coincident_token_transfer_without_pool_swap`) | **仅偶发时间相邻，无因果关系** |

### 6.3 美元计价每小时捕获容量 (Size $/h)
- **当前状态**：`UNKNOWN_WITHOUT_COMPLETE_CASH_AND_GAS_ACCOUNTING`。
- **无法折算原因**：无法折算，原因是缺少连续实盘气费单价与真实成交计价对折算率数据。

---

## 7. 动态拼装总裁决 (Dynamic Macro Verdict)

> 本判决完全由计算变量动态组装生成，无写死结论，可随输入数据随时翻转：

- **宏观时间对齐状态**：`DISJOINT_HISTORICAL_WINDOW_ALIGNMENT_REQUIRED`
- **时间窗口对齐判决**：时间窗口不相交(DISJOINT)。现金区块范围=[82648105, 82732614]，三角研究区块范围=[82781129, 82798603]，两者绝对首尾间隔=48515块。同块交集数量=0，相邻次块(qb+1)关系匹配数量=0。在区间数字重叠检查中，数值区间重叠=False；因此无法进行历史可捕获性或历史EV测算，历史捕获率必须标定为 UNKNOWN 而非 0。
- **分母隔离判决**：分母严格隔离：现金真实交易分母=146，三角评估候选决策分母=56354 (去重后独立候选决策=56131，重复报价行数=223)，三角独立区块数=4543，实盘成交分母=0 (只读影子模式，无真实成交与模拟填充)。
- **资产守恒判决**：资产单次记账与分区守恒验证通过：总计 146 笔现金流无重复无遗漏分桶完毕，USDG原生金额=4014533单次汇总，WETH原生金额(wei)=116310412169117单次汇总，分桶条数=146/146守恒，无跨币种无依据折算。

---

## 8. 审计归档与交付件签名 (Audit Delivery Sign-Off)

- **主工具代码**：`tools/chain_census/t050_temporaljoin.py`
- **测试套件**：`test_t050_temporaljoin.py` (10/10 测试全数通过)
- **中文规格与审计报告**：`ops/tri3/T050_TEMPORALJOIN_CN.md`
- **输出 JSON 凭证**：`mev-bot-artifacts/ops/t2/census/T050_temporaljoin/t050_temporaljoin_summary.json`
- **操作原则宣告**：纯只读前台执行完成，无任何文件删除，无网络/RPC/生产变更，无推栈或部署操作。

二级补充：未来计划中的 monotonic 时间只有同一时钟域才可比较；跨机器 engine_ingest_mono_ns 与 block_commit_mono_ns 不能直接作大小因果判据。需要同机时间或实际同步/偏移与误差证据。预/后状态哈希、交易顺序与共现本身不认证触发因果；需适当状态转换/反事实证据。计划未执行，不改变当前UNKNOWN。
