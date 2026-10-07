# T020: 真实高 Revert 发送方联合入块同步、重叠与执行特征普查报告 (ops/tri3)

## 1. 目标与背景

本普查（T020 Jointblocks）聚焦 Arbitrum One 观测窗口内按 Revert 次数排序前 4 名（Top 4 by revert）的高频发送方，深入研究其联合入块同步性（joint included-block synchronization）、两两重叠特征、在共享区块内的相对微观执行顺序与状态分布。

### 1.1 三项核心约束落地原则
1. **零硬编码结论句（动态拼装原则）**：
   - 严禁在脚本或报告中预先写死任何定性或结论性文本。
   - 所有结论句必须由判据变量（如 `observed_overlap`, `expected_overlap`, `overlap_delta`, `jaccard`, `is_degenerate` 等）根据实际计算数值动态拼装。
   - 明确遵循科学原则：结论为负或中立（如 UNKNOWN）是完全接受且预期的发现，绝不粉饰。
2. **禁止用形容词替代计算（数值与差值原则）**：
   - 严禁脱离数值使用“一致 / 印证 / 接近 / 优于 / 充裕 / 稳健”等形容词。
   - 任何比较或判定必须紧随确定数值与差值（例如：`高出独立随机齐次基准 (差值=+414.8925, 比率=46.5548)`）。
   - 遇无法折算指标（如分母为零或时跨接近零），显式声明：`"无法折算，原因是 X"`。
3. **判据退化自检与隔离（DEGENERATE 原则）**：
   - 当样本量过小（$n < \text{min\_samples}$，默认 5）或分母缺失时，显式标记 `is_degenerate = True` 与 `status = "DEGENERATE"`。
   - 退化判据自动排除出顶层总判，不得混入总裁决。

---

## 2. 数据输入与基准定义

### 2.1 依赖只读原件（Read-only sources EXACT artifacts）
- **喷射核算主账**: `mev-bot-artifacts/ops/t2/census/T006e_primary/actual_spray_accounting.json`
- **官方 Feed 签名叶序列**: `mev-bot-artifacts/ops/t2/census/T006e_primary/heads_signed.jsonl`
- **头部选择汇总**: `mev-bot-artifacts/ops/t2/census/T006e_primary/heads_selection_summary.json`
- **回执原件集合（严格排除 heads_signed）**:
  - `mev-bot-artifacts/ops/t2/census/T006e_primary/pairs_receipts.jsonl`
  - `mev-bot-artifacts/ops/t2/census/T006e_primary/heads_0..8.jsonl`（排除空的 `heads_4..8.jsonl`）
  - `mev-bot-artifacts/ops/t2/census/T006e_primary/remaining_0..5.jsonl`
- **窗口分段边界**: `ops/t2/feed/T002-logs/segmented-window-boundaries.json`

### 2.2 范围界定与分母来源
- **目标合约限定**: 严格限定于 `heads_selection_summary.json` 中给定的 12 个 `selected_to` 合约地址：
  `0x0d9187d447dd0387ad6cd0e04309e5ce4d8ec6f3`, `0x1a74547f120f33ce50bf7faca27729ac498218ca`, `0x5086bffc7a4845f4f58097b247b3d74cb522a1f4`, `0x56cafaf48907fe77fb8cb40e4d84712f01e7a15c`, `0x87ae858cbdcf5ae3d1748d46dda835f37b9dbc11`, `0x8876789976decbfcbbbe364623c63652db8c0904`, `0x9b4013654f4c68f525dee1b076f5db64b2843d97`, `0xa8f012faac1c999fa6ee47e4b00c1eea62d35ecb`, `0xacaa09b158f11ed62a10c85d66a206000eb16d5a`, `0xc4dddf1ee0708dca794c9417f00398eb67497c78`, `0xd114358b6d7f51db49084b68e3014eb588f43f2a`, `0xea7e51934695c1a38bd235057662d5426a77f520`。
  声明范围：`ALL_INCLUDED_CALLS_TO_SELECTED_CONTRACTS_ONLY`。
- **分母来源**: 严格读取 `heads_selection_summary.json` 中的 `observed_blocks_by_segment`，严禁使用 `max(block) - min(block)` 或硬编码数字：
  - Segment 0 观测块数: $64483$ 块
  - Segment 1 观测块数: $13123$ 块
  - 总体 (Overall) 观测块数: $64483 + 13123 = 77606$ 块
  若分母缺失，标记为 `UNKNOWN`。

---

