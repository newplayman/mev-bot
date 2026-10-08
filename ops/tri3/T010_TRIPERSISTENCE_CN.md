# T010 三腿套利持续性与 100–250ms 可捕获上界独立审查报告 (ops/tri3 修订版)

## 1. 核心准则与边界声明

> **第一性原理与核心准则遵循声明**：
> 1. **零硬编码结论**：本报告所有结论句完全由判据变量与阈值动态拼装，能够随数据客观翻转。明确告知「结论为负或 UNKNOWN 是可接受、甚至预期的结果，绝不粉饰」。
> 2. **禁止用形容词替代计算**：所有数值对比、占比均紧扣具体数字与差值。做不出换算处显式标明「无法折算，原因是 X」。
> 3. **判据退化自审计**：凡分母为 0 或样本量 $n < 5$ 者均显式标 `DEGENERATE` 并排除出总判，不得混入总裁决。
> 4. **重复交易间隔不作同一机会或新事件断词**：严格区分连续交易到达间隔（inter-tx gap）与机会跨块持续性（persistence）。不能因为 `block_gap <= 2` 就认证为同一机会无人拿且持续；亦无原件证明前序套利必已完全闭合价差（反例：部分填单/小 size 多轮可剩正余量）。
> 5. **两腿材料严禁借用证明三腿**：现有 T018 与 T007 均为两腿持续性材料，绝不能借用认证三腿。
> 6. **observedknownnetrate 不是严格上界**：对手已知净速率包含了 457 笔负净交易亏损，避开负交易的正收益率更高，且有 30 笔未知收益不能置 0。我方上下界仍为 UNKNOWN；条件复制上限必须列出 samecost / knownsubset / negativeexcluded 假设，非全网上限。
> 7. **输入无 timed 3pool state 时模拟未执行**：输入证据记为 0，模拟结果与经济机会规模保持 UNKNOWN / NOT_RUN，明确测量未执行，不硬写模拟数量或伪造 proof。
> 8. **不造不存在的执行器方法**：getter 必须为 6 项 × 3 池 = 18 项固定哈希身份调用（无 spacing metadata 不得猜）；fillcall 标为 PLANNED_MISSING_EXECUTOR_CAPABILITY / selector None，与 2leg 边界一致。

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

### 3.1 财务指标汇总（负净不截断与上下界严格性质）
- **毛利润合计 (Gross USD)**：`$1714.787423`
- **Gas 成本合计 (Gas USD)**：`$130.581560`
- **已知净收益总和 (Observed Known Net Sum)**：`$1584.868311`
- **正净收益小计 (Positive Known Subtotal)**：`$1591.710983`（共 `6153` 笔）
- **负净亏损小计 (Negative Known Subtotal)**：`$-6.842672`（共 `457` 笔）
- **零净收益小计 (Zero Known Subtotal)**：`$0.000000`（共 `0` 笔）
- **未知净收益笔数 (Unknown Net Count)**：`30` 笔（收益未定，禁止置 0）
- **观测已知净速率 (Observed Known Net Rate)**：`$69.993689` USD/h
- **正向小计收益速率 (Positive Known Rate)**：`$70.295887` USD/h
- **负向损耗速率 (Negative Known Rate)**：`$-0.302198` USD/h
- **观测速率性质**：`OBSERVED_KNOWN_NET_RATE_NOT_STRICT_UPPER_BOUND`
- **完备性判定**：`UNKNOWN_NOT_GLOBALLY_COMPLETE`

### 3.2 条件复制上限 (Conditional Replication Cap) 审计
- **避开负交易条件上限速率**：`$70.295887` USD/h
- **包含负交易观测净速率**：`$69.993689` USD/h
- **两速率差值**：`+0.302198` USD/h
- **是否严格全网上界**：`False`
- **非严格上界原因**：observed_known_net_rate (69.993689 USD/h) 包含了 457 笔负净亏损，避开负交易后正收益率达 70.295887 USD/h（差值 +0.302198 USD/h）；且存在 30 笔未知收益交易不能置 0。因此 observed_known_net_rate 绝非严格全网上界。
- **三大核心复制前提假设**：
  1. `samecost`: 假设我方执行 gas 消耗与滑点成本完全与链上对手一致，无额外竞价溢价或网络延迟损耗
  2. `knownsubset`: 仅基于已知净收益的交易子集；另有 30 笔交易净收益为 UNKNOWN，收益未定且不能默认置 0
  3. `negativeexcluded`: 链上对手发生 457 笔负净亏损交易（合计 -6.842672 USD）；若我方具备完美过滤器避开负交易，上限可达 positive_known_rate；若我方无法避开亏损交易，则受限于 observed_known_net_rate。

---

## 4. 重复交易间隔 vs 机会跨块持续性判定

