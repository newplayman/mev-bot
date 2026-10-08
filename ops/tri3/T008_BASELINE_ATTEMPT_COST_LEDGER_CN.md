# T008w 基线候选单尝试成本台账与风险暴露分析（Worker 交付审计）

## 1. 范围、数据源与严格 6 字段关联合格性

本项研究针对被 P4 截断的新基线数据集进行完全离线的 call-rootgas 成本敞口台账审计。运行窗口为截断的 1434.6721148439974 秒，不是 60 分钟完整窗口，严禁进行每小时美元收益率外推。
数据集包含 52 个候选套利单（candidate_seq 1 至 52），在相邻时隙偏移（q1 对应偏移量 1，q2 对应偏移量 2）下分别进行模拟，共计 104 次 would-attempt 调用。

**数据源与动态源码核验**：
- 源码哈希不采用写死静态判词，而是通过 `git show` 从 9c 提交（`9c6884f0f1c923ffa84c197da8913b9856125939`）实际读取计算比对：
  - `rh_plan/src/abi.rs`: `8e0def21e576b34b28e6fb0ee580097f1509b05da123b2cbb43525aeb8c1f344`
  - `rh_plan/src/range_guard.rs`: `2e47204b7abad152afc90a659e81c3a3b2b08ab214f56ede82782987472994aa`
  - `rh_plan/src/plan.rs`: `daad0bc09852fd0b52affb9e3bc8d31bc9eb2bb03dcb4de0ce87a8150e35d44b`
  - `rh_signer/src/abi.rs`: `09ea633f613b62ad3236b74521267a6df81a978d0beb742cb99bac7e24211326`
- 关联与数据一致性验证结论（动态判据拼装）：
  - **6 字段及约束关联**：通过 `(calldata_utf8_sha, block_hash, from, to, gas_limit_int, value)` 以及 `(candidate_seq, target_block)` 实现严格唯一关联。
  - **关联判定**：104 次 fillsim 与 tracegas 记录通过 6 字段及类型约束实现精确匹配（匹配数=104，未知失败行=0，规范链校验 `require_canonical` 严格为 True，RPC 状态 `rpc_ok` 严格为 True，十六进制十六位解析值 `root_gas_used_raw` 与整数字段 `root_gas_used_int` 严格相等，且全部 `root_gas_used_int <= gas_limit_int`）。
  - **分类结果**：104 次调用严格分类为 71 次 `ArbExecuted`（E）与 33 次 `ArbSkipped`（S）（E 占比=0.6827，S 占比=0.3173）。执行事件的 4-word 数据体（方向、输入量、最小利润、实现毛利）与跳过事件的 2-word 数据体（守卫索引、观测值）全部直接从 executor (`0x742a5a4734c8fd002c7d0a4a6c868873cb34718d`) 原始日志 topic/data 解析。

---

## 2. Rootgas 消耗统计与整数量化指标（技术总工作量）

两 offset（q1 与 q2）互斥，总体 104 次调用反映的是技术总工作量（technical workload: total attempts executed/simulated across both offsets），不能作为累加策略账。
所有 rootgas 指标基于 tracegas 记录的整数字段计算，杜绝浮点精度偏差。

| 统计范畴 | 调用次数 n | 消耗总 Gas (sum) | 最小 Gas (min) | 中位数 Gas (median) | 最大 Gas (max) | 占工作量 Gas 比例 |
|---|---:|---:|---:|---:|---:|---:|
| **总体工作量 (All 104)** | 104 | 31,281,661 | 44,753 | 413,293 | 540,405 | 100.0000% |
| **执行成功 (ArbExecuted)** | 71 | 29,700,910 | 286,232 | 415,860 | 540,405 | 94.9470% |
| **守卫跳过 (ArbSkipped)** | 33 | 1,580,751 | 44,753 | 45,583 | 54,366 | 5.0530% |
| **q1 偏移量 (全部)** | 52 | 17,260,947 | 44,753 | 414,576 | 540,405 | 55.1791% |
| └─ q1 执行成功 (E) | 40 | 16,688,792 | 286,232 | 416,400 | 540,405 | 53.3499% |
| └─ q1 守卫跳过 (S) | 12 | 572,155 | 44,753 | 45,583 | 54,366 | 1.8292% |
| **q2 偏移量 (全部)** | 52 | 14,020,714 | 44,753 | 411,368 | 540,405 | 44.8209% |
| └─ q2 执行成功 (E) | 31 | 13,012,118 | 286,232 | 415,319 | 540,405 | 41.5971% |
| └─ q2 守卫跳过 (S) | 21 | 1,008,596 | 44,753 | 45,583 | 54,366 | 3.2238% |

