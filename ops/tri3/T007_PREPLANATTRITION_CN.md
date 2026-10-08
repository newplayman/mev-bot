# T007p 预计划损耗与 9c 原源码决策断点诊断报告

## 1. 事实基准与证据链输入 (Input Evidence)

本报告由离线确定性分析工具 `tools/chain_census/t007_preplan_attrition.py` 严格基于只读证据输入与 9c 原源码计算生成。
原源码锚定提交为 `9c6884f0f1c923ffa84c197da8913b9856125939`，归档 SHA-256 为 `317204f09200feb75b75acbe85fde0e2afe65b91be5994e265928d979e728cb3`。
所有结论句严格由判据变量动态组装，严禁写死结论，禁止用形容词替代计算，退化判据显式标记 DEGENERATE 并独立呈现。

| 输入项 / 证据源文件 | 状态 | SHA-256 校验和 |
| :--- | :--- | :--- |
| `engine_diag.jsonl` | **PRESENT** | `a7bab90c8b9f883d183e1cc47de1548563d58d3257b6f54e35a0663c7b36436c` |
| `shadow_candidates.jsonl` | **PRESENT** | `896deae40c2ce9504d4ab422ca9eec70cb04b20b1d62631bbad00588ca16eb68` |
| `metrics.json` | **PRESENT** | `d9d522cdde7add07dcc0abe1a0fca97713d9681cdf26befe02d95af73cfd2d97` |
| `blockfinal_timing.jsonl` | **PRESENT** | `3a7151caa7f1d99e64cfad173fca8e66a805a03c8dd99de24404916d4d171355` |
| `block-final.log` | **PRESENT** | `98dac63533a4b707f1b8a2bfa04cb4668585161612bccaf22ede0b4024a6efb0` |
| `group.log` | **PRESENT** | `3cacf8de73810d9bd9c54d489eeb5d0833bbe4450e87a8d287fbdbc1f0c1181a` |
| `partial_primary_raw.json` | **PRESENT** | `3102a1536dbb458d4784baa4760922c358f2756ad7aaa3e4140ee349d9c7aa25` |
| `q1_q2_primary_transition.json` | **PRESENT** | `4b995791d407bb6470fc04d990aafa07019bebcfada9f7f4b6c2b91edb8298c6` |
| `node_source_9c.tar.gz` | **PRESENT** | `317204f09200feb75b75acbe85fde0e2afe65b91be5994e265928d979e728cb3` |
| `plan_config.json` | **PRESENT** | `bde4fd80e964a9c048f02768b24af46d63fb7a036fdea0dadeda9df09551f6ba` |

## 2. 核心流水线计数与可计算分母边界 (Pipeline Inventory & Denominator Bounds)

- **Engine 实际处理总订单数 ($N_{processed}$)**: **78**
- **Engine 实际拒绝总订单数 ($N_{refused}$)**: **78** (全部拒绝，成功发送 0)
- **成功构建计划并生成候选订单数 ($N_{built}$)**: **52**
- **前置阶段损耗订单总数 ($N_{attrition}$)**: **26**
  - 最低净利润门槛不可达 (`rejected_plan`): **22**
  - 签名拒绝 / 前适配拒绝 (`sign_refused`): **4**
- **网关熔断拦截订单数 (`gate_GovernorNotOk`)**: **52**

### 分母边界与比率拆解

| 比率名称 | 分子 / 分母 | 数值 | 差值基准与说明 |
| :--- | :--- | :--- | :--- |
| 全阶段前置损耗率 | 26 / 78 | `0.3333` | 相对零损耗差值: `+0.3333` |
| 计划构建成功率 | 52 / 78 | `0.6667` | 相对全构建差值: `-0.3333` |
| 最低利润拦截率 | 22 / 78 | `0.2821` | 占全输入比例 |
| 前适配拒绝率 | 4 / 78 | `0.0513` | 占全输入比例 |
| 候选网关拦截率 | 52 / 52 | `1.0000` | 基于构建候选分母 (52/52) |

> [!IMPORTANT]
> **分母冒充风险警告**：不能将 52 个已构建候选冒充为全 Pipeline 输入。在 52 个候选构建成功之前，已有 26 笔（占比 `33.33%`）在前置阶段流失。若以 52 为分母，会系统性抹杀前置阶段的 26 笔候选流失证据。

## 3. 9c 原源码源决策断点与数据可重建性审查 (Decision Breakpoints & Reconstructibility)

基于在内存中对 `node-source-9c6884f0f1c923ffa84c197da8913b9856125939.tar.gz` 的审查，精准定位决策断点如下：

1. **`sign_refused` (n=4)**:
   - **源位置**: `rh_engine/src/order_adapter.rs:388-393` (`wl.check_legs(leg_a, leg_b)` 为可能可达断点)
   - **真实日志状态**: `engine_diag.jsonl` 中仅记录 `{"tag": "sign_refused", "status": 4, "order_id": "pre-adapter", "value": 1}`，**无 reason 字符串，无池地址 (pools)，无 observation**。
   - **可重建性判定**: **现数据无法重建原候选/报价/缺字段，逐项标记 UNKNOWN**。严禁将源码白名单假设为 4 笔的确定性唯一原因。

