# T010 三腿套利持续性与 100–250ms 可捕获上界独立审查报告 (ops/tri3)

## 1. 核心准则与边界声明

> **第一性原理与核心准则遵循声明**：
> 1. **零硬编码结论**：本报告所有结论句完全由判据变量与阈值动态拼装，能够随数据客观翻转。明确告知「结论为负是可接受、甚至预期的结果，绝不粉饰」。
> 2. **禁止用形容词替代计算**：所有数值对比、占比均紧扣具体数字与差值。做不出换算处显式标明「无法折算，原因是 X」。
> 3. **判据退化自审计**：凡分母为 0 或样本量 $n < 5$ 者均显式标 `DEGENERATE` 并排除出总判，不得混入总裁决。
> 4. **重复交易间隔不等于机会持续**：严格区分连续交易到达间隔（inter-tx gap）与机会跨块持续性（persistence）。不能因为 `block_gap <= 2` 就认证为无人拿或机会持续。
> 5. **两腿材料严禁借用证明三腿**：现有 T018 与 T007 均为两腿持续性材料，绝不能借用认证三腿。
> 6. **对手收益率为条件上界**：对手已知 USD/h 为特定观测来源窗口的条件上界（source-window conditional upper bound），已知子集不代表未知为 0，且非全网完备；我方 100/250ms 延迟因缺乏 timed 3leg state 不出点估计/CI，报告为 UNKNOWN。

---

## 2. 数据输入源与时间窗口溯源 (Provenance)

- **主输入文件路径**：`/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T010_seg6_extraction/basis_final_six_segments.jsonl`
- **主输入文件 SHA256**：`52964ed7e507003005cb3083af2a944a67519f7f2ec80f864c6011bf20924ed5`
- **主输入文件物理大小**：`29271343` 字节
- **主输入文件总行数**：`14459` 行（含元数据行：`True`）
- **时间窗口总秒数**：`81514.862476403` 秒
- **时间窗口总小时数**：`22.64301735455638888888888889` 小时
- **本地 T007_endstates 路径**：`/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T007_endstates.jsonl`
- **本地 T007_endstates SHA256**：`12b9f54369fc1bbb610f9bd6e224130c221a7a3fa4e6821231071cd07452f5b5`
- **本地 T007_endstates 行数**：`3117`

### 2.1 分段窗口明细 (Segments Breakdown)
| 分段 (Segment) | 起始区块 | 结束区块 | 区块跨度 | 窗口秒数 (s) | ETH/USD 汇率 | 独立记录数 | 净利润 (USD) | 标志 |
|---|---:|---:|---:|---:|---:|---:|---:|---|
| seg1 | 81709409 | 81850663 | 141254 | 14399.932208726 | $2694.9808078737005 | 2440 | $489.5159563989186 | VENUE_UNHEALTHY |
| seg2 | 81851932 | 81992693 | 140761 | 14399.769840023 | $2696.2613547493434 | 2636 | $446.0635099620869 | ATTRIBUTION_LOW_COVERAGE, VENUE_UNHEALTHY |
| seg3 | 81993884 | 82133809 | 139925 | 14399.949590327 | $2617.115863357684 | 3435 | $320.3990695995295 | ATTRIBUTION_LOW_COVERAGE, VENUE_UNHEALTHY |
| seg4 | 82134989 | 82274241 | 139252 | 14399.812317837 | $2618.242844249422 | 1799 | $458.2703133518417 | ATTRIBUTION_LOW_COVERAGE, VENUE_UNHEALTHY |
| seg5 | 82275382 | 82415567 | 140185 | 14399.949290987 | $2581.8066628268566 | 2093 | $367.35336276647297 | ATTRIBUTION_LOW_COVERAGE, VENUE_UNHEALTHY |
| seg6 | 82416735 | 82509728 | 92993 | 9515.449228503 | $2564.8420405185016 | 2055 | $369.00742205073396 | ATTRIBUTION_LOW_COVERAGE, VENUE_UNHEALTHY |

---