> [!IMPORTANT]
> **第一性原理判据**：`repeatedtxgap != persistence` 且 `重复交易 gap 无法识别同一机会残留 vs 新行情事件`
> 既不能凭 `block_gap <= 2` 证明价差跨块持续且无人拿，也不能凭前序套利存在就断言价差必已闭合。> 反例（counterexample）：套利者受资金或滑点限制进行部分填单（partial fill），或进行小 size 多轮操作，后续区块可能仍残留正余量。> 缺乏逐块流动性快照原件时，持续性判定保持 `UNIDENTIFIABLE_FROM_GAPS_ALONE` / `UNKNOWN`。

- **同路线连续交易对总数**：`3565`
- **间隔 $\le 1$ 块交易对数**：`27`
- **间隔 $\le 2$ 块交易对数**：`41`（占比 `0.011501`）
- **间隔 $\le 5$ 块交易对数**：`65`
- **间隔 $> 5$ 块交易对数**：`3500`
- **间隔分位数 (p25 / p50 / p75 / p90)**：`1170.000000` / `11402.000000` / `83989.000000` / `244511.000000` 块
- **机会持续性状态**：`UNIDENTIFIABLE_FROM_GAPS_ALONE`
- **反例说明**：部分填单（partial fill）或小 size 多轮可能在后续区块仍残留正余量；无原件证明前序套利已完全闭合价差，亦无原件证明价差跨块无人拿。二者均无法从重复交易间隔识别。

**动态裁决**：观测到同图谱路线连续交易共 3565 对，其中 block_gap <= 2 共有 41 对（占比 1.1501%）。第一性原理严格判定：重复交易间隔（inter-tx gap）本身无法识别是同一机会跨块残留还是新行情触发的新独立事件。当前材料无原件证明前序套利必已完全闭合价差（反例：部分填单或小 size 多轮可剩正余量），亦无原件证明该机会跨块持续且无人竞争。机会持续性状态判定为 UNIDENTIFIABLE / UNKNOWN。

---

## 5. 本地材料交叉审查与两腿持续性隔离

- **T007_endstates 2 腿记录数**：`3117`
- **T007_endstates 3 腿记录数**：`0`
- **T007_endstates 与当前 3 腿基准交集数**：`0`
- **基础数据中非空 linked_episodes 记录数**：`0`

**动态裁决**：T007_endstates 包含 2 腿记录 3117 笔、3 腿记录 0 笔，与本次 3 腿基准交集为 0 笔。判据明确：现有 T018 与 T007 均为两腿持续性材料，严禁借用两腿结论证明三腿（2leg >= 2blocks 不能认证 3leg）。

---

## 6. 输入证据审查与模拟状态（明确测量未执行）

- **合格跨块 timed 3pool state 输入证据数**：`0`
- **模拟执行状态**：`NOT_RUN`
- **合格模拟结果判定**：`NOT_RUN`
- **经济机会规模裁决**：`UNKNOWN_MEASUREMENT_NOT_RUN`
- **触发区块状态 (Trigger qb)**：`UNKNOWN_NO_TRIGGER_EVENT`
- **延迟基准区块状态 (qb+1 Baseline)**：`UNKNOWN_MISSING_TRIGGER`
- **证据样本退化判定**：`DEGENERATE_SAMPLE_TOO_SMALL`

### 6.1 最小必要证据项检查清单 (Checklist)
| 证据维度 | 现状 | 详细说明 |
|---|---|---|
| `timed_raw_3state` | `MISSING` | 缺乏连续区块中 3 个池子的精确 slot0/liquidity/tick 时序追踪 |
| `pool_hash_identity` | `PRESENT` | 已完整提取并计算 3 池与代币规范哈希身份 |
| `fee_tier_metadata` | `PRESENT` | 已从 pool_details 中提取各池费率等级 |
| `tick_spacing_metadata` | `MISSING_IN_METADATA` | 基础语料 pool_details 中缺乏 V3 tickSpacing 字段，严禁猜测，需链上只读获取 |
| `route_exact_tokens` | `PRESENT` | 已锁定严格 3 币完整闭环与原生/包装代币隔离 |
| `multi_block_gas_trace` | `MISSING` | 缺乏连续块动态 baseFee 与抢跑 priorityFee 时序原件 |
| `live_tax_state` | `MISSING` | 缺乏链上实时转账税率与扣费探针数据 |
| `trigger_qb_event` | `MISSING` | 缺乏触发价差失衡的前序 swap/liquidation 确定性交易标识 |

**动态裁决**：经对 6640 笔三腿交易逐字段原件及本地材料交叉审查，实际输入语料中符合 timed 3pool state 跨块时序条件的合格输入证据为 0 笔（占比 0.000000%）。模拟执行状态为 NOT_RUN，经济机会规模保持 UNKNOWN。此结果明确反映本地输入材料中缺乏测量所需状态原件，测量未执行，绝不能当成模拟已运行且结果为 0。结论为负/未知是客观事实，不进行粉饰。

---

## 7. 对手观测速率与我方 100/250ms 可捕获上界

