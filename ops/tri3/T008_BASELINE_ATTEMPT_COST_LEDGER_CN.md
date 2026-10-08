# T008w 基线候选单尝试成本台账与风险暴露分析（独立主验）

## 1. 范围、数据源与严格 6 字段关联合格性

本项研究针对被 P4 截断的新基线数据集进行完全离线的 call-rootgas 成本敞口台账审计。运行窗口为截断的 1434.6721148439974 秒，不是 60 分钟完整窗口，严禁进行每小时美元收益率外推。
数据集包含 52 个候选套利单（candidate_seq 1 至 52），在相邻固定末态（q1 对应偏移量 1，q2 对应偏移量 2）下分别进行模拟，共计 104 次 would-attempt 调用。

关联与数据一致性验证结论（动态判据拼装）：
- **6 字段及约束关联**：通过 `(calldata_utf8_sha, block_hash, from, to, gas_limit_int, value)` 以及 `(candidate_seq, target_block)` 实现严格唯一关联。
- **关联判定**：104 次 fillsim 与 tracegas 记录通过 6 字段及类型约束实现精确匹配（匹配数=104，未知失败行=0，规范链校验 `require_canonical` 严格为 True，RPC 状态 `rpc_ok` 严格为 True，十六进制十六位解析值 `root_gas_used_raw` 与整数字段 `root_gas_used_int` 严格相等，且全部 `root_gas_used_int <= gas_limit_int`）。
- **分类结果**：104 次调用严格分类为 71 次 `ArbExecuted`（E）与 33 次 `ArbSkipped`（S）（E 占比=0.6827，S 占比=0.3173）。执行事件的 4-word 数据体（方向、输入量、最小利润、实现毛利）与跳过事件的 2-word 数据体（守卫索引、观测值）全部直接从 executor (`0x742a5a4734c8fd002c7d0a4a6c868873cb34718d`) 原始日志 topic/data 解析，绝无基于状态字符串的猜测。

---

## 2. Rootgas 消耗统计与整数量化指标

所有 rootgas 指标基于 tracegas 记录的整数字段计算，杜绝浮点精度偏差。

| 统计范畴 | 调用次数 n | 消耗总 Gas (sum) | 最小 Gas (min) | 中位数 Gas (median) | 最大 Gas (max) | 占总 Gas 比例 |
|---|---:|---:|---:|---:|---:|---:|
| **总体调用 (All 104)** | 104 | 31,281,661 | 44,753 | 413,293 | 540,405 | 100.0000% |
| **执行成功 (ArbExecuted)** | 71 | 29,700,910 | 286,232 | 415,860 | 540,405 | 94.9470% |
| **守卫跳过 (ArbSkipped)** | 33 | 1,580,751 | 44,753 | 45,583 | 54,366 | 5.0530% |
| **q1 偏移量 (全部)** | 52 | 17,260,947 | 44,753 | 414,576 | 540,405 | 55.1791% |
| └─ q1 执行成功 (E) | 40 | 16,688,792 | 286,232 | 416,400 | 540,405 | 53.3499% |
| └─ q1 守卫跳过 (S) | 12 | 572,155 | 44,753 | 45,583 | 54,366 | 1.8292% |
| **q2 偏移量 (全部)** | 52 | 14,020,714 | 44,753 | 411,368 | 540,405 | 44.8209% |
| └─ q2 执行成功 (E) | 31 | 13,012,118 | 286,232 | 415,319 | 540,405 | 41.5971% |
| └─ q2 守卫跳过 (S) | 21 | 1,008,596 | 44,753 | 45,583 | 54,366 | 3.2238% |

### 守卫跳过成本量化
- 33 次跳过累计消耗 1,580,751 gas，占总 rootgas 比例仅为 0.0505（5.0530%），低于 10% 预设敞口门限。
- 跳过单次平均消耗为 47,901 gas；执行单次平均消耗为 418,322 gas；差值为 370,421 gas。
- 守卫保护机制使放弃执行的交易相较于完全执行交易节省了 88.5492% 的单笔 gas 暴露（差值 370,421 / 执行平均 418,322）。

---

## 3. 申报费率双情景与 Would-Attempt vs Only-E 对比