### 守卫跳过客观观测与反事实节省撤销说明
- **客观观测**：33 次跳过累计消耗 1,580,751 gas，占总技术工作量 rootgas 比例为 5.0530%（q1 跳过消耗 572,155 gas 占 q1 的 3.3147%，q2 跳过消耗 1,008,596 gas 占 q2 的 7.1936%）。
- **口径撤销与合规修正**：
  - 执行组均值（418,322 gas）与跳过组均值（47,901 gas）之差（370,421 gas）是**两个不同样本组的观测均差**，**不是相同尝试在未保护下的反事实节省**。
  - 严禁将组间均差声称为“88.5492% 保护降费”；此说法已依规彻底撤销。
  - 撤销“事前不可避免”等主观表述。
  - 撤销自造的“skip < 10% 作为 PASS 判据”；本台账仅客观报告观测 gas 数量与比例，不认证喷射 EV 或护栏盈利性。

---

## 3. 申报费率双情景与各 Offset 独立策略账

各候选单在两个 offset（q1 和 q2）上是针对同一批机会在两个不同时隙的尝试，其联合执行顺序与相互影响未知。因此，**各 offset 独立建账，严禁将 q1 与 q2 的金额直接相加作为单一策略的实现账**。

### 3.1 资产定价与双费率规则（精确 Decimal 核算）
1. **WETH 定价**：使用每笔 public order 显式包含的 `eth_price_usd_used`（在 baseline 数据中浮动于 2576.81 至 2579.53 USD 之间），不再使用全局硬编码静态价格。
2. **USDG 定价**：声明 quote 日志支持价格为 1.0 USD，不进行任何独立 market peg 猜测。
3. **缺价策略**：若缺少价格或价格为非正/布尔/非有限数，保持 unknown 并拒绝处理，严禁以 0 替代（nozero）。
4. **费率分离**：Fee A 取自 `candidate.gas_price_wei`，Fee B 取自 `candidate_order.gas_price_wei`。两者独立解析，严格禁止 fallback 猜测对方。

### 3.2 Offset q1 独立策略账 (52 Attempts)
- **E 组毛利 (Conditional Gross, 40 次执行)**：
  - WETH 部分：$230,310,750,130,163,207\text{ wei} = 0.230310750130163207\text{ WETH}$，折合 $593.8122770669836493780745141\text{ USD}$
  - USDG 部分：$4,507,641\text{ raw units} = 4.507641\text{ USDG}$，折合 $4.507641\text{ USD}$
  - 毛利合计：**598.3199180669836493780745141 USD**
- **申报 L2 费用与反事实小计**：
  - **情景 A（Candidate 申报费率）**：
    - All 52 尝试申报费：$1.200766022458340541349417033\text{ USD}$
    - 仅 E 比较基准（40 次）：$1.155652014114771106480306500\text{ USD}$
    - 跳过附加费（12 次）：$0.0451140083435694348691105332\text{ USD}$
    - 反事实小计 A (Gross - Fee A)：**597.1191520445253088367250971 USD**
  - **情景 B（Order 观察费率）**：
    - All 52 尝试申报费：$0.9075812384044706765160996848\text{ USD}$
    - 仅 E 比较基准（40 次）：$0.8688387897934667597962976000\text{ USD}$
    - 跳过附加费（12 次）：$0.0387424486110039167198020848\text{ USD}$
    - 反事实小计 B (Gross - Fee B)：**597.4123368285791787015584144 USD**