## 3. 分析方法与量化指标定义

### 3.1 区块占用集合与 6 组两两组合
提取 `actual_spray_accounting.json` 中按 Revert 次数排序前 4 名高频发送方（Top 4 by revert）：
- **Actor 0**: `0xad88609d8bb153ee84acb8265a4445b4fb60f6a1` (目标: `0xa8f012faac1c999fa6ee47e4b00c1eea62d35ecb`)
- **Actor 1**: `0x337c2539784f42bdf989ba8bb03d20a95c4b1b6e` (目标: `0xa8f012faac1c999fa6ee47e4b00c1eea62d35ecb`)
- **Actor 2**: `0x835df89eee7c6654079babf00b8fbb724a1ba427` (目标: `0xc4dddf1ee0708dca794c9417f00398eb67497c78`)
- **Actor 3**: `0x0a45dcd332083d412c047f7a20ce804a3fc32c25` (目标: `0xc4dddf1ee0708dca794c9417f00398eb67497c78`)

对 4 个发送方构建两两配对组合，共 $\binom{4}{2} = 6$ 对：
$(0, 1), (0, 2), (0, 3), (1, 2), (1, 3), (2, 3)$。

### 3.2 两两重叠度与独立齐次期望对比模型
对于任一配对 $(A, B)$：
1. **实际观测重叠块数**: $O = |S_A \cap S_B|$
2. **并集块数**: $U = |S_A \cup S_B|$
3. **Jaccard 相似度**: $J = O / U$（若 $U = 0$，标为 `DEGENERATE_EMPTY_UNION`）
4. **说明性齐次独立占用期望重叠数**:
   $$E = \frac{n_A \times n_B}{N_{\text{observed}}}$$
   - 差值: $\Delta = O - E$
   - 比率: $O / E$（若 $E > 0$）
   > [!IMPORTANT]
   > **假定声明**: 期望值基于说明性齐次独立入块假设（`ILLUSTRATIVE_HOMOGENEOUS_INDEPENDENT_OCCUPANCY_ASSUMPTION`），**明确声明非有效统计检验 p 值，亦非同一控制者或因果证据**；路由地址相等亦不构成任何同控推断依据（`ROUTER_EQUALITY_INFERENCE: NONE`）。

### 3.3 共享区块内微观执行特征 (Shared Blocks Micro Analysis)
在每一个两两重叠的共享区块 $b \in S_A \cap S_B$ 内：
1. **执行先后顺序判定 (Within-block Order)**：
   - 依据 Receipt 中的 `transactionIndex` 比较执行先后；
   - 分类为：A 严格早于 B (`a_strictly_before_b`)、B 严格早于 A (`b_strictly_before_a`)、交织 (`interleaved`) 或未知 (`unknown_order`)。
2. **Feed 叶到达顺序 (Leaf Ordinal Order)**：
   - 依据 `heads_signed.jsonl` 中的 `leaf_ordinal` 判定；
   - 明确声明：Feed 到达时间戳为同一批次帧时间戳（sameframe batched timestamps），**严禁解释为网络延迟**；
3. **相对执行状态 (Relative Statuses: bothrevert / one / none)**：
   - 双方皆 Revert (`both_revert`): A 与 B 在该块内均存在 revert 交易；
   - 仅一方 Revert (`one_revert`): 细分为 `a_revert_b_success` 与 `b_revert_a_success`；
   - 双方皆成功 (`none_revert`): 双方所有交易均执行成功（status = 1）；
   - 以该配对的共享块总数 $O$ 为精确分母，若 $O = 0$ 显式标为 `DEGENERATE`。

---

## 4. 实测数据与基准核定

### 4.1 发送方区块占用集合概况
在全部 77606 个消息块（Segment 0: 64483 块，Segment 1: 13123 块）中，Top 4 EOA 匹配数据如下：

| 索引 | 发送方 EOA | 目标合约 | 匹配交易数 / 预期值 (差值) | 独立区块总数 | Segment 0 块数 | Segment 1 块数 |
|---|---|---|---|---|---|---|
| 0 | `0xad88609d8bb153ee84acb8265a4445b4fb60f6a1` | `0xa8f012faac1c999fa6ee47e4b00c1eea62d35ecb` | 1551 / 1551 (差=0) | 1550 | 1329 | 221 |
| 1 | `0x337c2539784f42bdf989ba8bb03d20a95c4b1b6e` | `0xa8f012faac1c999fa6ee47e4b00c1eea62d35ecb` | 458 / 458 (差=0) | 456 | 378 | 78 |
| 2 | `0x835df89eee7c6654079babf00b8fbb724a1ba427` | `0xc4dddf1ee0708dca794c9417f00398eb67497c78` | 435 / 435 (差=0) | 419 | 361 | 58 |
| 3 | `0x0a45dcd332083d412c047f7a20ce804a3fc32c25` | `0xc4dddf1ee0708dca794c9417f00398eb67497c78` | 422 / 422 (差=0) | 415 | 359 | 56 |