Root tracegas 仅反映确定状态下的模拟执行开销，并非实际链上收据（receipt）支付的真实费用，亦不含 L1 数据提交费。
由于观测到 candidate 层申报与 order 层观察存在不同费率，特设立双情景进行独立台账计算：
- **情景 A（Candidate 申报费率）**：取自 `plan_built` 记录的 `gas_price_wei`。
- **情景 B（Order 观察费率）**：取自 `candidate_order` 记录的 `gas_price_wei`。
- 折算价格采用订单内包含的显式 `eth_price_usd_used`。

| 对比维度 | 情景 A (Candidate 申报) | 情景 B (Order 观察) | 双情景差值 (A - B) |
|---|---:|---:|---:|
| **All 104 全部尝试申报 L2 费用** | 2.174367 USD (0.00084332 ETH) | 1.646472 USD (0.00063857 ETH) | 0.527895 USD |
| ├─ q1 全部尝试费用 (52 次) | 1.200766 USD | 0.907581 USD | 0.293185 USD |
| └─ q2 全部尝试费用 (52 次) | 0.973601 USD | 0.738891 USD | 0.234710 USD |
| **事后诸葛亮 Only-E 费用 (71 次)** | 2.065046 USD | 1.563666 USD | 0.501380 USD |
| ├─ q1 仅 E 费用 (40 次) | 1.161176 USD | 0.877864 USD | 0.283312 USD |
| └─ q2 仅 E 费用 (31 次) | 0.903870 USD | 0.685802 USD | 0.218068 USD |
| **守卫跳过附加敞口 (33 次 S)** | 0.109321 USD | 0.082806 USD | 0.026515 USD |
| ├─ q1 跳过费用 (12 次) | 0.039590 USD | 0.029717 USD | 0.009873 USD |
| └─ q2 跳过费用 (21 次) | 0.069731 USD | 0.053089 USD | 0.016642 USD |

> **关键认知判定**：
> 事后诸葛亮 Only-E（Hindsight Only-E Comparator）不是一个可在链上独立观测或实盘执行的策略。机器人事前决定发出 52 笔调用，必须无条件承担包含 S 的全部 2.1744 USD（情景 A）或 1.6465 USD（情景 B）L2 申报成本。

---

## 4. 多维切分与样本退化（Degeneracy）自检报告

根据第一性原理，样本量 $n < 5$ 的子档位缺乏统计置信度，必须标记退化并剔除出总裁决。

### 4.1 计价资产切分 (Asset Split)
- **WETH (`0x0bd7...`)**：78 次尝试（39 个计划 × 2 个偏移），样本量 78 $\ge 5$，状态 NORMAL。
  - 总 rootgas = 23,293,923；E=51 次，S=27 次。
  - 情景 A 申报费 = 1.6239 USD；情景 B 申报费 = 1.2291 USD。
- **USDG (`0x5fc5...`)**：26 次尝试（13 个计划 × 2 个偏移），样本量 26 $\ge 5$，状态 NORMAL。
  - 总 rootgas = 7,987,738；E=20 次，S=6 次。
  - 情景 A 申报费 = 0.5505 USD；情景 B 申报费 = 0.4174 USD。

### 4.2 触发守卫索引切分 (Coarse Guard Index Split)
针对 33 次跳过调用的触发守卫进行分类：
- **Guard 0**：触发 24 次（样本量 24 $\ge 5$），状态 NORMAL。
  - 消耗 gas 统计：sum=1,094,984，min=44,753，median=45,583，max=48,210。
  - 情景 A 费用 = 0.0834 USD；情景 B 费用 = 0.0652 USD。
- **Guard 1**：触发 9 次（样本量 9 $\ge 5$），状态 NORMAL。
  - 消耗 gas 统计：sum=485,767，min=50,947，median=54,350，max=54,366。
  - 情景 A 费用 = 0.0371 USD；情景 B 费用 = 0.0350 USD。
- Guard 1 相较于 Guard 0 中位数多消耗 8,767 gas，原因为 EVM 执行多经历了一组 range guard 检查逻辑。

