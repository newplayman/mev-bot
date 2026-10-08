# T008u 新基线双偏移成对动态与执行守卫普查报告 (New Baseline Paired Offsets Dynamics)

**执行模式**: 离线前台执行 (Foreground Offline Only)  
**执行模型**: `gemini-3.8-flash-medium`  
**负向结论政策**: 负向结论接受，严禁粉饰 (NEGATIVE_FINDINGS_ACCEPTED_WITHOUT_WHITEWASHING)  
**退化判据政策**: 小样本 ($n < 5$) 与零分母显式标记 `DEGENERATE` 并排除出有效总判 (DEGENERATE_BINS_EXCLUDED_FROM_PRIMARY_SOLVENCY)  
**执行时间**: 2026-10-08T06:28:40Z (UTC)  

---

## 1. 任务背景与核心公理

本任务针对 T008 离线环境下的实际 52 计划新基线数据集 (`baseline_p4_stopped`)，分析同一套套利计划在偏移量 $q1$ (offset = 1) 与 $q2$ (offset = 2) 跨区块高度状态下的双偏移成对动态 (Paired Dynamics)。

### 1.1 核心审计公理与约束
1. **真实新基线数据集隔离**: 严格限定于本次实际 52-plan 新基线数据，严禁混入旧 T01819 或已完成的 7 计划 T007h 数据，严禁混入同目标状态不同计划的 J-scope 交叉分析。
2. **截断窗口与无完全证书事实**: 新基线有效运行时长为 **1434.6721148439974** 有效秒 (截断于 P4 窗口)，不具备 1 小时完整运行证明 (no hour complete certificate)，全程离线，无链上 RPC 交互。
3. **严格 7 字段成对分组**: 必须依据全量 7 字段 `(candidate_seq, order_id, calldata_utf8_sha, from, to, gas, value)` 严格分组，要求 $q1$ 与 $q2$ 必须属于完全一致的计划 (Same Plan)。预期共 52 组完整对、104 次底层调用。
4. **规范与类型化真值校验**:
   - `require_canonical == True` (类型化布尔真值，排除非规范分支)；
   - `target_block == quote_block + offset`；
   - 执行器 `0x742a5a4734c8fd002c7d0a4a6c868873cb34718d` 4-word `ArbExecuted` 事件 (direction, amount_in, min_profit, realized_profit_raw) 必须与 calldata 实际 ABI 严格匹配；
   - `ArbSkipped` 实际触发事件 topic0 必须为 `0xdabaccfdb5df33669c16964896b9676ba15a3c2c032512c61294124894b835ad`，严禁误用旧规格中的错误哈希 `0x8e83344d...`；
   - 未知或缺失不可直接视为 failed fill；严格区分 RPC 错误 vs 业务跳过 (ArbSkipped)，严禁盲信 status 字符串。
5. **公共显式资产定价 (零回退)**:
   - 资产价格与精度必须显式匹配已知公布值，严禁任何 fallback 猜测；
   - WETH (`0x0bd7d308f8e1639fab988df18a8011f41eacad73`): 精度 18，价格 2578.3089878843375 USD；
   - USDG (`0x5fc5360d0400a0fd4f2af552add042d716f1d168`): 精度 6，价格 1.0 USD；
   - USDC (`0x2c03d64e101735a703bc7d7f7fa083ee91e5d326`): 精度 6，价格 1.0 USD。
6. **现金核算守恒与非 IID 认证**:
   - $\sum (q1 + q2)$ **绝非可变现现金**！$q1$ 与 $q2$ 是同一计划在不同区块高度状态下的互斥条件分支，两者相加毫无物理现金意义；
   - 52 个候选计划仅代表条件模拟的部分成交片段，**严禁换算或预测每小时美元营收 ($/h)**；
   - 数据不满足独立同分布假设 (No hypothesis IID)，不提供任何置信区间证明认证。

---

## 2. 只读凭证输入清单与 SHA256 冻结哈希

所有输入文件均处于物理只读锁定状态：