- 全体 2866 笔回执与签名实现 100.00% 无损关联（差值=0）。

---

## 5. 6 组两两重叠度与期望基准对比

分母来源：`observed_blocks_by_segment`（Overall = 77606）。

| 组合 (A, B) | 目标合约关系 | 观测重叠块 | 并集块数 | Jaccard 相似度 | 独立齐次期望块 | 差值 (Obs - Exp) | 观测/期望比率 | 判据状态 |
|---|---|---|---|---|---|---|---|---|
| (0, 1) | 相同 (`0xa8f0...`) | 424 | 1582 | 26.80% | 9.1075 | +414.8925 | 46.55x | VALID |
| (0, 2) | 不同 (`0xa8f0` vs `0xc4dd`) | 238 | 1731 | 13.75% | 8.3686 | +229.6314 | 28.44x | VALID |
| (0, 3) | 不同 (`0xa8f0` vs `0xc4dd`) | 238 | 1727 | 13.78% | 8.2887 | +229.7113 | 28.71x | VALID |
| (1, 2) | 不同 (`0xa8f0` vs `0xc4dd`) | 118 | 757 | 15.59% | 2.4620 | +115.5380 | 47.93x | VALID |
| (1, 3) | 不同 (`0xa8f0` vs `0xc4dd`) | 116 | 755 | 15.36% | 2.4385 | +113.5615 | 47.57x | VALID |
| (2, 3) | 相同 (`0xc4dd...`) | 69 | 765 | 9.02% | 2.2406 | +66.7594 | 30.79x | VALID |

---

## 6. 共享区块内部微观执行特征与相对状态

以各对实际共享区块数为精确分母（分母分别为 424, 238, 238, 118, 116, 69）：

| 组合 | 共享块数 | 双方皆 Revert | 仅一方 Revert (A_rev+B_rev) | 双方皆成功 | A 早于 B 执行 (txIndex) | B 早于 A 执行 (txIndex) | 交织/未知 |
|---|---|---|---|---|---|---|---|
| (0, 1) | 424 | 332 (78.3%) | 87 (20.5%) [14+73] | 5 (1.2%) | 381 (89.9%) | 43 (10.1%) | 0 (0.0%) |
| (0, 2) | 238 | 185 (77.7%) | 53 (22.3%) [42+11] | 0 (0.0%) | 179 (75.2%) | 59 (24.8%) | 0 (0.0%) |
| (0, 3) | 238 | 185 (77.7%) | 53 (22.3%) [42+11] | 0 (0.0%) | 179 (75.2%) | 59 (24.8%) | 0 (0.0%) |
| (1, 2) | 118 | 108 (91.5%) | 10 (8.5%) [7+3] | 0 (0.0%) | 76 (64.4%) | 42 (35.6%) | 0 (0.0%) |
| (1, 3) | 116 | 106 (91.4%) | 10 (8.6%) [7+3] | 0 (0.0%) | 76 (65.5%) | 40 (34.5%) | 0 (0.0%) |
| (2, 3) | 69 | 63 (91.3%) | 6 (8.7%) [4+2] | 0 (0.0%) | 35 (50.7%) | 34 (49.3%) | 0 (0.0%) |

---

## 7. 分段特征与动态拼装裁决明细

### 7.1 分段重叠对比 (Segment 0 vs Segment 1)
- **Pair (0, 1)**:
  - Segment 0: 观测=350 块，期望=7.7906 块，差值=+342.2094 (比率=44.93x, Jaccard=25.79%)
  - Segment 1: 观测=74 块，期望=1.3136 块，差值=+72.6864 (比率=56.33x, Jaccard=32.89%)
- **Pair (2, 3)**:
  - Segment 0: 观测=62 块，期望=2.0099 块，差值=+59.9901 (比率=30.85x, Jaccard=9.42%)
  - Segment 1: 观测=7 块，期望=0.2475 块，差值=+6.7525 (比率=28.28x, Jaccard=6.54%)