### 3.3 Offset q2 独立策略账 (52 Attempts)
- **E 组毛利 (Conditional Gross, 31 次执行)**：
  - WETH 部分：$27,179,775,343,812,910\text{ wei} = 0.02717977534381291\text{ WETH}$，折合 $70.07785905762993527773131931\text{ USD}$
  - USDG 部分：$3,076,184\text{ raw units} = 3.076184\text{ USDG}$，折合 $3.076184\text{ USD}$
  - 毛利合计：**73.15404305762993527773131931 USD**
- **申报 L2 费用与反事实小计**：
  - **情景 A（Candidate 申报费率）**：
    - All 52 尝试申报费：$0.9736014297485003382903051082\text{ USD}$
    - 仅 E 比较基准（31 次）：$0.8981728369867241146748076500\text{ USD}$
    - 跳过附加费（21 次）：$0.0754285927617762236154974582\text{ USD}$
    - 反事实小计 A (Gross - Fee A)：**72.18044162788143493944101420 USD**
  - **情景 B（Order 观察费率）**：
    - All 52 尝试申报费：$0.7388907712712680948376272848\text{ USD}$
    - 仅 E 比较基准（31 次）：$0.6774266738880672194576504000\text{ USD}$
    - 跳过附加费（21 次）：$0.0614640973832008753799768848\text{ USD}$
    - 反事实小计 B (Gross - Fee B)：**72.41515228635866718289369203 USD**

### 3.4 跨 Offset 联合非可实现诊断（Explicit Nonrealizable Diagnostic）
两 offset 累加值仅作为技术诊断指标（diagnostic only），绝非单一策略可实现的现金账：
- 诊断合并毛利：$671.4739611246135846558058334\text{ USD}$
- 诊断合并情景 A 费用：$2.174367452206840879639722141\text{ USD}$
- 诊断合并情景 B 费用：$1.646472009675738771353726970\text{ USD}$
- 诊断合并反事实小计 A：$669.2995936724067437761661113\text{ USD}$
- 诊断合并反事实小计 B：$669.8274891149378458844521064\text{ USD}$
- **不可实现性根本说明**：q1 与 q2 针对相同 52 个候选机会。其联合执行顺序与状态变化未知，根毛利与费用之净值状态（netfull）严格为 **UNKNOWN**。

---

## 4. 多维切分与样本退化（Degeneracy）自检报告

根据第一性原理，样本量 $n < 5$ 的子档位缺乏统计置信度，必须标记退化并剔除出总裁决。
所有切分分组与守卫 cohort 的累计计算全程使用 `Decimal`，杜绝 `float` 累加漂移。

### 4.1 计价资产切分 (Asset Split)
- **WETH (`0x0bd7...`)**：78 次尝试（39 个计划 × 2 个偏移），样本量 78 $\ge 5$，状态 NORMAL。
  - 总 rootgas = 23,293,923；E=51 次，S=27 次。
- **USDG (`0x5fc5...`)**：26 次尝试（13 个计划 × 2 个偏移），样本量 26 $\ge 5$，状态 NORMAL。
  - 总 rootgas = 7,987,738；E=20 次，S=6 次。

### 4.2 触发守卫索引切分 (Coarse Guard Index Split)
针对 33 次跳过调用的触发守卫进行分类（Decimal 精确费用）：
- **Guard 0**：触发 24 次（样本量 24 $\ge 5$），状态 NORMAL。
  - 消耗 gas 统计：sum=1,094,984，min=44,753，median=45,583，max=48,210。
  - 情景 A 申报费用 = $0.0834382583804822080354146059\text{ USD}$
  - 情景 B 申报费用 = $0.0652251842823023249156475696\text{ USD}$
- **Guard 1**：触发 9 次（样本量 9 $\ge 5$），状态 NORMAL。
  - 消耗 gas 统计：sum=485,767，min=50,947，median=54,350，max=54,366。
  - 情景 A 申报费用 = $0.0371043427248634504491933855\text{ USD}$
  - 情景 B 申报费用 = $0.0349813617119024671841314000\text{ USD}$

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

