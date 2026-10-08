# T008 离线元数据缺口前沿报告 (Metadata Gap Frontier)

> **工件状态**: `NOT_RUNTIME_CERTIFIED` (离线推演基底，禁止用于引擎输入或生产部署)  
> **判据原则**: 结论由布尔判据及数值差值动态拼装；显式接受负结论（Negative Findings）；样本量 $n < 5$ 标记 `DEGENERATE` 并排除出总判。

---

## 1. 核心裁决与执行摘要 (Executive Verdicts)

本次调查针对全量 12,403 笔基底交易中识别出的 **310 笔原始元数据未知交易（raw metadata unknown txs）** 及其涉及的 **163 个独立缺失池（distinct missing pools）**，实施了严格独立的离线证据链与跨行元数据候选检索。

根据数值判据与布尔条件装配的最终裁决如下：

1. **元数据观测裁决 (Negative Finding)**:
   - 全量 12,403 笔交易中识别出的全部 163 个缺失池，在整个离线数据集内均无任何有效元数据行被观测到（`UNOBSERVED` 数量 = 163，占比 = 100.00%；`CONSISTENT_LOCAL_METADATA_CANDIDATE` 数量 = 0，占比 = 0.00%；差值 = 163 个）。
   - **结论**: 本地跨行候选元数据完全无法提供任何补充依据。本结论为完全负向结果（Negative Finding），严格如实记录，不作任何粉饰。

2. **资金核算与去重裁决 (Cash Integrity)**:
   - 全交易净现金统计与多池关联资金严格遵循单次计数原则（Unique Union Once）。
   - 已知总金额计算值为 **329.42651561265414952793 USD**（共 308 笔），未知金额交易为 **2 笔**。
   - 跨池去重后总金额与交易行累计金额差值为 **0.00000000000000000000 USD**（完全一致，无差值），不存在跨池重复核算或资金膨胀。

3. **反事实辅助拓扑裁决 (Counterfactual Topology)**:
   - 可闭合拓扑交易数 = **0 笔**（占比 = 0.00%），因元数据缺失而维持未决状态的交易数 = **310 笔**（占比 = 100.00%）。
   - 由于全部 163 个缺失池均为 `UNOBSERVED`，无法通过离线数据合成闭合图。
   - 全部 310 笔交易的原始 raw 分类严格保持为 `rawmetadataunknown`，不借用 runtime 实时元数据，不篡改原始分类。

4. **集群退化判定 (Degenerate Clusters)**:
   - 在 162 个独立发送者（`invoker_from`）中，有 153 个地址的交易样本量 $n < 5$（占比 94.44%），显式标记为 `DEGENERATE` 并排除出总判，不得混入总裁决。
   - 样本量 $n > 5$ 的有效集群仅有 2 个地址（各包含 14 笔交易）。

---

## 2. 基底数据独立核验 (Step 1: Basis Audit & 310 Cohort)

### 2.1 全量基底哈希与行数审计
- **输入文件**: `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T005_basis.jsonl`
- **文件 SHA256**: `2d51e3f6ace4e414740d8805e066c64b7adcaa64a94b8ec0af9c03ab38dbd3b1`
- **总行数**: 12,404 行（含 1 行 header）
- **交易记录总数**: 12,403 笔
- **严格唯一哈希数**: 12,403 笔
- **重复哈希数**: 0 笔（差值 = 0）
- **元数据未知交易数**: 310 笔

### 2.2 310 笔元数据未知交易的多维正交切分

#### (1) 缺失池数量分布 (Missing Pool Count Breakdown)
- `one_missing_pool` (1 个缺失池): 101 笔 (32.58%)
- `two_missing_pools` (2 个缺失池): 209 笔 (67.42%)
- `many_missing_pools` (>2 个缺失池): 0 笔 (0.00%)
- **总计**: 310 笔

#### (2) 独立池数量分布 (Distinct Pool N Breakdown)
- 2 个池 (`distinct_pool_n = 2`): 38 笔 (12.26%)
- 3 个池 (`distinct_pool_n = 3`): 223 笔 (71.94%)
- 4 个池 (`distinct_pool_n = 4`): 49 笔 (15.81%)
- **总计**: 310 笔

#### (3) 验证状态分布 (Row Validation Status Breakdown)
- `CONFIRMED`: 115 笔 (37.10%)
- `CONFIRMED_SINK`: 195 笔 (62.90%)
- **总计**: 310 笔

#### (4) 历史分段分布 (Historical Segments Breakdown)
- `seg1`: 74 笔 (23.87%)
- `seg2`: 95 笔 (30.65%)
- `seg3`: 60 笔 (19.35%)
- `seg4`: 42 笔 (13.55%)
- `seg5`: 39 笔 (12.58%)
- **总计**: 310 笔

