# T-007 影子输入扩展与成交模拟 Companion Analyzer 规格与度量报告

## 1. 模块定位与执行纪律

本模块为 **T007 影子输入扩展与成交模拟** 的 Companion Analyzer（伴侣分析器），实现文件为 `tools/chain_census/t007_expansion_metrics.py`，对应回归测试套件为 `test_t007_expansion_metrics.py`。其设计遵循严格的事实为本与一等执行纪律：

1. **禁止预先写死结论性语句**：所有结论句子必须由判据变量与实际数值动态拼装，能够随输入数据翻转。明确认可并报告「结论为负是可接受甚至预期的结果，绝不粉饰」。
2. **禁止用形容词替代计算**：严禁出现脱离数值的「一致、印证、接近、优于、充裕、稳健」。必须提供具体测量值、基准阈值及精确算术差值；无法折算时明确注明「无法折算，原因是 X」。
3. **判据退化自动发现与报告**：分母为 0 或分档样本量过小（$n < 5$）时，显式标记 `DEGENERATE` 并从总裁决中剔除，不混入总判；同时完整披露确定性观测值。
4. **q+1 与 q+2 互斥独立**：q+1 与 q+2 代表互斥的落块时序情景，各项率值与金额必须独立计算，绝不相加合并为“产品总计”。
5. **去重候选同一性约束**：对每个 `(target_block, unordered_token_pair)` 取最大毛利 candidate 时，去重 gas 与条件成本必须绑定选自同一条 candidate 记录，严禁跨行将最大毛利与最小 gas 拼接。

---

## 2. 证据源与哈希清单 (Source Manifest)

分析器复用并核对以下冻结原件与源文件哈希：

| 文件类型 | 绝对路径 | SHA-256 哈希 | 作用与约束 |
|---|---|---|---|
| 实验注册文件 | `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/census/SHADOW_EXPANSION_CN.md` | `3f5b12acf9c9262951b84de37d31dff4141913922a559eaf4b92b15015c4672c` | 规范测量窗口 (≥3600s)、nice19、单引擎、不签名不发送 |
| 冻结分析器 | `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/p4/T018-logs/analyze_shadow_fillsim.py` | `f09fb4918d3b739091efa2e548512922a9bb1f81c057543e007e16994981ab0b` | T018 原始双模式分析逻辑，作为复用与比对基准 |
| 冻结成交模拟器 | `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/p4/T018-logs/shadow_candidate_fillsim.py` | `0fe077198e1fa9125dc88dd080395c0bcef6ba1453deba7652df10a54cd962f8` | T018 原始模拟器原件 |
| 冻结报告基准 | `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/p4/T018-logs/final-fillsim-analysis-v2/analysis.json` | `6f12da7a5f4ec6ad12e03414876a50adc83921fcb6777b7bf0d015906a6dd260` | T018 block-final 真实基准输出 |
| 根 Gas 拦截器 | `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-census-t007c-tracegas/ops/tri3/t007_fillsim_tracegas.py` | `c99c96dbc348c14d63b60b07104c7d12bc5cf2f7ffaf0386b8055fcd16cc5177` | T007c 提供的 root tracegas 拦截与离线 join 逻辑 |

---

## 3. 完整性裁决与数据质量判据

分析器执行严格的 fail-closed 完整性门禁：

1. **连续运行窗口要求**：
   - 必须满足 `realbfalivepoststartupready >= 3600.0s`（自 `ready` 状态起实测有效秒数达到连续一小时）。
   - 若实测秒数不足 3600s，显式报告测量值与阈值差值：`差值 = 实测秒数 - 3600.0s`。
2. **子进程退出码**：
   - 要求 supervisor 记录的所有子进程退出码均为 0 (`all children exit == 0`)。
   - 若任何子进程退出码非 0（例如 `fillsim exit=2`），完整性判定为失败。
3. **缺失与未完成项处理**：
   - 当上述完整性任一条件未满足、或存在 `preplan_unknown > 0`、或存在 `missing_offsets > 0` 时：
     - 正规期望收益（Formal Expected Value）严格判定为 `FORMAL_EV_UNKNOWN`；
     - **不遮蔽已知子集**：完整计算并输出已知子集（observed known subset）的诊断指标，附带 `_observed_partial_diagnostic_only` 标签。
