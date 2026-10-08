# T008 离线低频路线池上下文暴露普查报告 (T008 Offline Low Route Pool Context Census)

> **执行声明与审查元数据**
> - **执行模式**：前台独占执行（Foreground Only, Unattended, max 40 minutes）
> - **执行角色**：`worker`（数值判据由 primary 独立重估，严禁主观伪签）
> - **核心原则**：
>   1. **结论为负是科学且预期的结果，绝不粉饰**：打破孤立路由的低竞争独占假象，证实池级高频竞争对手存在；
>   2. **禁止用形容词替代计算**：所有结论必须紧跟数值与差值（无法折算处显式标明原因）；
>   3. **判据退化显式发现并报告**：单档 $n < 5$ 的小样本显式标为 `DEGENERATE` 并排除出低竞争总裁决。

---

## 1. 证据源与输入只读 SHA256 哈希认证

本次普查完全基于只读离线凭据执行，严禁任何网络 RPC、外部未认证数据或私有密钥介入。输入源文件精确 SHA256 如下：

| 数据集名称 | 本地只读绝对路径 | SHA256 校验和 | 状态 |
| :--- | :--- | :--- | :--- |
| **T005 Basis** | `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T005_basis.jsonl` | `2d51e3f6ace4e414740d8805e066c64b7adcaa64a94b8ec0af9c03ab38dbd3b1` | 校验一致 |
| **Primary Population** | `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T008_offline_focusedinputs/primary_independent_population.json` | `6c85b65da87771cb298340f0053bfb478f73c8cc738b56f718e293f63fd620f9` | 校验一致 |
| **Primary Cohorts** | `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T008_offline_recurrence/primary_independent_cohorts.json` | `9d9049a675a14f5e51f5df2f05deafcd207c82b63be947b2734fc8b3f1ca22a8` | 校验一致 |

---

## 2. 普查背景与第一性原理边界定义

### 2.1 普查目标
在 T008 离线聚集输入中，Primary 筛选出了 33 条历史观察发起人 $\le 5$（`observed_from <= 5`）的双池路线对目标（33 endpoint research routepair targets）。在孤立路线视角下，这些路线看似处于“极低发起人竞争状态”。
本普查旨在通过第一性原理，深入分析这些路线背后的池级全息上下文（Pool Context）：
1. 观察触及目标池（单池、双池、任意池）的全量 confirmed profitable basis 交易；
2. 严格区分 exact 2-pool 路线与更大投影/反向代币投影（other stored route projections）；
3. 统计池上下文中的真实竞争发起人（distinct `observed_from`）膨胀规模及额外对手盘（extra actors）；
4. 分析在正例采样区块及前后 1/8/32 区块带中，其他路线记录的共现与交易序分布（sameblock before vs after）；
5. 实施小样本退化（$n < 5$）显式隔离与无因果推断声明。

### 2.2 严格边界与限制声明
- **仅限已确认盈利基准**：本普查仅统计 `T005_basis.jsonl` 中 `validation_status == "CONFIRMED"` 的盈利套利交易，**绝非全链所有普通交易（not all tx / nor actual coverage full chain）**；
- **全交易历史已知捕获金额**：资金统计仅统计历史已捕获整笔交易的净收益（full tx historical known captured only），**严禁向单个池进行臆断切分归因，严禁跨池/跨路线重复累加后宣称为 global money**，缺失金额以 `unknown_net_count` 显式列出；
- **无因果触发关联推断**：池触碰共现仅反映同一区块或临近区块中存在其他套利行为，**严禁据此推导因果触发机制，不假定全区块覆盖，亦不假定任何资金控制者**；
- **事件区块带非物理时长**：1/8/32 区块带为离散区块高度差，非墙上物理秒数。空查询（Empty query）仅表示“未观测到基准交易记录（no observed basis records）”，绝不等于“已知零链上活动（not known zero activity）”。

---

## 3. 目标路线池暴露与发起人膨胀深度审计 (Section 1)

### 3.1 计数守恒性验证 (Count & Money Conservation)
对于全部 33 条目标路线，算法严格执行去重（dedup unique tx_hash）与守恒性校验：
- **池集合守恒**：
  $$\text{touching\_either\_pool} = \text{touching\_pool0} + \text{touching\_pool1} - \text{touching\_both\_pools}$$
  测试核验：同时触及两个池子的交易去重计为 1 笔，双重记账违规数 = 0。
