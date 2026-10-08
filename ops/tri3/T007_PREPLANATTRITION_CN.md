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
  - 池白名单未放行 (`sign_refused`): **4**
- **网关熔断拦截订单数 (`gate_GovernorNotOk`)**: **52**

### 分母边界与比率拆解

| 比率名称 | 分子 / 分母 | 数值 | 差值基准与说明 |
| :--- | :--- | :--- | :--- |
| 全阶段前置损耗率 | 26 / 78 | `0.3333` | 相对零损耗差值: `+0.3333` |
| 计划构建成功率 | 52 / 78 | `0.6667` | 相对全构建差值: `-0.3333` |
| 最低利润拦截率 | 22 / 78 | `0.2821` | 占全输入比例 |
| 白名单拦截率 | 4 / 78 | `0.0513` | 占全输入比例 |
| 候选网关拦截率 | 52 / 52 | `1.0000` | 基于构建候选分母 (52/52) |

> [!IMPORTANT]
> **分母冒充风险警告**：不能将 52 个已构建候选冒充为全 Pipeline 输入。在 52 个候选构建成功之前，已有 26 笔（占比 `33.33%`）在前置阶段流失。若以 52 为分母，会系统性抹杀前置阶段的 26 笔候选流失证据。

## 3. 9c 原源码源决策断点与数据可重建性审查 (Decision Breakpoints & Reconstructibility)

基于在内存中对 `node-source-9c6884f0f1c923ffa84c197da8913b9856125939.tar.gz` 的审查，精准定位决策断点如下：

1. **`sign_refused` (n=4)**:
   - **决策断点**: `rh_engine/src/order_adapter.rs:388-393` (`wl.check_legs(leg_a, leg_b)`)
   - **触发机制**: 候选订单的交易腿（legA 或 legB）涉及的池未命中 `pool_whitelist.json` 白名单。
   - **数据丢失机理**: 该分支直接调用 `refuse("sign_refused", reason)`，未附加 `plan_obs` 观察对象，且发生在 `order_id_for` 之前，订单标识保留默认 `pre-adapter`。
   - **可重建性**: **现数据无法重建原候选/报价/缺字段，逐项标 UNKNOWN**。

2. **`rejected_plan` (n=22)**:
   - **决策断点**: `rh_engine/src/order_adapter.rs:463-484` 调用 `build_live_plan(...)` -> `rh_plan/src/plan.rs:374-382`
   - **触发机制**: `if est_gross_raw < min_profit_raw`，即预估毛利润小于覆盖 Gas 成本与目标净收益所需的最低毛利润门槛。
   - **数据保存机理**: 错误被封装为 `AdapterRefusal` 并挂载 `PlanRefusalObservation`，通过 `refuse_with_plan_obs` 完整持久化至 `engine_diag.jsonl`。
   - **可重建性**: **经济学指标完全恢复，物理池/代币路径身份缺失标 UNKNOWN**。

3. **`gate_GovernorNotOk` (n=52)**:
   - **决策断点**: `rh_ctl/src/gate.rs` / `rh_submit/src/submitter.rs:404` 之后的网关校验。
   - **可重建性**: 完整保存于 `shadow_candidates.jsonl`（156 条记录，涵盖 3 个 target block offsets），具备全部计划身份。

## 4. 被拒 26 笔订单的丢失机会与经济学量化 (Opportunity & Economics)

严禁假设被拒 26 笔无利润或计 0。基于 `engine_diag.jsonl` 真实持久化数据：

- **`rejected_plan` (22 笔) 预估净利润总计**: **`1.540407321935220156` USD**
- **`rejected_plan` (22 笔) 预估 Gas 成本总计**: **`1.652265999294681194` USD**
- **`rejected_plan` (22 笔) 笔均预估净利润**: **`0.070018514633419098` USD**
- **Quote Token 分布推断**:
  - 18 Decimals (`0x0bd7d308f8e1639fab988df18a8011f41eacad73`): **18** 笔
  - 6 Decimals (`0x5fc5360d0400a0fd4f2af552add042d716f1d168`): **4** 笔
- **`sign_refused` (4 笔) 经济学状态**: **UNKNOWN** (无持久化报价，无法估算，不虚构为 0)

## 5. 动态判据总判与退化报告 (Verdicts & Degeneracy Guard)

- **前置损耗率总判**: `SIGNIFICANT_PREPLAN_ATTRITION(rate=0.3333, lost=26/78, delta=+0.0833)`
- **数据可重建性总判**: `PARTIAL_RECONSTRUCTIBLE_ATTRITION(fully_reconstructible=52/78, economic_only_reconstructible=22/78, lost_unknown=4/78)`
- **丢失机会量化总判**: `POSITIVE_EXPECTED_PROFIT_IN_REJECTED_PLANS(total_net_usd=1.540407, count=22, avg_usd=0.070019, unknown_unquoted_count=4)`
- **网关拦截总判**: `FULL_GATE_GOVERNOR_INTERCEPTION(gated=52/52, ratio=1.0000, sent=0)`

### 退化分母排除报告 (Degeneracy Guard)

- `DEGENERATE`: SIGN_REFUSED_SUBCOHORT_SMALL_N(n=4<5) 已从总判中隔离，不参与全局平均折算。

## 6. 审查结论核验口径说明

无法折算为链上实盘真实到手收益，原因是当前运行处于 `P4active noRPC` 阴影测试环境，所有订单未曾执行真实 RPC 发送（`orders_sent=0`），所有收益均为 Pipeline 离线预估模型输出，离线模拟 trace 绝非真实 receipt/cash。