## 3. 严格数据筛选、冲突与闭环图谱审计

严格筛选条件：`swap_count == 3` 且 `validation_status in ('CONFIRMED', 'CONFIRMED_SINK')`。
- **原始输入总记录数**：`14458`
- **非 3 腿记录数 (排除)**：`7818`
- **非确认状态记录数 (排除)**：`0`
- **初筛符合条件独立 3 腿交易数**：`6640`
- **重复交易行数 (Duplicate Count)**：`0`
- **冲突交易行数 (Conflicting Count)**：`0`
- **独立闭环图谱数量 (Unique Routes)**：`3075`
- **非法拓扑图谱数 (Invalid Graph)**：`0`
- **触及原生代币图谱数 (Native Token)**：`1963`

### 3.1 财务指标汇总（负净不截断原则）
- **毛利润合计 (Gross USD)**：`$1714.787423`
- **Gas 成本合计 (Gas USD)**：`$130.581560`
- **净利润合计 (Net USD)**：`$1584.868311`
- **正净收益笔数 (Net > 0)**：`6153`
- **负净亏损笔数 (Net < 0)**：`457`（证明链上对手存在 gas 损耗导致的亏损）
- **零净收益笔数 (Net == 0)**：`0`
- **净利润为空笔数 (Net is NULL)**：`30`
- **观测速率 (Net USD/h)**：`$69.993689` USD/h
- **观测速率 (Gross USD/h)**：`$75.731401` USD/h
- **观测速率 (Gas USD/h)**：`$5.766968` USD/h
- **上界属性**：`SOURCE_WINDOW_CONDITIONAL_UPPER_BOUND`
- **完备性判定**：`UNKNOWN_NOT_GLOBALLY_COMPLETE`

---

## 4. 重复交易间隔 vs 机会跨块持续性判定

> [!IMPORTANT]
> **第一性原理判据**：`repeatedtxgap != persistence`
> 交易对手在区块 $B_1$ 执行套利后，已闭合了当时存在的价差。在后续区块 $B_2$（如 $B_2 - B_1 \le 2$）> 再次发生交易，是由后续新入场交易或价格漂移所触发的全新独立事件，绝不等于前序机会跨块未被捕获。

- **同路线连续交易对总数**：`3565`
- **间隔 $\le 1$ 块交易对数**：`27`
- **间隔 $\le 2$ 块交易对数**：`41`（占比 `0.011501`）
- **间隔 $\le 5$ 块交易对数**：`65`
- **间隔 $> 5$ 块交易对数**：`3500`
- **间隔分位数 (p25 / p50 / p75 / p90)**：`1170.000000` / `11402.000000` / `83989.000000` / `244511.000000` 块

**动态裁决**：观测到同图谱路线连续交易共 3565 对，其中 block_gap <= 2 共有 41 对（占比 1.1501%）。判据严格区分：重复交易间隔（inter-tx gap）仅反映对手在相近区块发生过独立交易行为，前序交易已完成套利并破坏当时状态，后续交易是由新行情触发的独立事件，绝对不等于同一机会无人拿且跨块持续（repeatedtxgap != persistence）。

---

## 5. 本地材料交叉审查与两腿持续性隔离

- **T007_endstates 2 腿记录数**：`3117`
- **T007_endstates 3 腿记录数**：`0`
- **T007_endstates 与当前 3 腿基准交集数**：`0`
- **基础数据中非空 linked_episodes 记录数**：`0`

**动态裁决**：T007_endstates 包含 2 腿记录 3117 笔、3 腿记录 0 笔，与本次 3 腿基准交集为 0 笔。判据明确：现有 T018 与 T007 均为两腿持续性材料，严禁借用两腿结论证明三腿（2leg >= 2blocks 不能认证 3leg）。

---

## 6. 多块连续正净模拟与持续性审计