4. **金额与币种转换防守**：
   - 从 `ArbExecuted` 事件中提取 `realized_profit_quote_raw`，核对 `event.token_quote == plan.tokenQuote` 与 `event.token_base == plan.tokenBase`。
   - 仅依据 `plan_config.quote_tokens` 中显式配置的 decimals 进行转换，严禁臆造小数位。
   - 以注入的 `quote_token_usd` 折算 USD，显式标注为条件假设价格（`conditional`）。

---

## 4. 指标体系与各分母暴露

分析器独立暴露每个率值的分子与分母：

| 指标名称 | 分子 | 分母 | 含义与说明 |
|---|---|---|---|
| `built_fraction_of_seen` | `plan_built_unique` | `candidate_seen` | 候选构建成功率，分母为总发现候选数 |
| `rejected_fraction_of_seen` | `plan_rejected_unique` | `candidate_seen` | 候选被拒率，分母为总发现候选数 |
| `preplan_unknown_fraction_of_seen` | `preplan_unknown_unique` | `candidate_seen` | 未决候选占比，分母为总发现候选数 |
| `executed_fraction_of_built` | `ArbExecuted` (逐 offset) | `plan_built_unique` | 条件执行率，分母为已构建成功候选数 |
| `executed_fraction_of_seen` | `ArbExecuted` (逐 offset) | `candidate_seen` | 全局覆盖执行率，分母为总发现候选数 |
| `candidate_per_hour` | `candidate_seen` | `effective_hours` | 候选发现小时率 |
| `gross_per_hour` | `gross_usd_sum` (逐 offset) | `effective_hours` | 反事实模拟小时毛利 (USD) |
| `dedup_gross_per_hour` | `block_pair_dedup_sum` (逐 offset) | `effective_hours` | 块内无序对去重小时毛利 (USD) |

---

## 5. Gas、成本与全发送策略 (All-built Send Policy)

1. **实际 Gas 与收据真实性**：
   - 本分析器不编造实际 receipt，亦不虚构链上实际 gasPrice。
   - `rootGasUsed` 必须通过 tracegas sidecar 的 key 匹配 (`calldata_sha256 + target_block_hash + from + to`)，并核验 `gas_limit` identity 一致性。缺 gas 时统一标为 `UNKNOWN`，绝不用 0 替代。
2. **条件 L2 成本折算**：
   - 接受外部显式注入或配置的 `gas_price_wei` 基准常数（默认 $10^7$ wei），折算条件局部 L2 成本：
     $$\text{Conditional L2 Cost} = \frac{\text{rootGasUsed} \times \text{gas\_price\_wei} \times \text{eth\_usd}}{10^{18}}$$
3. **全发送策略 (All-built Send Policy)**：
   - 假定所有已 built 的候选全部发往链上，统计全部发出的 valid gas 与条件费用。
   - 对 `ArbExecuted`、`ArbSkipped`、`KNOWN_CHAIN_REVERT` 具有有效 gas 者一视同仁统计；对缺少 gas 者标为 UNKNOWN，不假定为 0。
4. **净利润判定**：
   - 由于未测量 L1 费用（L1 fee absent）且缺乏真实收据 gasPrice，**正式净利润判定为 `FORMAL_NET_PNL_UNKNOWN`**。
   - 说明文案固定拼装为：「无法折算，原因是 缺少真实收据gasPrice与未测L1费用」。

---

## 6. 串行基线与扩展组对比方法论

当输入提供两组串行模式（如基线组与扩展组）时，对比输出严格遵守以下科学口径：

1. **性质界定**：
   - 明确标注：「两个非同期窗口的观测算术差，不可解释为随机对照因果增益或全链实际PnL」。
2. **不变输入核查**：
   - 核对两组的 `plan_config_sha256` 是否完全匹配。
3. **差值算术**：
   - 执行笔数差值：`扩展组 = E_ext, 基线组 = E_base, 差值 = E_ext - E_base`
   - 小时毛利差值：`扩展组 = G_ext, 基线组 = G_base, 差值 = G_ext - G_base`
   - 去重毛利差值：`扩展组 = D_ext, 基线组 = D_base, 差值 = D_ext - D_base`

---

## 7. 真实旧 T018 输入用例验证 (Known Baseline Case)