| 输入凭证名称 | 存储路径 | SHA256 校验和 | 状态 |
| :--- | :--- | :--- | :--- |
| **模拟执行日志** | `.../baseline_p4_stopped/results/fillsim.jsonl` | `6f58056ee41a2bf5934b68088d3e62af7eaa0f324459bb5198f39d5e0b347a81` | 只读锁定 (104 行) |
| **Gas 追踪日志** | `.../baseline_p4_stopped/results/tracegas.jsonl` | `71087924fb2cf441879c42d218297f51b6df634c085520b2cfab0a212999aff7` | 只读锁定 (104 行) |
| **计划配置文件** | `.../T007b_shadowinputs/plan_config.json` | `bde4fd80e964a9c048f02768b24af46d63fb7a036fdea0dadeda9df09551f6ba` | 只读锁定 |
| **主方对矩阵参考** | `.../T008_offline_baselinepaired/primary_independent_pair_matrix.json` | `aec98d600d826e3bd79e8bb61c9bd243fcff178fdbcb3ca7d02b5a98d2242e60` | 只读锁定 (52 计划) |
| **主方跨规模参考** | `.../T008_offline_crosssize/primary_independent_all_state_crosssize.json` | `8fb61dd7fc546b45a49479b4a4cb7cb0fca56627d3fa8f01b52f6c9d784a9611` | 只读锁定 |
| **主方状态替选参考** | `.../T008_offline_statealternatives/primary_independent_raw_sim_alternatives.json` | `6a3d6baaeafc94975ba0b1f7e341fb00c0b89f5bc39f1503c80c2f8f747805d2` | 只读锁定 |

### 2.1 底层 Rust 源码冻结哈希 (Commit 9c6884f0f1c923ffa84c197da8913b9856125939)
- `rh_plan/src/abi.rs`: `8e0def21e576b34b28e6fb0ee580097f1509b05da123b2cbb43525aeb8c1f344`
- `rh_plan/src/range_guard.rs`: `2e47204b7abad152afc90a659e81c3a3b2b08ab214f56ede82782987472994aa`
- `rh_plan/src/plan.rs`: `daad0bc09852fd0b52affb9e3bc8d31bc9eb2bb03dcb4de0ce87a8150e35d44b`
- `rh_signer/src/abi.rs`: `09ea633f613b62ad3236b74521267a6df81a978d0beb742cb99bac7e24211326`

---

## 3. 52 组双偏移配对与 2x2 状态转移矩阵

### 3.1 7 字段分组结果
对 `fillsim.jsonl` 中 104 条原始模拟调用，提取 7 字段复合键：
`(candidate_seq, order_id, calldata_utf8_sha, from, to, gas, value)`
- 唯一计划组合数: **52 组**；
- 原始调用总数: **104 次**；
- 每组包含调用数: 恰好 **2 次**，分别对应 offset = 1 ($q1$) 与 offset = 2 ($q2$)；
- 目标区块验证: 所有 104 条调用的 `target_block` 均严格满足 `target_block == quote_block + offset`；
- Trace Join 验证: 104 条记录与 `tracegas.jsonl` 完全逐行对齐，`require_canonical == True`，`rpc_ok == True`，`gas_status == "VALID"`。

### 3.2 2x2 状态转移矩阵
根据 $q1$ (offset 1) 与 $q2$ (offset 2) 的执行结果 ($E$: ArbExecuted, $S$: ArbSkipped)，形成 2x2 转移矩阵：

| 转移类型 ($q1 \to q2$) | 计划数量 ($n$) | 占比 | 判据状态 | 物理含义说明 |
| :--- | :--- | :--- | :--- | :--- |
| **$E \to E$** | **31** | 59.62% | 有效 ($n \ge 5$) | 计划在 offset 1 与 offset 2 均满足守卫并成功执行 |
| **$E \to S$** | **9** | 17.31% | 有效 ($n \ge 5$) | 计划在 offset 1 执行成功，但在 offset 2 被价格守卫跳过 (利润流失) |
| **$S \to E$** | **0** | 0.00% | **DEGENERATE** ($n < 5$) | 计划在 offset 1 被跳过但在 offset 2 执行 (实际数据中为 0 例) |
| **$S \to S$** | **12** | 23.08% | 有效 ($n \ge 5$) | 计划在 offset 1 与 offset 2 均因价格守卫被跳过 |
| **合计** | **52** | 100.00% | - | - |