- **直接捕获 $\ge 2$ 块纯 3 腿正净模拟合格记录数**：`0`
- **证据状态判定**：`QUALIFIED_ZERO_NO_3LEG_STATE_EVIDENCE`
- **全网机会规模裁决**：`UNKNOWN_OPPORTUNITY_SCALE_NOT_ZERO`
- **触发区块状态 (Trigger qb)**：`UNKNOWN_NO_TRIGGER_EVENT`
- **延迟基准区块状态 (qb+1 Baseline)**：`UNKNOWN_MISSING_TRIGGER`
- **样本退化判定**：`DEGENERATE_SAMPLE_TOO_SMALL`

**动态裁决**：经对 6640 笔三腿交易逐字段原件及本地材料交叉审查，符合同 hash 3 pool 状态/gas/tax/actor 连续两个完整块正净模拟的合格记录为 0 笔（占比 0.000000%）。判定状态为 QUALIFIED_ZERO_NO_3LEG_STATE_EVIDENCE。此结果代表当前本地观测材料内证据不足，记为 UNKNOWN，绝不等于链上全网 0 机会规模。结论为负是客观事实，不进行粉饰。

---

## 7. 对手观测上界与我方 100/250ms 可捕获上界

- **对手观测已知利润率**：`$69.993689` USD/h
- **上界归因**：`SOURCE_WINDOW_CONDITIONAL_UPPER_BOUND`（非全网完备，已知子集不代表未知为 0）
- **我方 100ms 可捕获状态**：`UNKNOWN_NO_TIMED_3LEG_STATE_TRACE`
- **我方 250ms 可捕获状态**：`UNKNOWN_NO_TIMED_3LEG_STATE_TRACE`
- **无法折算点估计与置信区间原因**：`缺乏逐订单微秒级时序跟踪与确定性持续区间，禁止凭空臆造 capture 概率。`

**动态裁决**：在 22.6430 小时观测窗口内，对手已知三腿净收益合计 1584.868311 USD，折合观测速率为 69.993689 USD/h。该数值为观测来源条件上界（source-window conditional upper bound），已知子集不代表未知子集收益为 0，且非全网完备（UNKNOWN_NOT_GLOBALLY_COMPLETE）。
**延迟裁决**：由于合格跨块正净模拟样本量为 0，且全量交易缺乏逐订单微秒级时钟及确定性触发事件（qb 缺失），严禁将 100ms/250ms 凭空映射到区块数或臆造捕获概率。无法折算点估计与置信区间，原因是缺乏 timed 3leg state 跟踪轨迹。我方可捕获上界统一报告为 UNKNOWN。

---

## 8. 测量扩展包：最小 Readonly State Getter + Fill Call 签名包

**动态裁决**：成功提取符合标准 Uniswap V3 无 hook、3 币完整闭环前 3 条具体候选路线，并逐一给出证据不足项与可开展新测量的最小 readonlystategetter+fillcall 签名输入包（计划非已运行）。

### 候选路线 1: 闭环图谱 `f68e418ae84f8a95...`
- **观测到交易频次**：`17` 次
- **样本交易 Hash**：`0x3e4aaa896ec6a03f61762e7c1a6cc0e82f3e0232d0cb9a59f81c602dbd788353`（区块 `82106916`）
- **样本净收益**：`$-0.018178039859007403` USD
- **闭环代币序列**：`['0x5fc5360d0400a0fd4f2af552add042d716f1d168', '0x0bd7d308f8e1639fab988df18a8011f41eacad73', '0xcec185eb182c47d1ba1efc84e6959e18cd620be4']`
- **闭环池子序列**：`['0x52e65b17fb6e5ba00ed806f37afcd2daa50271ca', '0xd30e44aae604b42a63f6f9a8109fd0408f35b9fb', '0x9664d869540e9d0a76f12c6623946c6d5d201e09']`
- **各池费率等级**：`[100, 3000, 500]`
- **具体路线证据不足项**：
  - `EVIDENCE_GAP_1: 缺乏连续跨块前序与后序 slot0/liquidity 真实状态快照 (No multi-block state trace)`
  - `EVIDENCE_GAP_2: 缺乏触发套利偏离的确定性链上前序 swap/清算交易标识 (Missing trigger event qb)`
  - `EVIDENCE_GAP_3: 缺乏私有通道/mempool 竞争者排队与真实抢跑 gas 竞价过程 (Missing competitive order flow timing)`