## 5. 边界披露与不可知事实（UNKNOWN）

1. **完整净收益（Full Net）状态严格判定为 UNKNOWN**：
   - 无法计算真实净利润，原因为以下基础数据在当前数据集中完全未知：
     - **L1 费用未知**：Rollup calldata batch posting 费用完全未知；
     - **实际收据费用未知**：tracegas 属于节点纯执行模拟，不等于链上真实打包收据（receipt）的扣款；
     - **资金与利息成本未知**：闪电贷与库存代币的借贷利息及资金占用成本未知；
     - **多笔交互竞夺与联合顺序未知**：52 个计划属于单状态 J 类替代路径（竞争相同流动性池），在真实链上有序执行时，前一笔交易执行将改变状态导致后续交易失效，累加毛利润具有互斥性，绝不可视为实际可获得现金；
     - **q1 与 q2 两 offset 的联合执行顺序与相互影响未知**。
2. **严禁预测每小时美元收益率**：由于有效观测窗口仅为 1434.67 秒且计划间存在状态替代冲突，禁止将数据线性外推为每小时或每日收益。
3. **盲发（Blind-spray）策略局限性**：实盘盲发套利单需要确切的到达率（arrival rates）以及每笔失败调用的 L1 基础开销；在当前数据缺失下，本台账仅作为事后描述性审计，不得作为实盘决策依据。
4. **不复活旧 gas budget 任务**：专注于当前新基线的独立事实审计。

---

## 6. 测试集验证与交付物校验

本模块配套独立测试集 `test_t008_baseline_attempt_cost_ledger.py`，完整覆盖 15 项硬性测试指标，全部测试在外部非清理 TMPDIR 下运行并无损保留 fixtures。

### 测试执行结果
```text
test_author_is_worker_not_primary: ok
test_decimal_precision_and_guard_cohort_no_float_sum: ok
test_duplicate_conflict: ok
test_dynamic_git_source_sha_verification: ok
test_e2e_actual_dataset: ok
test_fee_a_and_fee_b_independent_no_fallback: ok
test_hex_int_conflict: ok
test_mismatched_trace_identity: ok
test_no_counterfactual_saving_claim_and_no_arbitrary_skip_gate: ok
test_null_or_unknown_price_rejected: ok
test_per_order_different_eth_prices: ok
test_two_slots_not_cash_added: ok
test_typed_canonical_false: ok
test_unknown_profit_not_zero: ok
test_zero_or_bool_gas_prices: ok

Ran 15 tests in 2.348s
OK
```

### 交付清单与源码校验
- **核心工具**：`tools/chain_census/t008_baseline_attempt_cost_ledger.py`
- **单元测试**：`test_t008_baseline_attempt_cost_ledger.py`
- **分析报告**：`ops/tri3/T008_BASELINE_ATTEMPT_COST_LEDGER_CN.md`
- **台账制品**：`/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T008_offline_attemptcost/t008_baseline_attempt_cost_ledger.json`
- **交付元数据**：`/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T008_offline_attemptcost/worker_delivery.json`


## 二级独立验收限定 2026-10-08T07:08:01.334359+00:00

按两互斥offset分开的52调用账已独核：q1 E40/S12/rootgas17260947，候选声明费率L2曝光1.2007660224583405413494170332USD（S0.0451140083435694348691105332）；q2 E31/S21/rootgas14020714，费用0.9736014297485003382903051082USD（S0.0754285927617762236154974582）。publicorder费率另情景q1 .9075812384044706765160996848USD/q2 .7388907712712680948376272848USD。两槽各自现金假设，不相加策略收益；只有技术call数量/gas工作量能汇总。完整net/L1/实际paid/喷射EV/h未知；E/S平均gas差不是反事实节省。初版文字Skip费用.109321USD不对JSON、worker冒primary与总槽策略现金拒收，唯一修正版作者worker且分槽，当前各槽3组×2政策数字主核误差<1e-23USD（Decimal28位显示舍入，主65位精确账保留），不宣称所有未来输入严格parser已认证。
