# T009 节点同机配对采样实际 AMM 满足后 Raw Remaining 台账报告

## 1. 任务背景与核心准则

本任务为针对节点同机配对采样的实际 AMM 满足输出后 `rawremaining` 台账分析。
严格遵循第一性原理与以下基准约束：
1. **禁止写死结论性语句**：所有裁决与结论文案均由判据变量拼装，随数据真实翻转。结论为负或无实际数据（None）是可接受且符合客观事实的预期结果。
2. **禁止形容词替代计算**：任何数值关系必须给出具体数值与差值，无数据时显式说明「无法折算，原因是缺少同机配对实际 AMM 状态镜像」。
3. **退化判据显式标记与排除**：流动性接近 0、分母极小或样本不足时显式标记 `DEGENERATE` 并从汇总中剔除。
4. **不捏造虚假报价**：当前主输入 `T009_primary_actual_quoter_resolved_success_final_1244Z.json` 包含 4 笔真实订单，因同机配对 runtime 镜像尚未启动（处于 `PLANNED` 阶段），对真实 4 单如实输出 `rawremaining: None`，状态标记为 `NO_ACTUAL_AMM_STATE`，绝不虚构 0 或负数结论。
5. **重用 ce659 整型数学**：单区间内采用已接受的定点整型数学（`TickMath` / `SwapMath`）；触及或跨越间距边界时严格拦截（`REJECT_EXCEEDS_SPACING_BOUNDARY`），不无依据假定跨区间流动性或制造 zero L。
6. **代币与权限边界防御**：
   - 原生 ETH（`0x000...`）与 WETH（`0x0bd7...`）在缺少显式 `withdrawTo` 证明时严格标记为 `UNKNOWN`，不默认等价。
   - 缺失代币税率元数据时拒绝默认 0 税，严格标记为 `UNKNOWN`。
   - 严格采用 `actualResolved` 中对应 recipient 要求的 amount，不使用外部 `minamount` 或 API 预估输出。
   - 多 recipient 独立分账，禁止跨 token 或与 gas wei 进行混加混减。

---

## 2. 真实订单输入与台账分析 (Actual 4 Cohort)

### 2.1 输入源校验信息
- **输入文件路径**: `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_primary_actual_quoter_resolved_success_final_1244Z.json`
- **SHA-256**: `5ebb2fe69bdb4993db5f8f9951b63bb3a02c013c30aacbd571f2ddcd47b5ef9e`
- **订单总数**: 4
- **订单哈希独立性**: 4 笔全独立，对应链上 Dutch_V3 解析结果。

### 2.2 逐订单台账明细 (Ledger Entries)

| 订单哈希 (Order Hash) | 采样区块 (Head) | 相对成交流块差 (Delta Blocks) | 有效窗口耗时 (Eligible Time s) | 输入代币及数量 | 满足目标代币及要求给付量 (Required) | 实际 AMM 报价状态 | 剩余量 (Raw Remaining) | 动态裁决语句 (Verdict Text) |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| `0xae6a09232ea97ae9782ffeb7927b9453c4a71e7c49d3967be8278b666b2d3910` | 83299775 | 1 | 292.997 | `0x5fc5...1d168`<br>3,930,330,475 | `0x4524...7fcf9`<br>782,292,361,378,071,747,674,661 | `NO_ACTUAL_AMM_STATE` | `None`<br>(单位: `0x4524...`) | 订单[0xae6a0923...]@高度83299775 \| 判据[has_amm_state=False, status=NO_ACTUAL_AMM_STATE]: 缺失同机配对实际AMM状态，依据不捏造原则rawremaining记为None |
| `0x1810589feea917f07c45c057890937175300a4952fdeec5b46a9b3edfbbab006` | 83299897 | 6 | 287.545 | `0x5691...89870`<br>376,729,490,485,842,360,445,733 | `0x0000...00000` (Native)<br>1,839,265,167,468,428,748 | `NO_ACTUAL_AMM_STATE` | `None`<br>(单位: `0x0000...`) | 订单[0x1810589f...]@高度83299897 \| 判据[has_amm_state=False, status=NO_ACTUAL_AMM_STATE]: 缺失同机配对实际AMM状态，依据不捏造原则rawremaining记为None |
| `0xc07290dd3d45f53b704ae3577b001fa34e8ec11842971a963e9292e5d24d8e97` | 83310765 | 5 | 293.671 | `0x39db...c4571`<br>2,373,032,452,986,307,734,703 | `0x5fc5...1d168`<br>893,550,650 | `NO_ACTUAL_AMM_STATE` | `None`<br>(单位: `0x5fc5...`) | 订单[0xc07290dd...]@高度83310765 \| 判据[has_amm_state=False, status=NO_ACTUAL_AMM_STATE]: 缺失同机配对实际AMM状态，依据不捏造原则rawremaining记为None |
| `0xf80694fc2997e249a886816c2caadd49f8f3f6ae6652118da29900636c69228b` | 83311677 | 3 | 293.435 | `0x3ba5...4c09d`<br>293,977,072,068,076,709,263,157 | `0x5fc5...1d168`<br>837,517,113 | `NO_ACTUAL_AMM_STATE` | `None`<br>(单位: `0x5fc5...`) | 订单[0xf80694fc...]@高度83311677 \| 判据[has_amm_state=False, status=NO_ACTUAL_AMM_STATE]: 缺失同机配对实际AMM状态，依据不捏造原则rawremaining记为None |