- **最小只读状态获取接口包 (Readonly State Getter Bundle)**：
  - 目标合约：`['0x52e65b17fb6e5ba00ed806f37afcd2daa50271ca', '0xd30e44aae604b42a63f6f9a8109fd0408f35b9fb', '0x9664d869540e9d0a76f12c6623946c6d5d201e09']`
  - 调用接口：
    - `slot0()` (Selector `0x3850c7bd`) -> `(uint160 sqrtPriceX96, int24 tick, uint16 observationIndex, uint16 observationCardinality, uint16 observationCardinalityNext, uint8 feeProtocol, bool unlocked)`
    - `liquidity()` (Selector `0x1a684332`) -> `(uint128)`
    - `fee()` (Selector `0xddca3f43`) -> `(uint24)`
  - 采样计划：`在连续块 (N, N+1) 执行块前与块后多调用对比 (Readonly Multicall at block N and N+1)`
- **最小模拟执行签名包 (Fill Call Bundle, 计划非已运行)**：
  - 执行器：`RH_V3_TRIANGULAR_EXECUTOR`
  - 调用签名：`executeTripleV3(address[3] pools, address[3] tokens, uint24[3] fees, uint256 amountIn, uint256 minProfitOut, uint256 deadline)` (Selector `0x9d54e12e`)
  - 入参模板：`{
    "pools": [
        "0x52e65b17fb6e5ba00ed806f37afcd2daa50271ca",
        "0xd30e44aae604b42a63f6f9a8109fd0408f35b9fb",
        "0x9664d869540e9d0a76f12c6623946c6d5d201e09"
    ],
    "tokens": [
        "0x5fc5360d0400a0fd4f2af552add042d716f1d168",
        "0x0bd7d308f8e1639fab988df18a8011f41eacad73",
        "0xcec185eb182c47d1ba1efc84e6959e18cd620be4"
    ],
    "fees": [
        100,
        3000,
        500
    ],
    "amountIn": "DYNAMIC_OPTIMAL_INPUT",
    "minProfitOut": "DYNAMIC_GAS_BREAKEVEN_PLUS_SLIPPAGE",
    "deadline": "CURRENT_BLOCK_TIMESTAMP_PLUS_60S"
}`
  - 状态：`PLAN_NOT_YET_RUN`

### 候选路线 2: 闭环图谱 `5780d1aae296d490...`
- **观测到交易频次**：`9` 次
- **样本交易 Hash**：`0xba705ee2f5a1d94638eb505c588be4fafdcb98aaec8c8c864119a11f33eb8e3d`（区块 `82104565`）
- **样本净收益**：`$0.001858665629223058` USD
- **闭环代币序列**：`['0x5fc5360d0400a0fd4f2af552add042d716f1d168', '0x0bd7d308f8e1639fab988df18a8011f41eacad73', '0xc9a981fee1f9dec688bb123ccdecc63d0debfc4e']`
- **闭环池子序列**：`['0x52e65b17fb6e5ba00ed806f37afcd2daa50271ca', '0x26250ba84465454bc731f710e46f1f32b167d66b', '0xba2f1ed4ceb2169d538d1e614d847e83c5a55913']`
- **各池费率等级**：`[100, 500, 500]`
- **具体路线证据不足项**：
  - `EVIDENCE_GAP_1: 缺乏连续跨块前序与后序 slot0/liquidity 真实状态快照 (No multi-block state trace)`
  - `EVIDENCE_GAP_2: 缺乏触发套利偏离的确定性链上前序 swap/清算交易标识 (Missing trigger event qb)`
  - `EVIDENCE_GAP_3: 缺乏私有通道/mempool 竞争者排队与真实抢跑 gas 竞价过程 (Missing competitive order flow timing)`
