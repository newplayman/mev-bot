# T008 离线元数据缺口前沿报告 (Metadata Gap Frontier)

> **工件状态**: `NOT_RUNTIME_CERTIFIED` (离线推演基底，禁止用于引擎输入或生产部署)  
> **报告署名**: `worker_delivery` (由 Worker 独立交付与复核，严禁 Primary 伪签)  
> **判据原则**: 结论由布尔判据及数值差值动态拼装；显式接受负结论（Negative Findings Accepted）；样本量 $n < 5$ 标记 `DEGENERATE` 并排除出总判。

---

## 1. 核心裁决与执行摘要 (Executive Verdicts)

本次调查针对全量 12,403 笔基底交易中识别出的 **310 笔原始元数据未知交易（raw metadata unknown txs）** 及其涉及的 **163 个独立缺失池（distinct missing pools）**，实施了严格独立的离线证据链审计、跨行元数据候选检索以及“发送者频次 vs 路线拓扑集群”双维度正交分析。

根据数值判据与布尔条件装配的最终动态裁决如下：

1. **元数据观测裁决 (Negative Finding Accepted)**:
   - 全量 12,403 笔交易中识别出的全部 163 个缺失池，在当前输入数据集内均无任何有效元数据行被观测到（`UNOBSERVED` 数量 = 163，占比 = 100.00%；`CONSISTENT_LOCAL_METADATA_CANDIDATE` 数量 = 0，占比 = 0.00%；差值 = 163 个）。
   - **事实说明**: 本地其他行完整元数据为 0 属于当前输入数据集事实，并不代表全局无人知晓、链上不可支持或该路线收益为负。
   - **结论**: 本地跨行候选元数据完全无法提供离线补充依据。本结论为完全负向结果（Negative Finding），严格如实记录，不作任何粉饰。

2. **资金核算与去重裁决 (Cash Integrity & Conservation)**:
   - 全交易净现金统计与多池关联资金严格遵循单次计数原则（Unique Union Once）。
   - 已知总金额计算值为 **329.42651561265414952793 USD**（共 308 笔），未知金额交易为 **2 笔**（因缺失 `confirmed_gross_usd` 无法折算）。
   - 跨池去重后总金额与交易行累计金额差值为 **0.00000000000000000000 USD**（完全一致，差值 = 0），不存在跨池重复核算或资金虚增。

3. **反事实辅助拓扑推演裁决 (Counterfactual Topology)**:
   - 可闭合拓扑交易数 = **0 笔**（占比 = 0.00%），因元数据缺失而维持未决状态的交易数 = **310 笔**（占比 = 100.00%）。
   - 由于全部 163 个缺失池均为 `UNOBSERVED`，无法通过离线数据合成闭合图。
   - 全部 310 笔交易的原始 raw 分类严格保持为 `rawmetadataunknown`，不借用 runtime 实时元数据，不篡改原始分类。

4. **双重分组审计：发送者样本量 vs 路线发起人集中度 (Dual Clustering Verdict)**:
   - **(1) 发送者维度 (`invoker_from`)**:
     - 共 162 个独立发起人地址；
     - 样本量 $n \le 5$ 的地址分组为 **160 个**（命名为 `sender_groups_n_le5`，其中 $n < 5$ 的退化组为 **153 个**，显式标为 `DEGENERATE` 并排除出总判）；
     - 样本量 $n > 5$ 的高频地址分组为 **2 个**（命名为 `sender_groups_n_gt5`，各包含 14 笔交易）。
   - **(2) 路线维度 (`route_clusters`)**:
     - 按完整无序池集合（unordered pool set）与 raw 元数据边（缺项明确标注 `UNKNOWN`）识别出 **211 个路线集群**；
     - 其中 **202 个路线** 因样本量 $n < 5$ 显式标为 `DEGENERATE`（不能算作 valid cluster 或策略认证）；
     - 在样本量 $n \ge 5$ 的 9 个路线中：
       - **7 个路线** 真实双重满足目标条件：`distinct_from <= 5 且 n >= 5`（低参与者集中度且有充分样本量）；
       - **2 个路线** 虽有 $n = 6$ 笔交易，但其 `distinct_from = 6 > 5`（属于多方公开竞争路线，不满足目标条件）。
   - **核心约束**: 所有 310 笔交易严格维持 `rawmetadataunknown`；route cluster 仅为有限候选特征身份，不证明环型闭合；`TARGET_MET` 绝不用作低竞争策略认证。

---

## 2. 基底数据独立核验 (Step 1: Basis Audit & 310 Cohort)