- **$q1$ 阶段执行总数 ($q1E$)**: $31 + 9 = 40$ 笔；
- **$q2$ 阶段执行总数 ($q2E$)**: $31 + 0 = 31$ 笔；
- **执行笔数差值 ($q2E - q1E$)**: $31 - 40 = -9$ 笔 (净减少 9 笔执行)。

---

## 4. 按计价资产划分的毛利与成对差值计算

使用公共显式资产定价，在各资产原生精度下计算并精确折算为 USD：

### 4.1 资产维度统计核算明细

#### 1. USDG 计价资产 (`0x5fc5360d0400a0fd4f2af552add042d716f1d168`)
- 资产精度: 6 decimals，显式价格: 1.0 USD；
- 涉及计划对数: **13 对**；
- 状态分布:
  - $E \to E$: 8 对
  - $E \to S$: 3 对 (**DEGENERATE**, $n = 3 < 5$)
  - $S \to E$: 0 对 (**DEGENERATE**, $n = 0 < 5$)
  - $S \to S$: 2 对 (**DEGENERATE**, $n = 2 < 5$)
- $q1$ 毛利: `4.507641` USDG = **`4.5076410` USD**；
- $q2$ 毛利: `3.076184` USDG = **`3.0761840` USD**；
- 成对毛利差值 ($q2 - q1$): `-1.431457` USDG = **`-1.4314570` USD**；
- $E1 \to S2$ 流失毛利暴露: `1.640939` USDG = **`1.6409390` USD**；
- $S1 \to E2$ 新增毛利暴露: `0` USDG = **`0` USD**。

#### 2. WETH 计价资产 (`0x0bd7d308f8e1639fab988df18a8011f41eacad73`)
- 资产精度: 18 decimals，显式价格: 2578.3089878843375 USD；
- 涉及计划对数: **39 对**；
- 状态分布:
  - $E \to E$: 23 对
  - $E \to S$: 6 对 ($n = 6 \ge 5$)
  - $S \to E$: 0 对 (**DEGENERATE**, $n = 0 < 5$)
  - $S \to S$: 10 对 ($n = 10 \ge 5$)
- $q1$ 毛利: `0.230310750130163207` WETH = **`593.8122770669836493780745141` USD**；
- $q2$ 毛利: `0.027179775343812910` WETH = **`70.07785905762993527773131931` USD**；
- 成对毛利差值 ($q2 - q1$): `-0.203130974786350297` WETH = **`-523.7344180093537141003431949` USD**；
- $E1 \to S2$ 流失毛利暴露: `0.203682254412762302` WETH = **`525.1557872249693064031542563` USD**；
- $S1 \to E2$ 新增毛利暴露: `0` WETH = **`0` USD**。

### 4.2 全资产总额核算汇总

| 统计指标 | 数值 (USD) | 与主方独立计算结果核对 |
| :--- | :--- | :--- |
| **$q1$ 条件总毛利** | **`598.3199180669836493780745141`** | 与主方 `598.3199180669836493780745140703625` 完全一致 |
| **$q2$ 条件总毛利** | **`73.15404305762993527773131931`** | 与主方 `73.1540430576299352777313192971250` 完全一致 |
| **成对毛利总差值 ($q2 - q1$)** | **`-525.1658750093537141003431948`** | 负向差值，偏移导致条件毛利减少 525.17 USD |
| **$E1 \to S2$ 流失毛利总暴露** | **`526.7967262249693064031542563`** | 流失毛利总额 526.80 USD |
| **$S1 \to E2$ 新增毛利总暴露** | **`0`** | 0 例，新增毛利为 0 |

---

## 5. 价格守卫违规与微观案例分析

### 5.1 $E1 \to S2$ 典型案例深度剖析 (Seq 2)
在候选计划第 2 组 (`candidate_seq = 2`, `order_id = lr-rhengine1791425892-315-05ec04d9f3`) 中：
- **$q1$ 阶段 (offset = 1)**:
  - 目标区块: `82970170`，哈希: `0x3ca999f64f3ff10c22a86c24a4801310d7736f3f90f740ceda9c2ea156b2eb55`；
  - 模拟结果: **ArbExecuted**；
  - 交易输入金额: `3878511088853481472` wei WETH (与 calldata 完全一致)；
  - 最低利润承诺: `32694333266561` wei WETH (与 calldata 完全一致)；
  - 实际实现毛利: `130255811142166789` wei WETH (折合 `335.8394625292419163155822301` USD)；
  - 执行器日志地址: `0x742a5a4734c8fd002c7d0a4a6c868873cb34718d`。