- **对手观测已知净速率**：`$69.993689` USD/h
- **对手正向小计速率**：`$70.295887` USD/h
- **我方上限状态**：`UNKNOWN`
- **我方下限状态**：`UNKNOWN`
- **我方 100ms 可捕获状态**：`UNKNOWN_NO_TIMED_3LEG_STATE_TRACE`
- **我方 250ms 可捕获状态**：`UNKNOWN_NO_TIMED_3LEG_STATE_TRACE`
- **无法折算点估计与置信区间原因**：`缺乏逐订单微秒级时钟跟踪与确定性持续区间，禁止将 100/250ms 映射到区块数或臆造 capture 概率。`

**动态裁决**：在 22.6430 小时观测窗口内，对手已知三腿净收益合计 1584.868311 USD，折合观测已知净速率 observedknownnetrate 为 69.993689 USD/h。注意：该速率包含 457 笔负净亏损交易（损耗小计 -6.842672 USD），若避开负交易，正向小计 positiveknownsubtotal 为 1591.710983 USD（正向速率 70.295887 USD/h，高出 0.302198 USD/h）；同时存在 30 笔未知净收益记录不能置 0。因此 observedknownnetrate 不是严格上界。我方上下界保持 UNKNOWN。若提出条件复制上限（conditional replication cap），必须基于三大假设：samecost（相同成本）、knownsubset（已知子集）、negativeexcluded（完美过滤亏损交易），且明确标明仅为观测子集条件上限（CONDITIONAL_SUBSET），非全网上界（UNKNOWN_NOT_GLOBALLY_COMPLETE）。
**延迟裁决**：由于合格跨块输入证据样本量为 0，且全量交易缺乏逐订单微秒级时钟及确定性触发事件（qb 缺失），严禁将 100ms/250ms 凭空映射到区块数或臆造捕获概率。无法折算点估计与置信区间，原因是缺乏 timed 3leg state 跟踪轨迹。我方可捕获上界统一报告为 UNKNOWN。

---

## 8. 测量扩展包：最小 Readonly State Getter (18项) 与 Fill Call 边界

**动态裁决**：成功提取符合标准 Uniswap V3 无 hook、3 币完整闭环前 3 条具体候选路线。每条路线均规划了 6 项只读方法 × 3 池 = 18 项固定哈希 readonly state getter 计划，并明确 tickSpacing 缺失不得猜；fillcall 统一标为 PLANNED_MISSING_EXECUTOR_CAPABILITY，selector None，不凭空构造方法。

### 候选路线 1: 闭环图谱 `f68e418ae84f8a95...`
- **观测到交易频次**：`17` 次
- **样本交易 Hash**：`0x3e4aaa896ec6a03f61762e7c1a6cc0e82f3e0232d0cb9a59f81c602dbd788353`（区块 `82106916`）
- **样本净收益**：`$-0.018178039859007403` USD
- **闭环代币序列**：`['0x5fc5360d0400a0fd4f2af552add042d716f1d168', '0x0bd7d308f8e1639fab988df18a8011f41eacad73', '0xcec185eb182c47d1ba1efc84e6959e18cd620be4']`
- **闭环池子序列**：`['0x52e65b17fb6e5ba00ed806f37afcd2daa50271ca', '0xd30e44aae604b42a63f6f9a8109fd0408f35b9fb', '0x9664d869540e9d0a76f12c6623946c6d5d201e09']`
- **池子身份与元数据解析 (tickSpacing 缺失不得猜)**：
  - 池 `0x52e65b17fb6e5ba00ed806f37afcd2daa50271ca`: token0=`0x0bd7d308f8e1639fab988df18a8011f41eacad73`, token1=`0x5fc5360d0400a0fd4f2af552add042d716f1d168`, fee=`100`, tickSpacing=`UNKNOWN_NOT_IN_METADATA_DO_NOT_GUESS`
  - 池 `0xd30e44aae604b42a63f6f9a8109fd0408f35b9fb`: token0=`0x0bd7d308f8e1639fab988df18a8011f41eacad73`, token1=`0xcec185eb182c47d1ba1efc84e6959e18cd620be4`, fee=`3000`, tickSpacing=`UNKNOWN_NOT_IN_METADATA_DO_NOT_GUESS`
  - 池 `0x9664d869540e9d0a76f12c6623946c6d5d201e09`: token0=`0x5fc5360d0400a0fd4f2af552add042d716f1d168`, token1=`0xcec185eb182c47d1ba1efc84e6959e18cd620be4`, fee=`500`, tickSpacing=`UNKNOWN_NOT_IN_METADATA_DO_NOT_GUESS`
- **具体路线证据不足项**：
  - `EVIDENCE_GAP_1: 缺乏连续跨块前序与后序 slot0/liquidity/tick 真实状态快照原件 (No multi-block state trace)`
  - `EVIDENCE_GAP_2: 缺乏触发套利偏离的确定性链上前序 swap/清算交易标识 (Missing trigger event qb)`
  - `EVIDENCE_GAP_3: 缺乏私有通道/mempool 竞争者排队与真实抢跑 gas 竞价过程 (Missing competitive order flow timing)`
  - `EVIDENCE_GAP_4: 输入元数据中缺乏 V3 tickSpacing 字段，禁止主观猜测，必须通过链上 tickSpacing() 调用获取`