### 4.3 规模档位切分与退化发现 (Size Split & Degeneracy Detection)
- **宏观粗粒度档位（Coarse Tiers）**：
  - `WETH_coarse_sub_0.01`: $n=26 \ge 5$，NORMAL。
  - `WETH_coarse_0.01_to_0.05`: $n=30 \ge 5$，NORMAL。
  - `WETH_coarse_0.10_to_1.00`: $n=16 \ge 5$，NORMAL。
  - `WETH_coarse_above_1.00`: $n=6 \ge 5$，NORMAL。
  - `USDG_coarse_sub_100`: $n=20 \ge 5$，NORMAL。
  - `USDG_coarse_above_100`: $n=6 \ge 5$，NORMAL。
- **微观精确金额档位（Exact Amount Tiers）**：
  - `WETH_exact_9691695390481820`: $n=4 < 5$，**显式判定 DEGENERATE**，原因：样本数 4 低于门限 5，已从总裁决中排除。
  - `WETH_exact_9693707547449010`: $n=2 < 5$，**显式判定 DEGENERATE**，原因：样本数 2 低于门限 5，已从总裁决中排除。

---

## 5. 条件毛利润、反事实小计与 Full Net 边界披露

### 5.1 条件毛利润与小计
- **条件执行毛利 (Conditional Gross)**：
  - q1 偏移毛利 = 598.319918 USD（WETH 计价部分 0.230311 ETH 按对应订单价格折算，USDG 计价部分按证明申报为 1 的 1 USD 惯例折算，拒绝独立 market peg 猜测）。
  - q2 偏移毛利 = 73.154043 USD。
  - 104 次调用条件毛利合计 = 671.473961 USD。
- **反事实小计 (Counterfactual Subtotal = Gross - L2 Declared Fees)**：
  - 情景 A：$671.473961 - 2.174367 = 669.299594\text{ USD}$。
  - 情景 B：$671.473961 - 1.646472 = 669.827489\text{ USD}$。

### 5.2 边界约束与不可实现性披露（四项未知）
1. **完整净收益（Full Net）状态严格判定为 UNKNOWN**：
   - 无法计算真实净利润，原因为以下四项基础数据在当前数据集中完全未知：
     - **L1 费用未知**：Rollup calldata batch posting 费用完全未知；
     - **实际收据费用未知**：tracegas 属于节点纯执行模拟，不等于链上真实打包收据（receipt）的扣款；
     - **资金与利息成本未知**：闪电贷与库存代币的借贷利息及资金占用成本未知；
     - **多笔交互竞夺不可实现**：52 个计划属于单状态 J 类替代路径（竞争相同流动性池），在真实链上有序执行时，前一笔交易执行将改变状态导致后续交易失效，累加毛利润具有互斥性，绝不可视为实际可获得现金。
2. **严禁预测每小时美元收益率**：由于有效观测窗口仅为 1434.67 秒且计划间存在状态替代冲突，禁止将数据线性外推为每小时或每日收益。
3. **盲发（Blind-spray）策略局限性**：实盘盲发套利单需要确切的到达率（arrival rates）以及每笔失败调用的 L1 基础开销；在当前数据缺失下，本台账仅作为事后描述性审计，不得作为实盘决策依据。
4. **历史范围维持**：本报告不对早期失败的 old gas budget scope 进行任何修补，专注于新基线的独立事实审计。

---

## 6. 测试集验证与交付物校验

本模块配套独立测试集 `test_t008_baseline_attempt_cost_ledger.py`，完整覆盖 9 项硬性测试指标，全部测试在外部非清理 TMPDIR 下运行并无损保留 fixtures。

### 测试执行结果
```text
test_all_fees_includes_skips: ok
test_duplicate_conflict: ok
test_e2e_actual_dataset: ok
test_hex_int_conflict: ok
test_mismatched_trace_identity: ok
test_token_price_unknown: ok
test_typed_canonical_false: ok
test_unknown_profit_not_zero: ok
test_zero_or_bool_gas_prices: ok

Ran 9 tests in 0.180s
OK
```

### 交付清单与源码校验
- **核心工具**：`tools/chain_census/t008_baseline_attempt_cost_ledger.py`
- **单元测试**：`test_t008_baseline_attempt_cost_ledger.py`
- **分析报告**：`ops/tri3/T008_BASELINE_ATTEMPT_COST_LEDGER_CN.md`
- **台账制品**：`/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T008_offline_attemptcost/t008_baseline_attempt_cost_ledger.json`