### 2.3 真实订单汇总裁决变量
- `total_orders`: 4
- `count_success`: 0
- `count_no_amm`: 4
- `count_rejected`: 0
- `count_degenerate`: 0
- `is_cohort_degenerate`: False
- **动态汇总结论**: `汇总[total=4, no_actual_amm=4]: 所有4笔真实订单均处于NO_ACTUAL_AMM_STATE状态，严格不进行捏造虚假报价，rawremaining全部如实输出为None`

---

## 3. 合成测试套件与覆盖验证 (12 项标准)

为了在无网络、无外部 RPC 条件下完整证明算法在未来配对状态到达时的有效性与边界严谨性，测试套件 `tests/test_t009_node_paired_remnant.py` 覆盖了所有 12 项判据测试：

1. `test_1_required_not_equal_min`: 证明台账计算严格采用 `actualResolved` 中的 `outputs[i]["amount"]`（800,000），坚决忽略外部传入的 `min_amount`（500,000）。
2. `test_2_positive_flip`: 证明判据变量和判定文本完全由数据动态驱动：当 AMM 交付量大于要求给付量时输出正向盈余并标记 `is_positive=True`；当要求量增加使 AMM 交付量不足时，动态翻转为 `is_positive=False` 并输出实际负差值，杜绝固定写死文本。
3. `test_3_nonceless_id_wrong`: 证明当 Nonce 于采样高度未被确认为 clear 时，状态严格输出为 `NONCE_NOT_CLEAR`，拒绝假报价。
4. `test_4_hash_mixed`: 证明当订单采样高度与 AMM 池状态采样高度或区块哈希不匹配（`delta_head != 0`）时，立即判为 `HASH_MISMATCH_REJECT`，严格防止混用不同 cohort。
5. `test_5_incomplete_bitmap`: 证明在单区间报价器中，当大额输入使价格触及或跨越 `tick_spacing` 边界时，在无完整 initialized bitmap 证明的情况下拒绝报价并输出 `REJECT_EXCEEDS_SPACING_BOUNDARY`，不无中生有假设跨界流动性。
6. `test_6_amount_width`: 证明整型算法在 uint256 / int24 极值边界下的严格有效性，超出合法 tick 范围（887,272）立即引发显式异常。
7. `test_7_negative_actual_rawremaining`: 证明当 AMM 满足输出小于所需数量时，真实输出负数（如 `-1,000,000`），不粉饰、不置零。
8. `test_8_recipient_aggregate`: 证明多 recipient 对同一种 token 的要求量被严格聚合核算（400,000 + 400,000 = 800,000），且与不同 token 及 gas 费用完全隔离，杜绝交叉相加减。
9. `test_9_native_vs_wrapped`: 证明原生代币 `0x000...` 与 WETH 之间在缺乏显式 `withdrawTo` 路径证明时，严格输出 `NATIVE_WRAPPED_UNPROVEN_UNKNOWN`；仅当具有证明时方可成功折算。
10. `test_10_missing_tax_default_zero_reject`: 证明代币税率元数据缺失时，坚决拒绝默认 tax = 0 的粗暴假设，严格标记为 `UNKNOWN_TAX_KEY`。
11. `test_11_actual4_non_fabrication`: 证明读取真实的 4 笔订单，在同机配对镜像未就绪时全部正确输出 `NO_ACTUAL_AMM_STATE` 与 `rawremaining: None`，严禁虚构。
12. `test_12_degenerate_detection`: 证明当流动性为 0 或分母退化时，显式标记 `is_degenerate = True` 和 `status = DEGENERATE_AMM_STATE`，并从宏观统计指标中剥离。

**测试执行结果**:
```
platform darwin -- Python 3.13.2, pytest-8.1.1
collected 12 items

tests/test_t009_node_paired_remnant.py::test_1_required_not_equal_min PASSED [  8%]
tests/test_t009_node_paired_remnant.py::test_2_positive_flip PASSED      [ 16%]
tests/test_t009_node_paired_remnant.py::test_3_nonceless_id_wrong PASSED [ 25%]
tests/test_t009_node_paired_remnant.py::test_4_hash_mixed PASSED         [ 33%]
tests/test_t009_node_paired_remnant.py::test_5_incomplete_bitmap PASSED  [ 41%]
tests/test_t009_node_paired_remnant.py::test_6_amount_width PASSED       [ 50%]
tests/test_t009_node_paired_remnant.py::test_7_negative_actual_rawremaining PASSED [ 58%]
tests/test_t009_node_paired_remnant.py::test_8_recipient_aggregate PASSED [ 66%]
tests/test_t009_node_paired_remnant.py::test_9_native_vs_wrapped PASSED  [ 75%]
tests/test_t009_node_paired_remnant.py::test_10_missing_tax_default_zero_reject PASSED [ 83%]
tests/test_t009_node_paired_remnant.py::test_11_actual4_non_fabrication PASSED [ 91%]
tests/test_t009_node_paired_remnant.py::test_12_degenerate_detection PASSED [100%]

============================== 12 passed in 0.03s ==============================
```

---

## 4. 产物与交付文件哈希

### 4.1 交付产物哈希清单
- `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_nodepairedremnant/t009_node_paired_remnant_ledger.json`
  - **SHA-256**: `2d2e8b791efc8d644fef76338323da71f48299d85c45afe16a774b1cd8802836`
- `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_nodepairedremnant/t009_node_paired_remnant_summary.json`
  - **SHA-256**: `2d243fd82cd13e287dced0edb1ee1ef2bfe1fc1cfa76582ac7e05c828ee8e065`

### 4.2 允许提交源码文件
- `tools/chain_census/t009_node_paired_remnant.py`
- `tests/test_t009_node_paired_remnant.py`
- `ops/tri3/T009_NODE_PAIRED_REMNANT_PLAN.md`
- `ops/tri3/T009_NODE_PAIRED_REMNANT_CN.md`