- **最小只读状态获取接口包 (6项 × 3池 = 18项规划)**：
  - 目标合约池：`['0x52e65b17fb6e5ba00ed806f37afcd2daa50271ca', '0xd30e44aae604b42a63f6f9a8109fd0408f35b9fb', '0x9664d869540e9d0a76f12c6623946c6d5d201e09']`
  - 规划调用总数：`18` 项
  - 详细 18 项固定哈希只读调用列表：
    1. 池[0] `0x52e65b17fb6e5ba00ed806f37afcd2daa50271ca` -> `slot0()` (Selector `0x3850c7bd`) => (uint160 sqrtPriceX96, int24 tick, uint16 observationIndex, uint16 observationCardinality, uint16 observationCardinalityNext, uint8 feeProtocol, bool unlocked) [实时现价与 tick 状态]
    2. 池[0] `0x52e65b17fb6e5ba00ed806f37afcd2daa50271ca` -> `liquidity()` (Selector `0x1a684332`) => (uint128) [当前区间有效流动性]
    3. 池[0] `0x52e65b17fb6e5ba00ed806f37afcd2daa50271ca` -> `fee()` (Selector `0xddca3f43`) => (uint24) [池子固定费率等级]
    4. 池[0] `0x52e65b17fb6e5ba00ed806f37afcd2daa50271ca` -> `tickSpacing()` (Selector `0xd0e30db0`) => (int24) [池子 tick 间距 (链上实际值，不可根据费率猜测)]
    5. 池[0] `0x52e65b17fb6e5ba00ed806f37afcd2daa50271ca` -> `token0()` (Selector `0x0dfe1681`) => (address) [池子代币 0 地址身份]
    6. 池[0] `0x52e65b17fb6e5ba00ed806f37afcd2daa50271ca` -> `token1()` (Selector `0xd21220a7`) => (address) [池子代币 1 地址身份]
    7. 池[1] `0xd30e44aae604b42a63f6f9a8109fd0408f35b9fb` -> `slot0()` (Selector `0x3850c7bd`) => (uint160 sqrtPriceX96, int24 tick, uint16 observationIndex, uint16 observationCardinality, uint16 observationCardinalityNext, uint8 feeProtocol, bool unlocked) [实时现价与 tick 状态]
    8. 池[1] `0xd30e44aae604b42a63f6f9a8109fd0408f35b9fb` -> `liquidity()` (Selector `0x1a684332`) => (uint128) [当前区间有效流动性]
    9. 池[1] `0xd30e44aae604b42a63f6f9a8109fd0408f35b9fb` -> `fee()` (Selector `0xddca3f43`) => (uint24) [池子固定费率等级]
    10. 池[1] `0xd30e44aae604b42a63f6f9a8109fd0408f35b9fb` -> `tickSpacing()` (Selector `0xd0e30db0`) => (int24) [池子 tick 间距 (链上实际值，不可根据费率猜测)]
    11. 池[1] `0xd30e44aae604b42a63f6f9a8109fd0408f35b9fb` -> `token0()` (Selector `0x0dfe1681`) => (address) [池子代币 0 地址身份]
    12. 池[1] `0xd30e44aae604b42a63f6f9a8109fd0408f35b9fb` -> `token1()` (Selector `0xd21220a7`) => (address) [池子代币 1 地址身份]
    13. 池[2] `0x9664d869540e9d0a76f12c6623946c6d5d201e09` -> `slot0()` (Selector `0x3850c7bd`) => (uint160 sqrtPriceX96, int24 tick, uint16 observationIndex, uint16 observationCardinality, uint16 observationCardinalityNext, uint8 feeProtocol, bool unlocked) [实时现价与 tick 状态]
    14. 池[2] `0x9664d869540e9d0a76f12c6623946c6d5d201e09` -> `liquidity()` (Selector `0x1a684332`) => (uint128) [当前区间有效流动性]
    15. 池[2] `0x9664d869540e9d0a76f12c6623946c6d5d201e09` -> `fee()` (Selector `0xddca3f43`) => (uint24) [池子固定费率等级]
    16. 池[2] `0x9664d869540e9d0a76f12c6623946c6d5d201e09` -> `tickSpacing()` (Selector `0xd0e30db0`) => (int24) [池子 tick 间距 (链上实际值，不可根据费率猜测)]
    17. 池[2] `0x9664d869540e9d0a76f12c6623946c6d5d201e09` -> `token0()` (Selector `0x0dfe1681`) => (address) [池子代币 0 地址身份]
    18. 池[2] `0x9664d869540e9d0a76f12c6623946c6d5d201e09` -> `token1()` (Selector `0xd21220a7`) => (address) [池子代币 1 地址身份]
  - 采样计划：`在连续块 (N, N+1) 块前与块后多调用对比 (Readonly Multicall at block N and N+1)`