### 2.1 全量基底哈希与行数审计
- **输入文件**: `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T005_basis.jsonl`
- **文件 SHA256**: `2d51e3f6ace4e414740d8805e066c64b7adcaa64a94b8ec0af9c03ab38dbd3b1`
- **总行数**: 12,404 行（含 1 行 metadata 头）
- **交易记录总数**: 12,403 笔
- **严格唯一哈希数**: 12,403 笔
- **核心字段冲突数**: 0 笔（`block_number`, `transaction_index`, `net_usd`, `invoker_from`, `pools` 严格无冲突）
- **元数据未知交易数**: 310 笔
- **浮点解析精度**: 使用 `parse_float=Decimal` 且 `decimal.getcontext().prec = 60`（$\ge 50$）
- **数值保护**: 明确检查 `is_finite()` 且拒 `bool`，未知金额不为 0，严格返回 `None`。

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
与 `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T008_offline_wholecycleinventory/primary_independent_graph_counts.json` 独立复核比对：

| 指标字段 | Primary 预期值 | 本次独立计算值 | 差值 (Delta) | 判定 |
| :--- | :--- | :--- | :--- | :--- |
| 元数据未知交易笔数 | 310 | 310 | 0 | 完全一致 |
| 已知现金净额总计 (USD) | 329.42651561265414952793 | 329.42651561265414952793 | 0.00000000000000000000 | 完全一致 |
| 未知现金交易笔数 | 2 | 2 | 0 | 完全一致 |
| 独立发起者地址数 (`known_from`) | 162 | 162 | 0 | 完全一致 |

---

## 3. 跨行本地元数据候选与来源溯源 (Step 2: Cross-Row Candidates)

### 3.1 缺失池状态分类结果
对 310 笔交易涉及的 163 个独立缺失池，在全量 12,403 行中以相同 full identifier 进行严格检索：
- `CONSISTENT_LOCAL_METADATA_CANDIDATE`: **0 个** (0.00%)
- `CONTRADICTORY`: **0 个** (0.00%)
- `UNOBSERVED`: **163 个** (100.00%)
- **扫描判据**: 在全集 12,403 笔交易中独立检索 `pool_details`，有效完整元数据记录数精确为 0。
- **事实说明**: 当前 163 个缺失池全 UNOBSERVED 属于当前输入数据集事实，不等于全局无人知晓、链上不可支持或路线收益为负。对每个缺失池，在台账中完整保留了其全部引用的交易哈希明细（exact missing pool refs）。

### 3.2 共享池关联资金计算与单次计数原则 (Unique Union Once)
在 163 个缺失池中，多个池存在被多笔交易引用的情况：
- 若在单池层面累加，各池关联资金总和存在重叠；
- 在多池联合审计中，严格采用 **全交易集合并集单次计算（Unique Union Once）**：
  - 缺失池关联的独立交易哈希集合大小: 310 笔；
  - 关联已知现金总额: `329.42651561265414952793` USD；
  - 关联未知现金笔数: 2 笔；
  - 与全量 310 笔交易实际资金差值: `0.00000000000000000000` USD（完全守恒）。

---

## 4. 反事实辅助拓扑评估与双重分组审计 (Step 3: Topology & Clusters)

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

### 4.2 发送者分组与路线集群的正交区分

#### (1) 发送者分组 (`sender_groups`)
保留原始发送者频次分布，准确命名避免与路线发起人混淆：
- `sender_groups_n_le5`: **160 个** 发送者组（其中 $n < 5$ 的地址 153 个，标为 `DEGENERATE`）；
- `sender_groups_n_gt5`: **2 个** 发送者组（每个地址包含 14 笔交易）。

#### (2) 路线集群 (`route_clusters`)
按完整无序池集合（`unordered pool set`）+ 原始 raw 元数据边（缺项明确标注 `UNKNOWN`）聚合：
- 识别出的独立路线签名总数: **211 个**；
- 样本量分布:
  - $n = 1$: 163 个
  - $n = 2$: 25 个
  - $n = 3$: 9 个
  - $n = 4$: 5 个
  - $n = 5$: 5 个
  - $n = 6$: 3 个
  - $n = 7$: 1 个
- 状态分类:
  - **样本量 $n < 5$ (`DEGENERATE`)**: **202 个**（因样本量不足，不能算作 valid cluster 或策略认证，显式排除出总判）；
  - **样本量 $n \ge 5$**: **9 个**：
    - **双重满足目标条件 (`TARGET_MET_LOW_ACTOR`, distinct_from $\le 5$ 且 $n \ge 5$)**: **7 个**；
    - **公开多方竞争路线 (`HIGH_ACTOR_SPREAD`, distinct_from $> 5$)**: **2 个**（均为 $n = 6$, distinct_from = 6）。