### 7.2 动态拼装裁决原件
所有 6 组配对的裁决均由判据变量纯动态拼装：
1. **Pair (0, 1)**: 【动态判据】目标合约相同 (`0xa8f012fa...`)；观测重叠=424块，期望重叠=9.1075块，高出独立随机齐次基准 (差值=+414.8925, 比率=46.5548)；共享块=424块 (Jaccard=26.80%)；相对状态: 双方皆revert=332块(78.3%), 仅一方revert=87块(20.5%), 双方皆success=5块(1.2%)。声明：独立齐次期望仅为对比基准，非有效p值亦非因果/同控证明；共同控制者/私有通道属性保持UNKNOWN。
2. **Pair (0, 2)**: 【动态判据】目标合约不同 (`0xa8f012fa...` vs `0xc4dddf1e...`)；观测重叠=238块，期望重叠=8.3686块，高出独立随机齐次基准 (差值=+229.6314, 比率=28.4395)；共享块=238块 (Jaccard=13.75%)；相对状态: 双方皆revert=185块(77.7%), 仅一方revert=53块(22.3%), 双方皆success=0块(0.0%)。声明：独立齐次期望仅为对比基准，非有效p值亦非因果/同控证明；共同控制者/私有通道属性保持UNKNOWN。
3. **Pair (0, 3)**: 【动态判据】目标合约不同 (`0xa8f012fa...` vs `0xc4dddf1e...`)；观测重叠=238块，期望重叠=8.2887块，高出独立随机齐次基准 (差值=+229.7113, 比率=28.7138)；共享块=238块 (Jaccard=13.78%)；相对状态: 双方皆revert=185块(77.7%), 仅一方revert=53块(22.3%), 双方皆success=0块(0.0%)。声明：独立齐次期望仅为对比基准，非有效p值亦非因果/同控证明；共同控制者/私有通道属性保持UNKNOWN。
4. **Pair (1, 2)**: 【动态判据】目标合约不同 (`0xa8f012fa...` vs `0xc4dddf1e...`)；观测重叠=118块，期望重叠=2.4620块，高出独立随机齐次基准 (差值=+115.5380, 比率=47.9287)；共享块=118块 (Jaccard=15.59%)；相对状态: 双方皆revert=108块(91.5%), 仅一方revert=10块(8.5%), 双方皆success=0块(0.0%)。声明：独立齐次期望仅为对比基准，非有效p值亦非因果/同控证明；共同控制者/私有通道属性保持UNKNOWN。
5. **Pair (1, 3)**: 【动态判据】目标合约不同 (`0xa8f012fa...` vs `0xc4dddf1e...`)；观测重叠=116块，期望重叠=2.4385块，高出独立随机齐次基准 (差值=+113.5615, 比率=47.5701)；共享块=116块 (Jaccard=15.36%)；相对状态: 双方皆revert=106块(91.4%), 仅一方revert=10块(8.6%), 双方皆success=0块(0.0%)。声明：独立齐次期望仅为对比基准，非有效p值亦非因果/同控证明；共同控制者/私有通道属性保持UNKNOWN。
6. **Pair (2, 3)**: 【动态判据】目标合约相同 (`0xc4dddf1e...`)；观测重叠=69块，期望重叠=2.2406块，高出独立随机齐次基准 (差值=+66.7594, 比率=30.7947)；共享块=69块 (Jaccard=9.02%)；相对状态: 双方皆revert=63块(91.3%), 仅一方revert=6块(8.7%), 双方皆success=0块(0.0%)。声明：独立齐次期望仅为对比基准，非有效p值亦非因果/同控证明；共同控制者/私有通道属性保持UNKNOWN。

---

## 8. 核心科学边界与不确定性声明

1. **同控与因果不可推断**:
   - 即便同一对发送方（如 Pair 0,1 或 Pair 2,3）调用相同合约，或具有高出说明性独立齐次基准的重叠度，**均不能作为同一实体控制、私有协作通道或因果链条的证明**。
   - 真实的因果与控制者属性在当前链上观测视角下严格维持 `UNKNOWN`。
2. **拒绝将 Feed 时间戳推断为网络延迟**:
   - Arbitrum Feed 中的到达时间戳为同帧批次打包时间戳（sameframe batched timestamps），微观顺序必须依据实际链上 `transactionIndex` 与 Feed 的 `leaf_ordinal`。
3. **分母严格核定**:
   - 杜绝任何基于区块号端点跨度的虚拟分母，分母完全取自已观测的普通区块总计（64483 + 13123 = 77606）。