#### (5) 发送者分布与频次直方图 (Invoker From Distribution)
- 独立发送者地址总数: 162 个
- 频次分布:
  - 频次 = 1: 91 个地址 (共 91 笔交易)
  - 频次 = 2: 37 个地址 (共 74 笔交易)
  - 频次 = 3: 18 个地址 (共 54 笔交易)
  - 频次 = 4: 7 个地址 (共 28 笔交易)
  - 频次 = 5: 7 个地址 (共 35 笔交易)
  - 频次 = 14: 2 个地址 (共 28 笔交易)
  - 验证累计: $91 + 74 + 54 + 28 + 35 + 28 = 310$ 笔（完全闭合）

### 2.3 与 Primary Independent Counts 交叉比对
与 `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T008_offline_wholecycleinventory/primary_independent_graph_counts.json` 交叉比对：

| 指标字段 | Primary 预期值 | 本次独立计算值 | 差值 (Delta) | 判定 |
| :--- | :--- | :--- | :--- | :--- |
| 元数据未知交易笔数 | 310 | 310 | 0 | 完全一致 |
| 已知现金净额总计 (USD) | 329.42651561265414952793 | 329.42651561265414952793 | 0.00000000000000000000 | 完全一致 |
| 未知现金交易笔数 | 2 | 2 | 0 | 完全一致 |
| 独立发起者地址数 (`known_from`) | 162 | 162 | 0 | 完全一致 |

---

## 3. 跨行本地元数据候选与冲突裁决 (Step 2: Cross-Row Candidates)

### 3.1 缺失池状态分类结果
对 310 笔交易涉及的 163 个独立缺失池，在全量 12,403 行中以相同 full identifier 进行严格检索：
- `CONSISTENT_LOCAL_METADATA_CANDIDATE`: **0 个** (0.00%)
- `CONTRADICTORY`: **0 个** (0.00%)
- `UNOBSERVED`: **163 个** (100.00%)

### 3.2 共享池关联资金计算与单次计数原则 (Unique Union Once)
在 163 个缺失池中，存在池被多个交易共享的现象（例如某些池在 14、20、32 笔交易中重复出现）。
若对每个池分别累加其关联交易资金：
- 多个池关联同一笔交易将导致资金重复计算；
- 本次算法严格采用 **全交易集合并集单次计算（Unique Union Once）**：
  - 缺失池关联的独立交易哈希集合大小: 310 笔；
  - 关联已知现金总额: `329.42651561265414952793` USD；
  - 关联未知现金笔数: 2 笔；
  - 与全量 310 笔交易实际资金差值: `0.00000000000000000000` USD。

---

## 4. 反事实辅助拓扑评估与红线约束 (Step 3: Counterfactual Topology)

### 4.1 拓扑推演分类汇总
- **反事实推演闭合条件**: 仅当交易内的全部缺失池均具备 `CONSISTENT_LOCAL_METADATA_CANDIDATE` 时方可代入。
- **推演结果**:
  - `all_fields_covered_count`: 0 笔
  - `unresolved_metadata_gap`: 310 笔
  - `2parallel`: 0 笔
  - `triangle3`: 0 笔
  - `cycle4plus`: 0 笔
  - `othergraph`: 0 笔
- **原始分类保护**: 所有 310 笔交易的原始 raw 图分类严格保持为 `metadataunknown`，绝不覆写。

### 4.2 发起者集群分层分析 (Cluster Analysis)
- **样本量 $n \le 5$ 集群**: 160 个地址（其中 $n < 5$ 的地址 153 个，显式标为 `DEGENERATE`）。
- **样本量 $n > 5$ 集群**: 2 个地址（各 14 笔交易，均为有效集群）。

#### 样本量 $n > 5$ 的 2 个有效集群明细:
1. 地址 `0x36af22df5fd3cc170a80fbd7d4f33ecfb74b211d`:
   - 交易笔数: 14 笔
   - 状态标记: `VALID_CLUSTER` (非退化)
   - 涵盖段: `seg1` 至 `seg5`
2. 地址 `0xad88609d8bb153ee84acb8265a4445b4fb60f6a1`:
   - 交易笔数: 14 笔
   - 状态标记: `VALID_CLUSTER` (非退化)
   - 涵盖段: `seg1` 至 `seg5`

### 4.3 已知资金 Top 20 披露与未知资金交易