2. **`rejected_plan` (n=22)**:
   - **源码身份分配与丢失机理**: `order_adapter.rs` 在 lines 437-443 处（在 `build_live_plan` lines 463-484 之前）已生成 `order_id` 并写入 `order` 对象；但在 `build_live_plan` 触发最低利润不达（`rh_plan/src/plan.rs:374-382`）时返回 `AdapterRefusal`。`order_flow.rs` 在 `SubmitInput` 可用之前捕获该错误（lines 576-581），触发 fallback 以 `tmp_id` (`pre-adapter`) 发出拒绝信号，导致生成的候选身份丢失。
   - **数据保存机理**: 错误挂载了 `PlanRefusalObservation`，保留部分标量字段（`expected_net_usd`, `gas_cost_usd`, `min_profit_floor_quote_units`, `excess_bps`）。
   - **可重建性判定**: **仅保留部分标量字段 (quoted scalar partial fields)，不能完全重建 quote；物理池/代币路径及资产身份全部缺失，标记 UNKNOWN**。严禁根据 floor 数值大小猜测资产地址与精度。

3. **`gate_GovernorNotOk` (n=52)**:
   - **决策断点**: `rh_ctl/src/gate.rs` / `rh_submit/src/submitter.rs:404` 之后的网关校验。
   - **可重建性**: 完整保存于 `shadow_candidates.jsonl`（156 条记录，涵盖 3 个 target block offsets），具备全部计划身份。

4. **时序与区块关联说明**:
   - 78 笔 engine 事件的纳秒时间戳经与 `blockfinal_timing.jsonl` 对齐，全部处于评测窗口之外 (`AFTER_EVAL_WINDOW`)。
   - 时序就近区块关联仅作为诊断参考 (`closest_timing_block_hint`)，非确定性身份证明；在缺乏内嵌元数据时，严格拒绝断言 canonical actual block 已知，标记 `block: UNKNOWN`，严禁伪造区块或交易哈希。

## 4. 被拒 26 笔订单的丢失机会与经济学量化 (Opportunity & Economics)

严禁假设被拒 26 笔无利润或计 0。基于真实持久化数据：

- **`rejected_plan` (22 笔) 报价流水线诊断预期净收益总和**: **`1.540407321935220156` USD**
  - 范围: `[0.039400242126909346, 0.11252157800819593]` USD，笔均: `0.070018514633419098` USD
  - **口径说明**: 该数值仅为报价流水线诊断指标 (`quoted pipeline diagnostic`)，**既非实盘到手收益 (realized profit)，亦非期望收益 (EV)，亦非机会损失上限**。
- **`rejected_plan` (22 笔) Planner 未缓冲 Gas 成本估算总和**: **`1.652265999294681194` USD**
  - **口径说明**: 该数值为 `order_adapter` `plan_observation` 中 `compute_gross_min_profit` 返回的 unbuffered planner 估算，**非流水线中位报价 Gas 费，亦非实付 Gas**。
- **底层底限单位 (Native floor units)**: 在资产未知 (`token_quote: UNKNOWN`) 的情况下，**无法折算为 USD，原因是资产及精度未知**。严禁按数值大小猜测资产。
- **`sign_refused` (4 笔) 经济学状态**: **UNKNOWN** (无持久化报价，无法估算，不虚构为 0)

## 5. 动态判据总判与退化报告 (Verdicts & Degeneracy Guard)

- **前置损耗率总判**: `SIGNIFICANT_PREPLAN_ATTRITION(rate=0.3333, lost=26/78, delta=+0.0833)`
- **数据可重建性总判**: `PARTIAL_RECONSTRUCTIBLE_ATTRITION(fully_reconstructible_candidates=52/78, quoted_scalar_partial_rejected=22/78, lost_unknown_sign_refused=4/78)`
- **丢失机会量化总判**: `POSITIVE_QUOTED_PIPELINE_DIAGNOSTIC_NET(quoted_net_usd=1.540407, count=22, avg_usd=0.070019, unknown_unquoted_count=4)`
- **网关拦截总判**: `FULL_GATE_GOVERNOR_INTERCEPTION(gated=52/52, ratio=1.0000, sent=0)`

### 退化分母排除报告 (Degeneracy Guard)

- `DEGENERATE`: SIGN_REFUSED_SUBCOHORT_SMALL_N(n=4<5) 已从总判中隔离，不参与全局平均折算。

## 6. 审查结论核验口径说明

无法折算为链上实盘真实到手收益，原因是当前运行处于 `P4active noRPC` 阴影测试环境，所有订单未曾执行真实 RPC 发送（`orders_sent=0`），所有收益均为 Pipeline 离线预估模型输出，离线模拟 trace 绝非真实 receipt/cash。

Worker 交付物无一级验收签字权限。Primary/Main 独立进行数值复核与裁决验收。