- **$q2$ 阶段 (offset = 2)**:
  - 目标区块: `82970171`，哈希: `0x6ba43e399f092ae8a24fd6a0ff657541b982ef7e1ff931420cd7e0bf19d9f153`；
  - 模拟结果: **ArbSkipped**；
  - 触发守卫索引: `guard_index = 1`；
  - 观测价格 (`observed`): `6470111500234087404647586171487`；
  - 合约声明下界 (`lo`): `6474213276918103282116774402202`；
  - 合约声明上界 (`hi`): `6655377496927043569073874296124`；
  - **违规距离计算 (Breach Delta)**:
    $$\Delta_{\text{breach}} = \text{lo} - \text{observed} = 6474213276918103282116774402202 - 6470111500234087404647586171487 = 4101776684015877469188230715$$
  - **物理因果定位**: 观测值跌破下界，差值为 `4.101776684e27`，触发执行器合约内部 `revert / emit ArbSkipped`。
  - **金额恒定性验证**: $q1$ 与 $q2$ 的 `amount_in` 均为 `3878511088853481472`，跨 offset 保持有限恒定输入，绝无动态调仓；
  - **因果隔离公理**: 前后状态对比仅代表目标区块状态下的模拟评估，绝非触发因果关系，亦不代表当前钱包余额。

### 5.2 $S1 \to E2$ 观察事实
- 在 52 个计划对中，未观察到任何一例从跳过变为执行的计划 ($S1 \to E2 = 0$)；
- 该分类样本量 $n = 0 < 5$，判据标记为 **DEGENERATE**，不可据此得出“后续区块绝对无法出现新机会”的一般性结论。

### 5.3 $E1 \to E2$ 利润变动分析
在 31 组双执行计划中：
- 利润保持恒定不变者: 17 组；
- 利润发生波动者: 14 组 (6 组利润增加，8 组利润减少)；
- 说明即使价格守卫未被击穿，区块状态的微小变化亦直接导致 Uniswap V3/V4 池内实际撮合滑点变动。

---

## 6. 六大反例场景审计与单元测试证明

本工具在实现及测试中严格构建了 6 种反例检测机制，全部通过断言拦截：

1. **`missingoffset` (缺失偏移)**: 若某计划仅存在 1 条调用（例如只有 $q1$ 缺少 $q2$），严格报错中断，拒绝计算不完整对；
2. **`reversedoffset` (偏移反序)**: 若 $q2$ 区块高度小于等于 $q1$ 或偏移量出现负值，严格报错拒绝；
3. **`duplicateconflictsameplan` (同计划重复或冲突)**: 同一 7 字段键下若出现多于 2 条调用或存在冲突 calldata，严格报错中断；
4. **`numericmoneybool/nonfinite` (非有限或布尔金额)**: 交易金额或利润出现布尔值 (`True`/`False`)、`NaN`、`Infinity` 时，严格抛出 `TypeError` 拒绝；
5. **`wrongexecutor/topic/tokenpadding` (错误执行器/主题/地址填充)**:
   - 执行器非 `0x742a...718d` 抛出地址不匹配错误；
   - `ArbExecuted` 中 topic1/topic2 前 12 字节非零填充抛出 `Dirty address padding`；
   - `ArbSkipped` 误用旧规格 topic0 `0x8e83344d...` 时抛出 `Observed wrong spec topic0` 明确拦截；
6. **`firstwinquoteassetfallbackdeny` (首赢资产禁止回退)**: 遇到未在公共价格表中声明的 quote asset 时，严格抛出 `DENIED_FALLBACK` 异常，严禁私自估值。

---

## 7. 交付文件完整性与 SHA256 哈希

所有产出文件与测试套件均已物理落盘：