- **最小只读状态获取接口包 (Readonly State Getter Bundle)**：
  - 目标合约：`['0x52e65b17fb6e5ba00ed806f37afcd2daa50271ca', '0x26250ba84465454bc731f710e46f1f32b167d66b', '0xba2f1ed4ceb2169d538d1e614d847e83c5a55913']`
  - 调用接口：
    - `slot0()` (Selector `0x3850c7bd`) -> `(uint160 sqrtPriceX96, int24 tick, uint16 observationIndex, uint16 observationCardinality, uint16 observationCardinalityNext, uint8 feeProtocol, bool unlocked)`
    - `liquidity()` (Selector `0x1a684332`) -> `(uint128)`
    - `fee()` (Selector `0xddca3f43`) -> `(uint24)`
  - 采样计划：`在连续块 (N, N+1) 执行块前与块后多调用对比 (Readonly Multicall at block N and N+1)`
- **最小模拟执行签名包 (Fill Call Bundle, 计划非已运行)**：
  - 执行器：`RH_V3_TRIANGULAR_EXECUTOR`
  - 调用签名：`executeTripleV3(address[3] pools, address[3] tokens, uint24[3] fees, uint256 amountIn, uint256 minProfitOut, uint256 deadline)` (Selector `0x9d54e12e`)
  - 入参模板：`{
    "pools": [
        "0x52e65b17fb6e5ba00ed806f37afcd2daa50271ca",
        "0x26250ba84465454bc731f710e46f1f32b167d66b",
        "0xba2f1ed4ceb2169d538d1e614d847e83c5a55913"
    ],
    "tokens": [
        "0x5fc5360d0400a0fd4f2af552add042d716f1d168",
        "0x0bd7d308f8e1639fab988df18a8011f41eacad73",
        "0xc9a981fee1f9dec688bb123ccdecc63d0debfc4e"
    ],
    "fees": [
        100,
        500,
        500
    ],
    "amountIn": "DYNAMIC_OPTIMAL_INPUT",
    "minProfitOut": "DYNAMIC_GAS_BREAKEVEN_PLUS_SLIPPAGE",
    "deadline": "CURRENT_BLOCK_TIMESTAMP_PLUS_60S"
}`
  - 状态：`PLAN_NOT_YET_RUN`

### 候选路线 3: 闭环图谱 `4002bc5077709c5c...`
- **观测到交易频次**：`8` 次
- **样本交易 Hash**：`0xc541093b96ab1ae43c968de4a9c87a99bf88cb7f8cf4a0d597ddbbe2906fb637`（区块 `82106891`）
- **样本净收益**：`$0.20851492712821665` USD
- **闭环代币序列**：`['0x0bd7d308f8e1639fab988df18a8011f41eacad73', '0xcec185eb182c47d1ba1efc84e6959e18cd620be4', '0x5fc5360d0400a0fd4f2af552add042d716f1d168']`
- **闭环池子序列**：`['0xd30e44aae604b42a63f6f9a8109fd0408f35b9fb', '0x9664d869540e9d0a76f12c6623946c6d5d201e09', '0x52e65b17fb6e5ba00ed806f37afcd2daa50271ca']`
- **各池费率等级**：`[3000, 500, 100]`
- **具体路线证据不足项**：
  - `EVIDENCE_GAP_1: 缺乏连续跨块前序与后序 slot0/liquidity 真实状态快照 (No multi-block state trace)`
  - `EVIDENCE_GAP_2: 缺乏触发套利偏离的确定性链上前序 swap/清算交易标识 (Missing trigger event qb)`
  - `EVIDENCE_GAP_3: 缺乏私有通道/mempool 竞争者排队与真实抢跑 gas 竞价过程 (Missing competitive order flow timing)`