- **最小模拟执行包 (Fill Call Bundle, 明确能力缺失不虚构方法)**：
  - 状态：`PLANNED_MISSING_EXECUTOR_CAPABILITY`
  - 执行器：`NONE_NO_3LEG_EXECUTOR_EXISTS`
  - 调用签名：`None`
  - 选择器：`None`
  - 引擎架构对齐：`ALIGNED_WITH_T010_TRIPACKETS_2LEG_EXECUTOR_BOUNDARY`
  - 原因说明：现有引擎合约仅具备 2legArbExecutor 能力，不存在真实三腿执行合约；严禁凭空编造 executeTripleV3 签名或虚构选择器。

### 候选路线 2: 闭环图谱 `5780d1aae296d490...`
- **观测到交易频次**：`9` 次
- **样本交易 Hash**：`0xba705ee2f5a1d94638eb505c588be4fafdcb98aaec8c8c864119a11f33eb8e3d`（区块 `82104565`）
- **样本净收益**：`$0.001858665629223058` USD
- **闭环代币序列**：`['0x5fc5360d0400a0fd4f2af552add042d716f1d168', '0x0bd7d308f8e1639fab988df18a8011f41eacad73', '0xc9a981fee1f9dec688bb123ccdecc63d0debfc4e']`
- **闭环池子序列**：`['0x52e65b17fb6e5ba00ed806f37afcd2daa50271ca', '0x26250ba84465454bc731f710e46f1f32b167d66b', '0xba2f1ed4ceb2169d538d1e614d847e83c5a55913']`
- **池子身份与元数据解析 (tickSpacing 缺失不得猜)**：
  - 池 `0x52e65b17fb6e5ba00ed806f37afcd2daa50271ca`: token0=`0x0bd7d308f8e1639fab988df18a8011f41eacad73`, token1=`0x5fc5360d0400a0fd4f2af552add042d716f1d168`, fee=`100`, tickSpacing=`UNKNOWN_NOT_IN_METADATA_DO_NOT_GUESS`
  - 池 `0x26250ba84465454bc731f710e46f1f32b167d66b`: token0=`0x0bd7d308f8e1639fab988df18a8011f41eacad73`, token1=`0xc9a981fee1f9dec688bb123ccdecc63d0debfc4e`, fee=`500`, tickSpacing=`UNKNOWN_NOT_IN_METADATA_DO_NOT_GUESS`
  - 池 `0xba2f1ed4ceb2169d538d1e614d847e83c5a55913`: token0=`0x5fc5360d0400a0fd4f2af552add042d716f1d168`, token1=`0xc9a981fee1f9dec688bb123ccdecc63d0debfc4e`, fee=`500`, tickSpacing=`UNKNOWN_NOT_IN_METADATA_DO_NOT_GUESS`
- **具体路线证据不足项**：
  - `EVIDENCE_GAP_1: 缺乏连续跨块前序与后序 slot0/liquidity/tick 真实状态快照原件 (No multi-block state trace)`
  - `EVIDENCE_GAP_2: 缺乏触发套利偏离的确定性链上前序 swap/清算交易标识 (Missing trigger event qb)`
  - `EVIDENCE_GAP_3: 缺乏私有通道/mempool 竞争者排队与真实抢跑 gas 竞价过程 (Missing competitive order flow timing)`
  - `EVIDENCE_GAP_4: 输入元数据中缺乏 V3 tickSpacing 字段，禁止主观猜测，必须通过链上 tickSpacing() 调用获取`