| 文件名称 | 相对路径 / 绝对路径 | SHA256 校验和 |
| :--- | :--- | :--- |
| **普查脚本** | `tools/chain_census/t008_new_baseline_paired_offsets.py` | `1516c02333172109487bc2fb235e7ff51ba7d9385027d0bd03e6494894515ebf` |
| **测试套件** | `test_t008_new_baseline_paired_offsets.py` | `ca85fa76b8a63d51e996ff0f365e5cd570f9998dfc91cf0e86ef0c2cbac8d8ae` |
| **成对矩阵** | `.../T008_offline_baselinepaired/worker_paired_offset_matrix.json` | `f0c0dd67ccd4b700632d494f54b21abc6ce7c781fab3d4dc632097eb91c563da` |
| **普查汇总** | `.../T008_offline_baselinepaired/worker_paired_offset_summary.json` | `65e3cc1eac12143cfa547fea8f3de706d00b90a50550d361b44869bf018abbf4` |

---

## 8. 测试执行控制台输出记录 (Pytest Stdout)

```text
============================= test session starts ==============================
platform darwin -- Python 3.13.2, pytest-8.1.1, pluggy-1.6.0 -- /Library/Frameworks/Python.framework/Versions/3.13/bin/python3.13
cachedir: .pytest_cache
rootdir: /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-census-t008-baselinepaired
plugins: respx-0.22.0, anyio-4.9.0, asyncio-0.23.7
asyncio: mode=Mode.STRICT
collecting ... collected 10 items

test_t008_new_baseline_paired_offsets.py::TestT008ActualBaseline::test_actual_52_pairs_complete_and_matrix PASSED [ 10%]
test_t008_new_baseline_paired_offsets.py::TestT008ActualBaseline::test_dynamic_verdicts_flip_with_data_variables PASSED [ 20%]
test_t008_new_baseline_paired_offsets.py::TestCounterexamples::test_counterexample_1_missing_offset PASSED [ 30%]
test_t008_new_baseline_paired_offsets.py::TestCounterexamples::test_counterexample_2_reversed_offset PASSED [ 40%]
test_t008_new_baseline_paired_offsets.py::TestCounterexamples::test_counterexample_3_duplicate_conflict_same_plan PASSED [ 50%]
test_t008_new_baseline_paired_offsets.py::TestCounterexamples::test_counterexample_4_numeric_money_bool_or_nonfinite PASSED [ 60%]
test_t008_new_baseline_paired_offsets.py::TestCounterexamples::test_counterexample_5_wrong_executor_topic_token_padding PASSED [ 70%]
test_t008_new_baseline_paired_offsets.py::TestCounterexamples::test_counterexample_6_firstwin_quote_asset_fallback_deny PASSED [ 80%]
test_t008_new_baseline_paired_offsets.py::TestABIWordDecoders::test_parse_u8_dirty_bits PASSED [ 90%]
test_t008_new_baseline_paired_offsets.py::TestABIWordDecoders::test_parse_address_dirty_bits PASSED [100%]

============================== 10 passed in 0.31s ==============================
```

---

## 9. 动态拼装最终裁决 (Zero Hardcoded Conclusion)

所有结论语句均由判据变量依据实际数据条件组装：

1. **流失判定 (Lost Evaluation)**:  
   `观察到 9 组计划从 offset 1 执行转移为 offset 2 跳过 (E1->S2)，直接导致条件模拟总毛利流失 526.7967262249693064031542563 USD`
2. **新增判定 (New Evaluation)**:  
   `在 offset 2 下新增执行计划数为 0 组 (S1->E2 = 0，该分类样本退化 DEGENERATE 并排除出总判)`
3. **综合差值判定 (Aggregate Change)**:  
   `offset 2 相比 offset 1 条件毛利总差值为 -525.1658750093537141003431948 USD (减少 525.1658750093537141003431948 USD)`
4. **负向结论政策声明**:  
   `本普查接受负向结论（offset 2 导致大幅利润流失），此为物理状态变化与价格守卫拦截之真实反映，严禁粉饰。`
5. **现金与非 IID 警告**:  
   `Sum(q1+q2) 绝非可提取现金，52 组候选仅为固定区块状态下的条件模拟片段，严禁折算为每小时预测营收；无独立同分布 (IID) 假设与置信区间认证。`