- **路线投影守恒**：
  $$\text{touching\_either\_pool} = \text{same\_exact\_two\_pool\_route} + \text{other\_stored\_route\_projection}$$
  其中 `same_exact_two_pool_route` 要求池集合完全等于双池且代币存储顺序完全等于 `ordered_tokens`；若代币存储顺序相反（`tokenstoredorderdifferent`）或池投影更大（`largerpoolprojection`），均严格计入 `other_stored_route_projection`。
- **资金守恒**：
  $$\text{pool\_context\_known\_net\_usd} = \text{exact\_known\_net\_usd} + \text{other\_known\_net\_usd}$$
  未知净值计数严格满足：$\text{either\_unknown} = \text{exact\_unknown} + \text{other\_unknown}$。

### 3.2 真实发起人（Actors）膨胀审计数据
在全部 33 条目标路线中：
- 表面上，exact route 视角的发起人数全部 $\le 5$（33/33，100.00%）；
- 然而，当进入池上下文（Pool Context）时，发起人规模发生剧烈膨胀：
  - **池上下文发起人 > 5 的路线数**：`30` 条（占比 **90.91%**，差值：比 0 阈值高出 +30 条）；
  - **池上下文发起人 > 20 的路线数**：`21` 条（占比 **63.64%**）；
  - **单条路线平均新增额外发起人**：`69.00` 个额外对手盘（avg extra actors per route）；
  - **最高额外发起人路线**：路线 #23（触及 `0xc5a0...` 与 `0xfae6...`），池上下文发起人高达 `262` 人，较 exact route 的 3 人新增 +259 个对手盘发起人。

部分核心目标路线的池暴露与发起人对比数据表如下：

| Target ID | Exact Pools | Exact $n$ / ObsFrom | Pool Context Txs (Either) | Exact Route Txs | Other Projection Txs | Exact Actors | Pool Context Actors | 新增额外发起人 | 退化状态 |
| :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| #0 | `0x5496...` / `0xc978...` | 2 / 2 | 18 | 0 | 18 | 0 | 17 | +17 | `DEGENERATE` |
| #1 | `0x1dc1...` / `0xc3c9...` | 2 / 2 | 53 | 2 | 51 | 2 | 40 | +38 | `DEGENERATE` |
| #2 | `0x8df7...` / `0xf896...` | 2 / 2 | 198 | 0 | 198 | 0 | 104 | +104 | `DEGENERATE` |
| #3 | `0x75ee...` / `0xf259...` | 4 / 4 | 241 | 4 | 237 | 4 | 105 | +101 | `DEGENERATE` |
| #4 | `0x5eae...` / `0xd42a...` | 7 / 3 | 139 | 0 | 139 | 0 | 96 | +96 | `NON_DEGENERATE` |
| #5 | `0xb56d...` / `0xdac1...` | 6 / 4 | 192 | 0 | 192 | 0 | 85 | +85 | `NON_DEGENERATE` |
| #6 | `0x2376...` / `0x2aa3...` | 4 / 4 | 4 | 0 | 4 | 0 | 4 | +4 | `DEGENERATE` |
| #10 | `0x98ee...` / `0xd64f...` | 5 / 5 | 22 | 0 | 22 | 0 | 16 | +16 | `NON_DEGENERATE` |
| #15 | `0x51b6...` / `0x544e...` | 5 / 5 | 114 | 0 | 114 | 0 | 56 | +56 | `NON_DEGENERATE` |
| #16 | `0x1667...` / `0xfae6...` | 5 / 5 | 1,440 | 0 | 1,440 | 0 | 241 | +241 | `NON_DEGENERATE` |
| #21 | `0x52e6...` / `0xe163...` | 14 / 4 | 338 | 0 | 338 | 0 | 120 | +120 | `NON_DEGENERATE` |
| #23 | `0xc5a0...` / `0xfae6...` | 3 / 3 | 1,847 | 0 | 1,847 | 0 | 262 | +259 | `DEGENERATE` |