#### (1) 最高已知净资金 Top 20 交易明细:
| 排名 | 交易哈希 | 净资金 (USD) | 历史分段 | 验证状态 | 发起地址 | 独立池数 | 缺失池数 |
| :---: | :--- | :--- | :---: | :---: | :--- | :---: | :---: |
| 1 | `0xd1621382ee2e83f9dfee410213b4cc64476b758289744e0e17c20cfa72263fe7` | 131.70551245497725 | seg1 | CONFIRMED_SINK | `0x56cafaf489...` | 3 | 2 |
| 2 | `0x89514beecc20b2074631e0625ffe0dfc98a627250c4748b70ddac9935bbd4872` | 57.808534681957504 | seg4 | CONFIRMED_SINK | `0xd114358b6d...` | 3 | 2 |
| 3 | `0xf435514835e82e8c1c30b94242f34f4af05889eda1b71bd4cd4e59268eee0917` | 54.566179163353894 | seg4 | CONFIRMED_SINK | `0xea7e519346...` | 3 | 2 |
| 4 | `0x27dfab76be1dd00f868234f549a9012a32b7b4a26d7cdafe17f247751f89ab9c` | 13.641237714592577 | seg2 | CONFIRMED_SINK | `0xe25fc652dc...` | 3 | 2 |
| 5 | `0x27615001b58d5d9d86c919a650dc39e40c32d36101d4784157059323f1072f4a` | 6.984102368683528 | seg5 | CONFIRMED_SINK | `0x446002f232...` | 3 | 2 |
| 6 | `0x264cae815617eb0d36c2e2bf664177b9d7aeb9be6c3746fe52e2575487739e83` | 5.258607147721868 | seg3 | CONFIRMED_SINK | `0x6968d99c43...` | 3 | 2 |
| 7 | `0x0eb8784d7a86cfecfa010534c0e668c2eeec20b4a4cb8e665bc782b5fa42fa3e` | 5.093537243974442 | seg2 | CONFIRMED_SINK | `0x91df4ff774...` | 3 | 2 |
| 8 | `0xa663806be44d9f1db8b5df342171c77843d1ba1f1f28b7b43936cb7361a996dc` | 4.88762747120612 | seg2 | CONFIRMED_SINK | `0xc5ef1b5a2b...` | 3 | 2 |
| 9 | `0xb5fe07185c7bb741bc56fc5fa82442cf2fe34d858eb239632860a9f5d378ee01` | 4.5422650047265985 | seg2 | CONFIRMED_SINK | `0x4d07b46949...` | 3 | 2 |
| 10 | `0xce91ce0743b1c1e5ca4c1737be543a6d713ee00ca3fc76e184fa9e289bf4070a` | 4.296839362369309 | seg1 | CONFIRMED_SINK | `0xd108bebf58...` | 3 | 2 |
| 11 | `0x838e55e3734e56fe4aa7cb232675971167fb635e9821a8c0fcf4b46571fa0c2c` | 3.513337968516087 | seg5 | CONFIRMED_SINK | `0x9c3132cf0b...` | 3 | 2 |
| 12 | `0xd5db1e36098059ff9ce8732f14aa4eead7fe0ef26d36e2f170b024ee59bb5f06` | 3.398642055684784 | seg3 | CONFIRMED_SINK | `0xea0304ae23...` | 3 | 2 |
| 13 | `0x8aece9d8719fb4a53075b281b958e945c79ee88fbdfcc5f9c940c31ee442436f` | 3.3421183350293294 | seg1 | CONFIRMED_SINK | `0x51c4a0349b...` | 3 | 2 |
| 14 | `0x32e5ce675c93c4c95a0bc05a065538eec4a29a32c524b07fb880b91e9f1ee3c1` | 3.013233261771122 | seg2 | CONFIRMED_SINK | `0xad88609d8b...` | 3 | 2 |
| 15 | `0x0eb5e88eb7e63b65287f4f6974fb68d90be71220ec2c5f10667e4e083c6dd016` | 2.5020786561132646 | seg3 | CONFIRMED_SINK | `0xea0304ae23...` | 3 | 2 |
| 16 | `0xca5f18dd1512dbb8b8ff70a0058b8f2d5930b80695029e735496a7509f7a796a` | 2.404285854890666 | seg2 | CONFIRMED_SINK | `0x8ae67fa09e...` | 3 | 2 |
| 17 | `0xebba7d56fb39ba264421b96e94ef7645d9fa9b7348981cce8a30623ce1b1e779` | 2.222956272392769 | seg3 | CONFIRMED_SINK | `0x599026fe13...` | 3 | 2 |
| 18 | `0x4bb57140774a165fc7fb6bead355dbf7ec9103c834a36e9ff93ca1db3ca890c5` | 1.834458319688172 | seg2 | CONFIRMED_SINK | `0xad88609d8b...` | 3 | 2 |
| 19 | `0xd1f357bb15cb0b1ce33a0b1ce6685a3d76e4693a213e8783e4c43105ff7aa016` | 1.815615714093867 | seg3 | CONFIRMED_SINK | `0xb900f089d7...` | 3 | 2 |
| 20 | `0x1ec953d36e2f1e285d8e705b7efcf0f00ffce0d62d29487b7a1d528b3c1bbf93` | 1.765691079361715 | seg4 | CONFIRMED_SINK | `0xa2e53548f2...` | 3 | 2 |