- **最小只读状态获取接口包 (6项 × 3池 = 18项规划)**：
  - 目标合约池：`['0x52e65b17fb6e5ba00ed806f37afcd2daa50271ca', '0x26250ba84465454bc731f710e46f1f32b167d66b', '0xba2f1ed4ceb2169d538d1e614d847e83c5a55913']`
  - 规划调用总数：`18` 项
  - 详细 18 项固定哈希只读调用列表：
    1. 池[0] `0x52e65b17fb6e5ba00ed806f37afcd2daa50271ca` -> `slot0()` (Selector `0x3850c7bd`) => (uint160 sqrtPriceX96, int24 tick, uint16 observationIndex, uint16 observationCardinality, uint16 observationCardinalityNext, uint8 feeProtocol, bool unlocked) [实时现价与 tick 状态]
    2. 池[0] `0x52e65b17fb6e5ba00ed806f37afcd2daa50271ca` -> `liquidity()` (Selector `0x1a684332`) => (uint128) [当前区间有效流动性]
    3. 池[0] `0x52e65b17fb6e5ba00ed806f37afcd2daa50271ca` -> `fee()` (Selector `0xddca3f43`) => (uint24) [池子固定费率等级]
    4. 池[0] `0x52e65b17fb6e5ba00ed806f37afcd2daa50271ca` -> `tickSpacing()` (Selector `0xd0e30db0`) => (int24) [池子 tick 间距 (链上实际值，不可根据费率猜测)]
    5. 池[0] `0x52e65b17fb6e5ba00ed806f37afcd2daa50271ca` -> `token0()` (Selector `0x0dfe1681`) => (address) [池子代币 0 地址身份]
    6. 池[0] `0x52e65b17fb6e5ba00ed806f37afcd2daa50271ca` -> `token1()` (Selector `0xd21220a7`) => (address) [池子代币 1 地址身份]
    7. 池[1] `0x26250ba84465454bc731f710e46f1f32b167d66b` -> `slot0()` (Selector `0x3850c7bd`) => (uint160 sqrtPriceX96, int24 tick, uint16 observationIndex, uint16 observationCardinality, uint16 observationCardinalityNext, uint8 feeProtocol, bool unlocked) [实时现价与 tick 状态]
    8. 池[1] `0x26250ba84465454bc731f710e46f1f32b167d66b` -> `liquidity()` (Selector `0x1a684332`) => (uint128) [当前区间有效流动性]
    9. 池[1] `0x26250ba84465454bc731f710e46f1f32b167d66b` -> `fee()` (Selector `0xddca3f43`) => (uint24) [池子固定费率等级]
    10. 池[1] `0x26250ba84465454bc731f710e46f1f32b167d66b` -> `tickSpacing()` (Selector `0xd0e30db0`) => (int24) [池子 tick 间距 (链上实际值，不可根据费率猜测)]
    11. 池[1] `0x26250ba84465454bc731f710e46f1f32b167d66b` -> `token0()` (Selector `0x0dfe1681`) => (address) [池子代币 0 地址身份]
    12. 池[1] `0x26250ba84465454bc731f710e46f1f32b167d66b` -> `token1()` (Selector `0xd21220a7`) => (address) [池子代币 1 地址身份]
    13. 池[2] `0xba2f1ed4ceb2169d538d1e614d847e83c5a55913` -> `slot0()` (Selector `0x3850c7bd`) => (uint160 sqrtPriceX96, int24 tick, uint16 observationIndex, uint16 observationCardinality, uint16 observationCardinalityNext, uint8 feeProtocol, bool unlocked) [实时现价与 tick 状态]
    14. 池[2] `0xba2f1ed4ceb2169d538d1e614d847e83c5a55913` -> `liquidity()` (Selector `0x1a684332`) => (uint128) [当前区间有效流动性]
    15. 池[2] `0xba2f1ed4ceb2169d538d1e614d847e83c5a55913` -> `fee()` (Selector `0xddca3f43`) => (uint24) [池子固定费率等级]
    16. 池[2] `0xba2f1ed4ceb2169d538d1e614d847e83c5a55913` -> `tickSpacing()` (Selector `0xd0e30db0`) => (int24) [池子 tick 间距 (链上实际值，不可根据费率猜测)]
    17. 池[2] `0xba2f1ed4ceb2169d538d1e614d847e83c5a55913` -> `token0()` (Selector `0x0dfe1681`) => (address) [池子代币 0 地址身份]
    18. 池[2] `0xba2f1ed4ceb2169d538d1e614d847e83c5a55913` -> `token1()` (Selector `0xd21220a7`) => (address) [池子代币 1 地址身份]
  - 采样计划：`在连续块 (N, N+1) 块前与块后多调用对比 (Readonly Multicall at block N and N+1)`
- **最小模拟执行包 (Fill Call Bundle, 明确能力缺失不虚构方法)**：
  - 状态：`PLANNED_MISSING_EXECUTOR_CAPABILITY`
  - 执行器：`NONE_NO_3LEG_EXECUTOR_EXISTS`
  - 调用签名：`None`
  - 选择器：`None`
  - 引擎架构对齐：`ALIGNED_WITH_T010_TRIPACKETS_2LEG_EXECUTOR_BOUNDARY`
  - 原因说明：现有引擎合约仅具备 2legArbExecutor 能力，不存在真实三腿执行合约；严禁凭空编造 executeTripleV3 签名或虚构选择器。

### 候选路线 3: 闭环图谱 `4002bc5077709c5c...`
- **观测到交易频次**：`8` 次
- **样本交易 Hash**：`0xc541093b96ab1ae43c968de4a9c87a99bf88cb7f8cf4a0d597ddbbe2906fb637`（区块 `82106891`）
- **样本净收益**：`$0.20851492712821665` USD
- **闭环代币序列**：`['0x0bd7d308f8e1639fab988df18a8011f41eacad73', '0xcec185eb182c47d1ba1efc84e6959e18cd620be4', '0x5fc5360d0400a0fd4f2af552add042d716f1d168']`
- **闭环池子序列**：`['0xd30e44aae604b42a63f6f9a8109fd0408f35b9fb', '0x9664d869540e9d0a76f12c6623946c6d5d201e09', '0x52e65b17fb6e5ba00ed806f37afcd2daa50271ca']`
- **池子身份与元数据解析 (tickSpacing 缺失不得猜)**：
  - 池 `0xd30e44aae604b42a63f6f9a8109fd0408f35b9fb`: token0=`0x0bd7d308f8e1639fab988df18a8011f41eacad73`, token1=`0xcec185eb182c47d1ba1efc84e6959e18cd620be4`, fee=`3000`, tickSpacing=`UNKNOWN_NOT_IN_METADATA_DO_NOT_GUESS`
  - 池 `0x9664d869540e9d0a76f12c6623946c6d5d201e09`: token0=`0x5fc5360d0400a0fd4f2af552add042d716f1d168`, token1=`0xcec185eb182c47d1ba1efc84e6959e18cd620be4`, fee=`500`, tickSpacing=`UNKNOWN_NOT_IN_METADATA_DO_NOT_GUESS`
  - 池 `0x52e65b17fb6e5ba00ed806f37afcd2daa50271ca`: token0=`0x0bd7d308f8e1639fab988df18a8011f41eacad73`, token1=`0x5fc5360d0400a0fd4f2af552add042d716f1d168`, fee=`100`, tickSpacing=`UNKNOWN_NOT_IN_METADATA_DO_NOT_GUESS`