- **最小只读状态获取接口包 (Readonly State Getter Bundle)**：
  - 目标合约：`['0xd30e44aae604b42a63f6f9a8109fd0408f35b9fb', '0x9664d869540e9d0a76f12c6623946c6d5d201e09', '0x52e65b17fb6e5ba00ed806f37afcd2daa50271ca']`
  - 调用接口：
    - `slot0()` (Selector `0x3850c7bd`) -> `(uint160 sqrtPriceX96, int24 tick, uint16 observationIndex, uint16 observationCardinality, uint16 observationCardinalityNext, uint8 feeProtocol, bool unlocked)`
    - `liquidity()` (Selector `0x1a684332`) -> `(uint128)`
    - `fee()` (Selector `0xddca3f43`) -> `(uint24)`
  - 采样计划：`在连续块 (N, N+1) 执行块前与块后多调用对比 (Readonly Multicall at block N and N+1)`
- **最小模拟执行签名包 (Fill Call Bundle, 计划非已运行)**：
  - 执行器：`RH_V3_TRIANGULAR_EXECUTOR`
  - 调用签名：`executeTripleV3(address[3] pools, address[3] tokens, uint24[3] fees, uint256 amountIn, uint256 minProfitOut, uint256 deadline)` (Selector `0x9d54e12e`)
  - 入参模板：`{
    "pools": [
        "0xd30e44aae604b42a63f6f9a8109fd0408f35b9fb",
        "0x9664d869540e9d0a76f12c6623946c6d5d201e09",
        "0x52e65b17fb6e5ba00ed806f37afcd2daa50271ca"
    ],
    "tokens": [
        "0x0bd7d308f8e1639fab988df18a8011f41eacad73",
        "0xcec185eb182c47d1ba1efc84e6959e18cd620be4",
        "0x5fc5360d0400a0fd4f2af552add042d716f1d168"
    ],
    "fees": [
        3000,
        500,
        100
    ],
    "amountIn": "DYNAMIC_OPTIMAL_INPUT",
    "minProfitOut": "DYNAMIC_GAS_BREAKEVEN_PLUS_SLIPPAGE",
    "deadline": "CURRENT_BLOCK_TIMESTAMP_PLUS_60S"
}`
  - 状态：`PLAN_NOT_YET_RUN`

---

## 9. 总裁决与第一性原理审查结论

1. **持续性结论**：
   经对 6640 笔三腿交易逐字段原件及本地材料交叉审查，符合同 hash 3 pool 状态/gas/tax/actor 连续两个完整块正净模拟的合格记录为 0 笔（占比 0.000000%）。判定状态为 QUALIFIED_ZERO_NO_3LEG_STATE_EVIDENCE。此结果代表当前本地观测材料内证据不足，记为 UNKNOWN，绝不等于链上全网 0 机会规模。结论为负是客观事实，不进行粉饰。
2. **间隔混淆隔离**：
   观测到同图谱路线连续交易共 3565 对，其中 block_gap <= 2 共有 41 对（占比 1.1501%）。判据严格区分：重复交易间隔（inter-tx gap）仅反映对手在相近区块发生过独立交易行为，前序交易已完成套利并破坏当时状态，后续交易是由新行情触发的独立事件，绝对不等于同一机会无人拿且跨块持续（repeatedtxgap != persistence）。
3. **两腿与三腿边界隔离**：
   T007_endstates 包含 2 腿记录 3117 笔、3 腿记录 0 笔，与本次 3 腿基准交集为 0 笔。判据明确：现有 T018 与 T007 均为两腿持续性材料，严禁借用两腿结论证明三腿（2leg >= 2blocks 不能认证 3leg）。
4. **上界与延迟收益判定**：
   在 22.6430 小时观测窗口内，对手已知三腿净收益合计 1584.868311 USD，折合观测速率为 69.993689 USD/h。该数值为观测来源条件上界（source-window conditional upper bound），已知子集不代表未知子集收益为 0，且非全网完备（UNKNOWN_NOT_GLOBALLY_COMPLETE）。
   由于合格跨块正净模拟样本量为 0，且全量交易缺乏逐订单微秒级时钟及确定性触发事件（qb 缺失），严禁将 100ms/250ms 凭空映射到区块数或臆造捕获概率。无法折算点估计与置信区间，原因是缺乏 timed 3leg state 跟踪轨迹。我方可捕获上界统一报告为 UNKNOWN。