针对 `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/p4/T018-logs/` 下真实的 `block-final` 测量输入进行独立重算：

### 7.1 输入特征与生命周期
- `candidate_seen`: 20
- `plan_built_unique`: 19
- `plan_rejected_unique`: 0
- `preplan_unknown_unique`: 1 (candidate_seq=19 有 seen 但无 built/rejected)
- `effective_seconds`: 3899.957665376016 s (有效小时 = 1.08332157371556 h)
- `supervisor.children`: `fillsim: 2`, `legacy: 0`, `block-final: 0`

### 7.2 裁决与指标对比
- **完整性裁决**：`data_complete = False`（由于 `fillsim exit=2`、`preplan_unknown=1` 以及 `incomplete_rows=2`）。
- **正规期望**：`formal EV = UNKNOWN`。
- **已知子集诊断毛利重算与原冻结报告比对**：

| 指标项 | 本分析器计算值 | 冻结报告基准值 (`analysis.json`) | 差值与结论 |
|---|---|---|---|
| q+1 Executed 笔数 | 7 | 7 | 差值=0 (完全一致) |
| q+1 Skipped 笔数 | 12 | 12 | 差值=0 (完全一致) |
| q+1 观测总毛利 (USD) | `3.218674866342758997012800427490` | `3.218674866342758997012800427490` | 差值=0 (完全一致) |
| q+1 观测毛利/h (USD) | `2.971116743575406210414294740` | `2.971116743575406210414294740` | 差值=0 (完全一致) |
| q+1 块内对去重毛利 (USD) | `3.218674866342758997012800428` | `3.218674866342758997012800428` | 差值=0 (完全一致) |
| q+1 块内对去重毛利/h (USD) | `2.971116743575406210414294741` | `2.971116743575406210414294741` | 差值=0 (完全一致) |
| q+2 Executed 笔数 | 7 | 7 | 差值=0 (完全一致) |
| q+2 Skipped 笔数 | 12 | 12 | 差值=0 (完全一致) |
| q+2 观测总毛利 (USD) | `3.160995866342758997012800427490` | `3.160995866342758997012800427490` | 差值=0 (完全一致) |
| q+2 观测毛利/h (USD) | `2.917874011777706072825658638` | `2.917874011777706072825658638` | 差值=0 (完全一致) |
| q+2 块内对去重毛利 (USD) | `3.160995866342758997012800428` | `3.160995866342758997012800428` | 差值=0 (完全一致) |
| q+2 块内对去重毛利/h (USD) | `2.917874011777706072825658638` | `2.917874011777706072825658638` | 差值=0 (完全一致) |

**结论**：独立重算结果与冻结报告精确匹配，未对数据做虚假重分类，忠实记录了已知子集与 formal UNKNOWN 状态。

---

## 8. 测试套件覆盖清单

`test_t007_expansion_metrics.py` 包含 10 项测试用例，覆盖所有关键边界与异常防守：

1. `test_bool_nan_prices_times`: 防守 bool 混充数值、NaN/Inf 污染及 gas 类型非法。
2. `test_missing_gas_never_zero`: 验证缺失 gas 时严格判定为 MISSING_GAS / UNKNOWN，绝不替代为 0。
3. `test_rootgas_mismatches_not_self_label`: 验证 gas limit identity 不匹配时拒绝自标 MATCHED。
4. `test_duplicate_conflicts_ambiguous`: 验证 tracegas 键碰撞时标为 ambiguous UNKNOWN，绝非 last-wins。
5. `test_q_offset_no_add`: 验证 q+1 与 q+2 互斥独立，不相加。
6. `test_unknown_preplan_preserves_known_subset`: 验证包含 preplan_unknown 时 formal EV 判 UNKNOWN，但完整保留已知子集毛利。
7. `test_dedup_same_candidate_cost`: 验证去重逻辑必须选用同一 candidate 的毛利与 gas，禁止跨行拼接。
8. `test_degeneracy_detection`: 验证样本量过小 ($n < 5$) 或分母为 0 触发 DEGENERATE 并剔除总判。
9. `test_sequential_comparison_semantics`: 验证基线与扩展组对比的非同期观测性质说明与算术差计算。
10. `test_actual_old_t018_input_case`: 验证真实旧 T018 输入精确复现冻结报告数值。