#### 7 个满足目标条件的路线集群明细表:
| 路线 ID | 交易数 $n$ | 发起人数 (`distinct_from`) | 池数 | 缺池数 | 已知现金 (USD) | 未知现金笔数 | 判定 |
| :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `RC_001` | 7 | 2 | 3 | 2 | 3.398939226848249 | 0 | TARGET_MET_LOW_ACTOR |
| `RC_002` | 6 | 2 | 2 | 1 | 3.551608681726002 | 0 | TARGET_MET_LOW_ACTOR |
| `RC_005` | 5 | 5 | 2 | 1 | 2.529815031448897 | 0 | TARGET_MET_LOW_ACTOR |
| `RC_006` | 5 | 4 | 3 | 2 | 3.864770058525049 | 0 | TARGET_MET_LOW_ACTOR |
| `RC_007` | 5 | 4 | 3 | 2 | 2.766164073385645 | 0 | TARGET_MET_LOW_ACTOR |
| `RC_008` | 5 | 4 | 3 | 2 | 2.585501861750269 | 0 | TARGET_MET_LOW_ACTOR |
| `RC_009` | 5 | 5 | 3 | 2 | 2.688874676149957 | 0 | TARGET_MET_LOW_ACTOR |

> **红线警示**: 以上 `TARGET_MET_LOW_ACTOR` 仅表示满足“发起人 $\le 5$ 且 交易量 $\ge 5$”的数据样本筛选门槛，**绝不构成低竞争策略认证**；所有 310 笔交易严格维持 `metadataunknown`，不推论环型闭合，更不做任何机制性 LST / 清算无根据猜测。

---

## 5. Top 20 已知资金与未知资金交易披露 (Financial Disclosure)

### 5.1 最高已知净资金 Top 20 交易明细 (与 Raw 一对一)
| 排名 | 交易哈希 | 净资金 (USD) | 历史分段 | 发起地址 | 发起者总交易量 | 路线 ID | 路线 $n$ | 路线发起人数 | 目标路线满足 | 缺失池数 |
| :---: | :--- | :--- | :---: | :--- | :---: | :---: | :---: | :---: | :---: | :---: |
| 1 | `0xd1621382ee...` | 131.70551245497725 | seg1 | `0x56cafaf489...` | 3 | `RC_077` | 1 | 1 | 否 (n<5) | 2 |
| 2 | `0x89514beecc...` | 57.808534681957504 | seg4 | `0xd114358b6d...` | 1 | `RC_144` | 1 | 1 | 否 (n<5) | 2 |
| 3 | `0xf435514835...` | 54.566179163353894 | seg4 | `0xea7e519346...` | 1 | `RC_208` | 1 | 1 | 否 (n<5) | 2 |
| 4 | `0x27dfab76be...` | 13.641237714592577 | seg2 | `0xe25fc652dc...` | 2 | `RC_022` | 2 | 2 | 否 (n<5) | 2 |
| 5 | `0x27615001b5...` | 6.984102368683528 | seg5 | `0x446002f232...` | 2 | `RC_061` | 1 | 1 | 否 (n<5) | 2 |
| 6 | `0x264cae8156...` | 5.258607147721868 | seg3 | `0x6968d99c43...` | 1 | `RC_059` | 1 | 1 | 否 (n<5) | 2 |
| 7 | `0x0eb8784d7a...` | 5.093537243974442 | seg2 | `0x91df4ff774...` | 1 | `RC_016` | 3 | 3 | 否 (n<5) | 2 |
| 8 | `0xa663806be4...` | 4.88762747120612 | seg2 | `0xc5ef1b5a2b...` | 1 | `RC_189` | 1 | 1 | 否 (n<5) | 2 |
| 9 | `0xb5fe07185c...` | 4.5422650047265985 | seg2 | `0x4d07b46949...` | 1 | `RC_196` | 1 | 1 | 否 (n<5) | 2 |
| 10 | `0xce91ce0743...` | 4.296839362369309 | seg1 | `0xd108bebf58...` | 1 | `RC_073` | 1 | 1 | 否 (n<5) | 2 |
| 11 | `0x838e55e373...` | 3.513337968516087 | seg5 | `0x9c3132cf0b...` | 1 | `RC_136` | 1 | 1 | 否 (n<5) | 2 |
| 12 | `0xd5db1e3609...` | 3.398642055684784 | seg3 | `0xea0304ae23...` | 3 | `RC_204` | 1 | 1 | 否 (n<5) | 2 |
| 13 | `0x8aece9d871...` | 3.3421183350293294 | seg1 | `0x51c4a0349b...` | 1 | `RC_147` | 1 | 1 | 否 (n<5) | 2 |
| 14 | `0x32e5ce675c...` | 3.013233261771122 | seg2 | `0xad88609d8b...` | 14 | `RC_011` | 4 | 1 | 否 (n<5) | 2 |
| 15 | `0x0eb5e88eb7...` | 2.5020786561132646 | seg3 | `0xea0304ae23...` | 3 | `RC_053` | 2 | 2 | 否 (n<5) | 2 |
| 16 | `0xca5f18dd15...` | 2.404285854890666 | seg2 | `0x8ae67fa09e...` | 1 | `RC_199` | 1 | 1 | 否 (n<5) | 2 |
| 17 | `0xebba7d56fb...` | 2.222956272392769 | seg3 | `0x599026fe13...` | 1 | `RC_086` | 1 | 1 | 否 (n<5) | 2 |
| 18 | `0x4bb5714077...` | 1.834458319688172 | seg2 | `0xad88609d8b...` | 14 | `RC_011` | 4 | 1 | 否 (n<5) | 2 |
| 19 | `0xd1f357bb15...` | 1.815615714093867 | seg3 | `0xb900f089d7...` | 2 | `RC_078` | 1 | 1 | 否 (n<5) | 2 |
| 20 | `0x1ec953d36e...` | 1.765691079361715 | seg4 | `0xa2e53548f2...` | 2 | `RC_135` | 1 | 1 | 否 (n<5) | 2 |