#### (2) 未知现金交易（共 2 笔）披露:
1. `0x729e53e9b4c6b89b928371abdf15380dd54e0cae5ba61b7294a530beb313f17b`:
   - `net_usd`: UNKNOWN (无法折算，原因是链上缺失 confirmed_gross_usd 估值)
   - `gas_usd`: 0.04068271938284396 USD
   - `segment`: seg1 | `validation_status`: CONFIRMED | `invoker_from`: `0xdc4a6a2baa899b86479d12ca4df86edc07d629e8`
   - 缺失池: `0xb29e598eddb7eee8f2ff2e48e39a32a98ad4cf8af541075e57e2f761757568d7`
2. `0x420173154fb3a8092c9a31696af30b024d56a19b790dcb443521100e4446e5da`:
   - `net_usd`: UNKNOWN (无法折算，原因是链上缺失 confirmed_gross_usd 估值)
   - `gas_usd`: 0.008870116925420442 USD
   - `segment`: seg2 | `validation_status`: CONFIRMED_SINK | `invoker_from`: `0xb50d048106ef8d91053ece4fa905f51ed45eb4eb`
   - 缺失池: `0xc3b022abc2c08d5a25cceffc24f9ad50db7e2ba09d22cc2447aa7daeaff039cc`, `0x1ce2bd7cc86bcf22cf867feab866b40061702cc3d2565e789b576b81fe754257`

---

## 5. 生成工件清单 (Generated Artifacts)

| 文件路径 | 说明 | 校验状态 |
| :--- | :--- | :--- |
| `tools/chain_census/t008_metadata_gap_frontier.py` | 离线元数据前沿核心分析工具 | 完整可复现 |
| `tools/chain_census/test_t008_metadata_gap_frontier.py` | 全面单元与集成测试套件 | 9/9 通过 |
| `ops/tri3/T008_METADATA_GAP_FRONTIER_CN.md` | 中文报告规范说明书（本文件） | 已交付 |
| `.../T008_offline_metadatagapfrontier/metadata_gap_frontier_report.json` | 完整汇总 JSON 工件 | 已生成 |
| `.../T008_offline_metadatagapfrontier/resolved_source_reference_inventory_NOT_RUNTIME_CERTIFIED.json` | 163 个缺失池参考台账（标记 NOT_RUNTIME_CERTIFIED） | 已生成 |
| `.../T008_offline_metadatagapfrontier/top20_highest_known_cash_disclosure.json` | Top 20 资金披露与 2 笔未知现金明细 | 已生成 |
| `.../T008_offline_metadatagapfrontier/classified_transactions_counterfactual.json` | 310 笔交易的反事实推演与原始分类明细 | 已生成 |

---

## 6. 测试与验证标准输出 (Test Verification Output)

```text
test_counterfactual_labeled_raw_unknown_untouched (tools.chain_census.test_t008_metadata_gap_frontier.TestMetadataGapFrontier.test_counterfactual_labeled_raw_unknown_untouched) ... ok
test_cross_row_candidates_unobserved_contradictory_consistent (tools.chain_census.test_t008_metadata_gap_frontier.TestMetadataGapFrontier.test_cross_row_candidates_unobserved_contradictory_consistent) ... ok
test_duplicate_financial_conflict (tools.chain_census.test_t008_metadata_gap_frontier.TestMetadataGapFrontier.test_duplicate_financial_conflict) ... ok
test_finite_bool_decimal_guard_and_degen (tools.chain_census.test_t008_metadata_gap_frontier.TestMetadataGapFrontier.test_finite_bool_decimal_guard_and_degen) ... ok
test_inspect_pool_details_identical_tokens (tools.chain_census.test_t008_metadata_gap_frontier.TestMetadataGapFrontier.test_inspect_pool_details_identical_tokens) ... ok
test_inspect_pool_details_none_and_missing (tools.chain_census.test_t008_metadata_gap_frontier.TestMetadataGapFrontier.test_inspect_pool_details_none_and_missing) ... ok
test_inspect_pool_details_valid (tools.chain_census.test_t008_metadata_gap_frontier.TestMetadataGapFrontier.test_inspect_pool_details_valid) ... ok
test_native_zero_usdg_not_weth (tools.chain_census.test_t008_metadata_gap_frontier.TestMetadataGapFrontier.test_native_zero_usdg_not_weth) ... ok
test_real_basis_310_verification (tools.chain_census.test_t008_metadata_gap_frontier.TestMetadataGapFrontier.test_real_basis_310_verification)
Integration test on the actual T005_basis.jsonl file. ... ok

----------------------------------------------------------------------
Ran 9 tests in 0.513s

OK
```