- **具体路线证据不足项**：
  - `EVIDENCE_GAP_1: 缺乏连续跨块前序与后序 slot0/liquidity/tick 真实状态快照原件 (No multi-block state trace)`
  - `EVIDENCE_GAP_2: 缺乏触发套利偏离的确定性链上前序 swap/清算交易标识 (Missing trigger event qb)`
  - `EVIDENCE_GAP_3: 缺乏私有通道/mempool 竞争者排队与真实抢跑 gas 竞价过程 (Missing competitive order flow timing)`
  - `EVIDENCE_GAP_4: 输入元数据中缺乏 V3 tickSpacing 字段，禁止主观猜测，必须通过链上 tickSpacing() 调用获取`
- **最小只读状态获取接口包 (6项 × 3池 = 18项规划)**：
  - 目标合约池：`['0xd30e44aae604b42a63f6f9a8109fd0408f35b9fb', '0x9664d869540e9d0a76f12c6623946c6d5d201e09', '0x52e65b17fb6e5ba00ed806f37afcd2daa50271ca']`
  - 规划调用总数：`18` 项
  - 详细 18 项固定哈希只读调用列表：
    1. 池[0] `0xd30e44aae604b42a63f6f9a8109fd0408f35b9fb` -> `slot0()` (Selector `0x3850c7bd`) => (uint160 sqrtPriceX96, int24 tick, uint16 observationIndex, uint16 observationCardinality, uint16 observationCardinalityNext, uint8 feeProtocol, bool unlocked) [实时现价与 tick 状态]
    2. 池[0] `0xd30e44aae604b42a63f6f9a8109fd0408f35b9fb` -> `liquidity()` (Selector `0x1a684332`) => (uint128) [当前区间有效流动性]
    3. 池[0] `0xd30e44aae604b42a63f6f9a8109fd0408f35b9fb` -> `fee()` (Selector `0xddca3f43`) => (uint24) [池子固定费率等级]
    4. 池[0] `0xd30e44aae604b42a63f6f9a8109fd0408f35b9fb` -> `tickSpacing()` (Selector `0xd0e30db0`) => (int24) [池子 tick 间距 (链上实际值，不可根据费率猜测)]
    5. 池[0] `0xd30e44aae604b42a63f6f9a8109fd0408f35b9fb` -> `token0()` (Selector `0x0dfe1681`) => (address) [池子代币 0 地址身份]
    6. 池[0] `0xd30e44aae604b42a63f6f9a8109fd0408f35b9fb` -> `token1()` (Selector `0xd21220a7`) => (address) [池子代币 1 地址身份]
    7. 池[1] `0x9664d869540e9d0a76f12c6623946c6d5d201e09` -> `slot0()` (Selector `0x3850c7bd`) => (uint160 sqrtPriceX96, int24 tick, uint16 observationIndex, uint16 observationCardinality, uint16 observationCardinalityNext, uint8 feeProtocol, bool unlocked) [实时现价与 tick 状态]
    8. 池[1] `0x9664d869540e9d0a76f12c6623946c6d5d201e09` -> `liquidity()` (Selector `0x1a684332`) => (uint128) [当前区间有效流动性]
    9. 池[1] `0x9664d869540e9d0a76f12c6623946c6d5d201e09` -> `fee()` (Selector `0xddca3f43`) => (uint24) [池子固定费率等级]
    10. 池[1] `0x9664d869540e9d0a76f12c6623946c6d5d201e09` -> `tickSpacing()` (Selector `0xd0e30db0`) => (int24) [池子 tick 间距 (链上实际值，不可根据费率猜测)]
    11. 池[1] `0x9664d869540e9d0a76f12c6623946c6d5d201e09` -> `token0()` (Selector `0x0dfe1681`) => (address) [池子代币 0 地址身份]
    12. 池[1] `0x9664d869540e9d0a76f12c6623946c6d5d201e09` -> `token1()` (Selector `0xd21220a7`) => (address) [池子代币 1 地址身份]
    13. 池[2] `0x52e65b17fb6e5ba00ed806f37afcd2daa50271ca` -> `slot0()` (Selector `0x3850c7bd`) => (uint160 sqrtPriceX96, int24 tick, uint16 observationIndex, uint16 observationCardinality, uint16 observationCardinalityNext, uint8 feeProtocol, bool unlocked) [实时现价与 tick 状态]
    14. 池[2] `0x52e65b17fb6e5ba00ed806f37afcd2daa50271ca` -> `liquidity()` (Selector `0x1a684332`) => (uint128) [当前区间有效流动性]
    15. 池[2] `0x52e65b17fb6e5ba00ed806f37afcd2daa50271ca` -> `fee()` (Selector `0xddca3f43`) => (uint24) [池子固定费率等级]
    16. 池[2] `0x52e65b17fb6e5ba00ed806f37afcd2daa50271ca` -> `tickSpacing()` (Selector `0xd0e30db0`) => (int24) [池子 tick 间距 (链上实际值，不可根据费率猜测)]
    17. 池[2] `0x52e65b17fb6e5ba00ed806f37afcd2daa50271ca` -> `token0()` (Selector `0x0dfe1681`) => (address) [池子代币 0 地址身份]
    18. 池[2] `0x52e65b17fb6e5ba00ed806f37afcd2daa50271ca` -> `token1()` (Selector `0xd21220a7`) => (address) [池子代币 1 地址身份]
  - 采样计划：`在连续块 (N, N+1) 块前与块后多调用对比 (Readonly Multicall at block N and N+1)`