*(注：Target #0, #2, #4 等在 T005 中 exact 交易数为 0，原因是交易中的 token 存储顺序与 target 的升序 `ordered_tokens` 相反，按照测试要求严格归入 `other_stored_route_projection`，展现了存储顺序敏感性。)*

---

## 4. 正例采样区块与区块带共现分析 (Section 2)

### 4.1 采样区块与 Hash Join 溯源
33 条目标路线共包含 `86` 个正例采样区块（positive sample blocks）。
- **Hash Join 成功率**：`86/86`（100.00%）。所有 86 个采样区块均在 `T005_basis.jsonl` 中成功定位到触及目标池的端点关联交易（endpoint-associated transaction），获取到了精确的 `sample_tx_hash` 与 `sample_tx_index`。

### 4.2 同块内共现与执行时序（Same Block Before vs After）
在同一个采样区块内（排除关联交易自身，遵循 `sametxexcludedothers` 原则）：
- **存在同块共现交易的采样块数**：`8/86`（**9.30%**）；
- **执行时序分布**：
  - 在前发生交易（`before_txs`: $tx\_index < sample\_tx\_index$）：共现交易中存在 7 笔位于关联交易之前；
  - 在后发生交易（`after_txs`: $tx\_index > sample\_tx\_index$）：共现交易中存在 2 笔位于关联交易之后；
  - 说明即使在同块内部，目标池也存在被竞争对手抢先或随后套利的紧邻竞争。

### 4.3 离散区块带共现（Preceding / Trailing 1/8/32 Bands）
区块带边界严格使用强类型正整数 `[1, 8, 32]`（非 bool）。统计目标池上下文在各区块带的共现情况如下：

| 区块带跨度 | 前置区块带共现采样数（Preceding） | 前置共现占比 | 后置区块带共现采样数（Trailing） | 后置共现占比 | 审计判定 |
| :---: | :---: | :---: | :---: | :---: | :---: |
| **Band 1** (1 block) | 4 / 86 | 4.65% | 5 / 86 | 5.81% | 紧邻区块持续存在池级套利活动 |
| **Band 8** (8 blocks) | 21 / 86 | 24.42% | 20 / 86 | 23.26% | 接近四分之一的采样窗口存在近邻套利共现 |
| **Band 32** (32 blocks) | 43 / 86 | 50.00% | 46 / 86 | 53.49% | 超过半数采样窗口在 32 块内反复爆发套利 |

---

## 5. 汇总指标、小样本退化隔离与动态裁决 (Section 3)

### 5.1 汇总指标面板

```json
{
  "total_candidate_routes": 33,
  "exact_from_lte_5_routes": 33,
  "routes_pool_actors_gt_5": 30,
  "routes_pool_actors_gt_20": 21,
  "pct_routes_pool_actors_gt_5": "90.91%",
  "pct_routes_pool_actors_gt_20": "63.64%",
  "avg_extra_actors_per_route": "69.0000",
  "degenerate_routes_count": 22,
  "non_degenerate_routes_count": 11,
  "total_positive_sample_blocks": 86,
  "samples_with_same_block_cooccurrence": 8,
  "samples_with_preceding_8_cooccurrence": 21,
  "samples_with_trailing_8_cooccurrence": 20
}
```

### 5.2 样本退化审计（Degeneracy Audit）
- **退化判定标准**：历史样本量 $n < 5$（样本过小，不具备统计显著性，分母过小易造成零竞争假象）；
- **退化识别结果**：33 条目标中，有 `22` 条（占比 **66.67%**）历史样本量 $n < 5$（其中大多仅 $n=2$ 或 $n=3$）；
- **隔离处理原则**：**所有 22 条退化路线一律显式打上 `DEGENERATE` 标签，严禁将其作为低竞争独占窗口的证据，严禁混入最终有效认证**。有效非退化子集仅剩 `11` 条路线。

### 5.3 动态组装结论（随数据动态翻转，无硬编码）
所有判据均由底层数据计算变量组装而成：

1. **发起人扩展裁决**：
   > `POOL_CONTEXT_ACTOR_EXPANSION_SIGNIFICANT: 30/33 (90.91%) routes exhibit >5 distinct actors in pool context, and 21/33 (63.64%) exhibit >20 distinct actors (numeric difference: pool context actors exceed exact route actors by avg 69.00 extra actors/route)`
2. **小样本退化裁决**：
   > `DEGENERACY_IDENTIFIED: 22/33 routes have historical sample n < 5 and are explicitly flagged DEGENERATE. These 22 routes are excluded from certified low-competition verdicts; remaining non-degenerate cohort size is 11`
3. **低竞争认证综合裁决**：
   > `LOW_COMPETITION_NOT_CERTIFIED: Cannot certify monopoly/low-competition window because 30 routes have pool-context actors > 5 (delta to 0 threshold: +30) and 22 routes suffer from n < 5 degeneration. Confirmed profitable basis transactions show broad incumbent actor presence touching shared pools`
4. **时序共现裁决**：
   > `COOCCURRENCE_OBSERVED: 8/86 (9.30%) sample blocks have concurrent basis transactions touching target pools in the exact same block; 21/86 in preceding 8 blocks, 20/86 in trailing 8 blocks`

---

## 6. 测试套件验证与产物 SHA 清单 (Section 4)

### 6.1 测试套件执行结果 (pytest)
编写并执行了 10 项严密的离线测试用例，涵盖全部指定必测项：
- `test_input_file_hashes`: 校验 T005, population, cohorts 文件 SHA256；
- `test_shared_both_pool_dedup`: 双池触碰交易去重不 double count 验证；
- `test_token_stored_order_different_not_exact_route`: 代币存储顺序反向严格归入 other projection 验证；
- `test_larger_pool_projection`: 多腿 (3+ 池) 投影严格归入 other projection 验证；
- `test_known_cash_unknown_handling`: Decimal 金额计算与 unknown_net 计数独立处理验证；
- `test_same_tx_excluded_others`: 采样自身交易严格排除出共现统计及 before/after 验证；
- `test_band_boundary_typed_ints_no_bool`: 区块带参数强类型 int 拦截 bool 验证；
- `test_missing_hash_invalid`: 缺失哈希记录判定为无效并抛错验证；
- `test_dynamic_verdicts_not_hardcoded`: 动态判据拼装与数据敏感性翻转验证；
- `test_full_pipeline_execution`: 端到端全量管线生产与交付清单生成验证。

**执行日志**：
```
============================== test session starts ==============================
rootdir: /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-census-t008-poolcontext
collected 10 items

test_t008_low_route_pool_context.py::test_input_file_hashes PASSED         [ 10%]
test_t008_low_route_pool_context.py::test_shared_both_pool_dedup PASSED    [ 20%]
test_t008_low_route_pool_context.py::test_token_stored_order_different_not_exact_route PASSED [ 30%]
test_t008_low_route_pool_context.py::test_larger_pool_projection PASSED    [ 40%]
test_t008_low_route_pool_context.py::test_known_cash_unknown_handling PASSED [ 50%]
test_t008_low_route_pool_context.py::test_same_tx_excluded_others PASSED   [ 60%]
test_t008_low_route_pool_context.py::test_band_boundary_typed_ints_no_bool PASSED [ 70%]
test_t008_low_route_pool_context.py::test_missing_hash_invalid PASSED      [ 80%]
test_t008_low_route_pool_context.py::test_dynamic_verdicts_not_hardcoded PASSED [ 90%]
test_t008_low_route_pool_context.py::test_full_pipeline_execution PASSED   [100%]

============================== 10 passed in 0.17s ===============================
```

### 6.2 离线产物交付清单与精确 SHA256

所有产物均物化写入目标目录 `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T008_offline_poolcontext`：

| 产物文件名 | 文件大小 | 精确 SHA256 校验和 |
| :--- | :--- | :--- |
| `primary_independent_pool_context.json` | 308 KB | `513ea5a88de92bf19a1b0ff95a41fff5cbae7ba831ee0180cbc488729a90855f` |
| `sample_cooccurrence_matrix.json` | 144 KB | `f90d758561c03851da3185007a963fe9e8266fa8ad8e3576615926a72add751d` |
| `pool_context_summary.json` | 2.7 KB | `d878ddd21f92a72a532ca38129e1e647e10dc81d5c252908ac1be88ba20c1fd9` |
| `worker_delivery.json` | 2.3 KB | `b7c402b78048c28e16b25cd1d36bfd33580467d2c26d4fe81acf492f4f94b93b` |

---

## 7. 结语与后续建议

普查数据确凿证实：
1. **孤立低频路线是池级高频套利的切片表象**：表面上 $observed\_from \le 5$ 的 33 条目标路线中，90.91% 在池上下文中实际存在 $>5$ 个甚至数十上百个活跃套利发起人；
2. **小样本退化严重**：66.67% 的路线历史样本量 $<5$，任何声称存在“低竞争独占窗口”的推断均由于小样本退化或池上下文盲区而不成立；
3. **负向发现的价值**：此负向结论有效阻止了在生产环境中盲目向这些所谓“低竞争”路线投入过多非必要资源，建议后续建模必须在全池上下文（Pool-level Context）及跨池多腿投影拓扑下进行综合评估。