### 5.2 未知现金交易（共 2 笔，Null 字段可核）
1. `0x729e53e9b4c6b89b928371abdf15380dd54e0cae5ba61b7294a530beb313f17b`:
   - `net_usd`: `null` (无法折算，原因是链上数据缺失 `confirmed_gross_usd` 估值)
   - `confirmed_gross_usd`: `null`
   - `gas_usd`: `0.04068271938284396` USD
   - `segment`: seg1 | `validation_status`: CONFIRMED | `invoker_from`: `0xdc4a6a2baa899b86479d12ca4df86edc07d629e8` (发送者样本量 = 1)
   - 所属路线: `RC_037` ($n = 2$, distinct_from = 2, 缺失池数 = 1)
   - 缺失池: `0xb29e598eddb7eee8f2ff2e48e39a32a98ad4cf8af541075e57e2f761757568d7`
2. `0x420173154fb3a8092c9a31696af30b024d56a19b790dcb443521100e4446e5da`:
   - `net_usd`: `null` (无法折算，原因是链上数据缺失 `confirmed_gross_usd` 估值)
   - `confirmed_gross_usd`: `null`
   - `gas_usd`: `0.008870116925420442` USD
   - `segment`: seg2 | `validation_status`: CONFIRMED_SINK | `invoker_from`: `0xb50d048106ef8d91053ece4fa905f51ed45eb4eb` (发送者样本量 = 1)
   - 所属路线: `RC_032` ($n = 2$, distinct_from = 2, 缺失池数 = 2)
   - 缺失池: `0xc3b022abc2c08d5a25cceffc24f9ad50db7e2ba09d22cc2447aa7daeaff039cc`, `0x1ce2bd7cc86bcf22cf867feab866b40061702cc3d2565e789b576b81fe754257`

---

## 6. 生成工件清单与独立验证 (Generated Artifacts)

| 文件路径 | 说明 | 签署者 | 校验状态 |
| :--- | :--- | :--- | :--- |
| `tools/chain_census/t008_metadata_gap_frontier.py` | 离线元数据前沿核心分析工具 | `worker_delivery` | 完整可复现 |
| `tools/chain_census/test_t008_metadata_gap_frontier.py` | 全面单元与集成测试套件 | `worker_delivery` | 11/11 通过 (0.59s) |
| `ops/tri3/T008_METADATA_GAP_FRONTIER_CN.md` | 中文报告规范说明书（本文件） | `worker_delivery` | 已交付 |
| `.../T008_offline_metadatagapfrontier/metadata_gap_frontier_report.json` | 完整汇总 JSON 工件 | `worker_delivery` | 已生成 |
| `.../T008_offline_metadatagapfrontier/resolved_source_reference_inventory_NOT_RUNTIME_CERTIFIED.json` | 163 个缺失池参考台账（标记 NOT_RUNTIME_CERTIFIED） | `worker_delivery` | 已生成 |
| `.../T008_offline_metadatagapfrontier/top20_highest_known_cash_disclosure.json` | Top 20 资金披露与 2 笔未知现金明细 | `worker_delivery` | 已生成 |
| `.../T008_offline_metadatagapfrontier/classified_transactions_counterfactual.json` | 310 笔交易的反事实推演与原始分类明细 | `worker_delivery` | 已生成 |

---

## 7. 测试标准输出 (Pytest Verification Output)

```text
============================= test session starts ==============================
platform darwin -- Python 3.13.2, pytest-8.1.1, pluggy-1.6.0
rootdir: /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-census-t008-metadatagapfrontier
plugins: respx-0.22.0, anyio-4.9.0, asyncio-0.23.7
asyncio: mode=Mode.STRICT
collecting ... collected 11 items

tools/chain_census/test_t008_metadata_gap_frontier.py ...........        [100%]

============================== 11 passed in 0.59s ==============================
```