- **最小模拟执行包 (Fill Call Bundle, 明确能力缺失不虚构方法)**：
  - 状态：`PLANNED_MISSING_EXECUTOR_CAPABILITY`
  - 执行器：`NONE_NO_3LEG_EXECUTOR_EXISTS`
  - 调用签名：`None`
  - 选择器：`None`
  - 引擎架构对齐：`ALIGNED_WITH_T010_TRIPACKETS_2LEG_EXECUTOR_BOUNDARY`
  - 原因说明：现有引擎合约仅具备 2legArbExecutor 能力，不存在真实三腿执行合约；严禁凭空编造 executeTripleV3 签名或虚构选择器。

---

## 9. 总裁决与第一性原理审查结论

1. **持续性结论**：
   经对 6640 笔三腿交易逐字段原件及本地材料交叉审查，实际输入语料中符合 timed 3pool state 跨块时序条件的合格输入证据为 0 笔（占比 0.000000%）。模拟执行状态为 NOT_RUN，经济机会规模保持 UNKNOWN。此结果明确反映本地输入材料中缺乏测量所需状态原件，测量未执行，绝不能当成模拟已运行且结果为 0。结论为负/未知是客观事实，不进行粉饰。
2. **间隔混淆隔离**：
   观测到同图谱路线连续交易共 3565 对，其中 block_gap <= 2 共有 41 对（占比 1.1501%）。第一性原理严格判定：重复交易间隔（inter-tx gap）本身无法识别是同一机会跨块残留还是新行情触发的新独立事件。当前材料无原件证明前序套利必已完全闭合价差（反例：部分填单或小 size 多轮可剩正余量），亦无原件证明该机会跨块持续且无人竞争。机会持续性状态判定为 UNIDENTIFIABLE / UNKNOWN。
3. **两腿与三腿边界隔离**：
   T007_endstates 包含 2 腿记录 3117 笔、3 腿记录 0 笔，与本次 3 腿基准交集为 0 笔。判据明确：现有 T018 与 T007 均为两腿持续性材料，严禁借用两腿结论证明三腿（2leg >= 2blocks 不能认证 3leg）。
4. **上界与延迟收益判定**：
   在 22.6430 小时观测窗口内，对手已知三腿净收益合计 1584.868311 USD，折合观测已知净速率 observedknownnetrate 为 69.993689 USD/h。注意：该速率包含 457 笔负净亏损交易（损耗小计 -6.842672 USD），若避开负交易，正向小计 positiveknownsubtotal 为 1591.710983 USD（正向速率 70.295887 USD/h，高出 0.302198 USD/h）；同时存在 30 笔未知净收益记录不能置 0。因此 observedknownnetrate 不是严格上界。我方上下界保持 UNKNOWN。若提出条件复制上限（conditional replication cap），必须基于三大假设：samecost（相同成本）、knownsubset（已知子集）、negativeexcluded（完美过滤亏损交易），且明确标明仅为观测子集条件上限（CONDITIONAL_SUBSET），非全网上界（UNKNOWN_NOT_GLOBALLY_COMPLETE）。
   由于合格跨块输入证据样本量为 0，且全量交易缺乏逐订单微秒级时钟及确定性触发事件（qb 缺失），严禁将 100ms/250ms 凭空映射到区块数或臆造捕获概率。无法折算点估计与置信区间，原因是缺乏 timed 3leg state 跟踪轨迹。我方可捕获上界统一报告为 UNKNOWN。
