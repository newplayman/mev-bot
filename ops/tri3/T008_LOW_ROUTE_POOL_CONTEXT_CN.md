# T008 离线低频路线池上下文暴露普查报告 (T008 Offline Low Route Pool Context Census)

> **执行声明与审查元数据**
> - **执行模式**：前台独占执行（Foreground Only, Unattended, max 40 minutes）
> - **执行角色**：`worker`（数值判据由 Primary 独立重估，严禁主观伪签）
> - **核心原则**：
>   1. **结论为负是科学且预期的结果，绝不粉饰**：打破孤立路由的低竞争独占假象，证实池级高频竞争对手广泛存在；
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
| **T007 Endstates** | `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T007_endstates.jsonl` | `12b9f54369fc1bbb610f9bd6e224130c221a7a3fa4e6821231071cd07452f5b5` | 校验一致 |
| **T007 Provenance** | `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T007_endstates_provenance.json` | `a9c237f254d6701626efefdf14e9cb3ed0f87004252ed1dac90c906a92431e7f` | 校验一致 |

---

## 2. 普查背景、第一性原理边界定义与修复审计

### 2.1 普查目标与双轨路线定义
在 T008 离线聚集输入中，Primary 筛选出了 33 条历史观察发起人 $\le 5$（`observed_from <= 5`）的双池路线对目标（33 endpoint research routepair targets）。在孤立路线视角下，这些路线看似处于“极低发起人竞争状态”。
本普查立足于第一性原理，深入分析这些路线背后的池级全息上下文（Pool Context）：
1. **全量 Basis 包含 `CONFIRMED_SINK`**：彻底修复原代码中仅保留 `CONFIRMED` 的重大缺陷，完整载入 12,403 笔基准交易（6,610 笔 `CONFIRMED` + 5,793 笔 `CONFIRMED_SINK`），并完成冲突哈希全局失效校验。
2. **双轨路线定义并列保留（Side-by-Side Preservation）**：
   - **元数据精确路线（Metadata Exact Two-Pool Route）**：由两池实际元数据确定的无序池对集合 `{pool0, pool1}` 与对应无序代币对集合 `{token0, token1}`。全量 33 个目标的交易数严格匹配其输入 `historical_n`，发起人数严格匹配 `observed_from`（例如 Target #0 准确反映 2 笔交易、2 个独立发起人），杜绝因代币兑换流动方向不同而误判为 0 发起人。
   - **原始存储顺序投影（Strict Stored Token Order Projection）**：严格按交易出现顺序 `tx["tokens"] == target.ordered_tokens` 划分，作为 side-by-side 并列保留指标。
3. **消除猜测，采用 `T007_endstates.jsonl` 精确 Hash Join 关联交易**：
   - 通过 `(arbitrage_block, frozenset(target_pools))` 唯一确定 86 个正例样本对应的端点关联交易哈希（86/86 唯一命中，无歧义，`Idups == 0`）。
   - 严格 Join `T005_basis` 获得确切 `transaction_index`，并在同块共现中严格排除关联交易自身；若数据缺失或存在歧义则标记 unknown，绝不依据“同块首个触池交易”进行主观猜测。

### 2.2 严格边界与限制声明
- **仅限已确认盈利基准**：本普查仅统计 `T005_basis.jsonl` 中 `validation_status in ("CONFIRMED", "CONFIRMED_SINK")` 的盈利套利交易，**绝非全链所有普通交易（not all tx / nor actual coverage full chain）**；
- **全交易历史已知捕获金额**：资金统计仅统计历史已捕获整笔交易的净收益（full tx historical known captured only），**严禁向单个池进行臆断切分归因，严禁跨池/跨路线重复累加后宣称为 global money**，未知金额以 `unknown_net_count` 显式列出（已知 12,254 笔，未知 149 笔，不为零）；
- **无因果触发关联推断**：池触碰共现仅反映同一区块或临近区块中存在其他套利行为，**严禁据此推导因果触发机制，不假定全区块覆盖，亦不假定任何资金控制者**；
- **事件区块带非物理时长**：1/8/32 区块带为离散区块高度差，非墙上物理秒数。空查询（Empty query）仅表示“未观测到基准交易记录（no observed basis records）”，绝不等于“已知零链上活动（not known zero activity）”。

---

## 3. 目标路线池暴露与发起人膨胀深度审计 (Section 1)

### 3.1 计数与资金守恒性验证 (Count & Money Conservation)
对于全部 33 条目标路线，算法严格执行去重（dedup unique tx_hash）与守恒性校验：
- **池集合守恒**：
  $$\text{touching\_either\_pool} = \text{touching\_pool0} + \text{touching\_pool1} - \text{touching\_both\_pools}$$
  测试核验：同时触及两个池子的交易去重计为 1 笔，双重记账违规数 = 0。
- **路线投影双轨守恒**：
  - 元数据投影：$\text{either} = \text{metadata\_exact} + \text{other\_metadata\_projection}$
  - 存储顺序投影：$\text{either} = \text{strict\_stored} + \text{other\_stored\_projection}$
- **资金守恒**：
  - $\text{pool\_context\_known\_net\_usd} = \text{meta\_known\_net\_usd} + \text{other\_meta\_known\_net\_usd}$
  - 未知净值计数严格满足：$\text{either\_unknown} = \text{meta\_unknown} + \text{other\_meta\_unknown}$（在全量 12,403 笔交易中，已知 12,254 笔，未知 149 笔）。

### 3.2 真实发起人（Actors）膨胀审计数据
在全部 33 条目标路线中：
- 表面上，exact route 视角的发起人数全部 $\le 5$（33/33，100.00%）；
- 然而，当进入池上下文（Pool Context）时，发起人规模发生剧烈膨胀：
  - **池上下文发起人 > 5 的路线数**：`31` 条（占比 **93.94%**，差值：比 0 阈值高出 +31 条）；
  - **池上下文发起人 > 20 的路线数**：`26` 条（占比 **78.79%**）；
  - **单条路线平均新增额外发起人**：`140.33` 个额外对手盘（avg extra actors per route，总计观察到 4,631 人次额外对手盘）；
  - **最高额外发起人路线**：路线 #23（触及 `0xc5a0...` 与 `0xfae6...`），池上下文发起人高达 `262` 人，较元数据 exact 路线的 3 人新增 +259 个对手盘发起人。

核心目标路线的池暴露与发起人对比数据表如下：

| Target ID | Exact Pools | Meta $n$ / ObsFrom | Stored $n$ / ObsFrom | Pool Context Txs (Either) | Context Actors | 新增额外发起人 | Context Known Net USD | 退化状态 |
| :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| #0 | `0x5496...` / `0xc978...` | 2 / 2 | 0 / 0 | 18 | 17 | +15 | 0.2358 | `DEGENERATE` |
| #1 | `0x1dc1...` / `0xc3c9...` | 2 / 2 | 2 / 2 | 53 | 40 | +38 | 3.1669 | `DEGENERATE` |
| #2 | `0x8df7...` / `0xf896...` | 2 / 2 | 0 / 0 | 198 | 104 | +102 | 17.7642 | `DEGENERATE` |
| #3 | `0x75ee...` / `0xf259...` | 4 / 4 | 4 / 4 | 241 | 105 | +101 | 10.3518 | `DEGENERATE` |
| #4 | `0x5eae...` / `0xd42a...` | 7 / 3 | 0 / 0 | 139 | 96 | +93 | 14.1565 | `NON_DEGENERATE` |
| #5 | `0xb56d...` / `0xdac1...` | 6 / 4 | 6 / 4 | 192 | 85 | +81 | 18.2570 | `NON_DEGENERATE` |
| #6 | `0x2376...` / `0x2aa3...` | 4 / 4 | 4 / 4 | 4 | 4 | 0 | 0.0888 | `DEGENERATE` |
| #10 | `0x98ee...` / `0xd64f...` | 5 / 5 | 5 / 5 | 22 | 16 | +11 | 0.5401 | `NON_DEGENERATE` |
| #15 | `0x51b6...` / `0x544e...` | 5 / 5 | 5 / 5 | 114 | 56 | +51 | 1.8152 | `NON_DEGENERATE` |
| #16 | `0x1667...` / `0xfae6...` | 5 / 5 | 5 / 5 | 1,440 | 241 | +236 | 138.8350 | `NON_DEGENERATE` |
| #21 | `0x52e6...` / `0xe163...` | 14 / 4 | 0 / 0 | 338 | 120 | +116 | 77.3090 | `NON_DEGENERATE` |
| #23 | `0xc5a0...` / `0xfae6...` | 3 / 3 | 0 / 0 | 1,847 | 262 | +259 | 245.8291 | `DEGENERATE` |

*(注：Meta $n$ 与 Meta ObsFrom 与 Primary Population 输入完全一致。在 Stored 视角下，Target #0, #2, #4 等因代币存储序列不同归入 other projection，并列展示展现了序列敏感性与元数据路线的本质区别。)*

---

## 4. 正例采样区块与区块带共现分析 (Section 2)

### 4.1 采样区块与 Hash Join 溯源
33 条目标路线共包含 `86` 个正例采样区块（positive sample blocks）。
- **Hash Join 成功率**：`86/86`（**100.00%**）。
- 依据 `T007_endstates.jsonl` 定位关联交易哈希并 Join `T005_basis`，86 个采样区块全部成功唯一定位端点关联交易哈希与交易序号（`transaction_index`），哈希重复数 `Idups == 0`，绝不猜测同块首个触池交易。

### 4.2 同块内共现与执行时序（Same Block Before vs After）
在同一个采样区块内（严格排除关联交易自身，遵循 `sametxexcludedothers` 原则）：
- **存在同块池级共现交易的采样块数**：`17/86`（**19.77%**）；
- **执行时序分布**：
  - 在前发生交易（`before_txs`: $tx\_index < sample\_tx\_index$）：共现交易中存在 14 笔位于关联交易之前；
  - 在后发生交易（`after_txs`: $tx\_index > sample\_tx\_index$）：共现交易中存在 3 笔位于关联交易之后；
  - 说明在同块内部，目标池存在被竞争对手抢先（front-run/preceding）或随后套利的紧邻竞争。

### 4.3 离散区块带共现（Preceding / Trailing 1/8/32 Bands）
区块带边界严格使用强类型正整数 `[1, 8, 32]`（非 bool）。统计目标池上下文在各区块带的共现情况如下：

| 区块带跨度 | 前置区块带共现采样数（Preceding） | 前置共现占比 | 后置区块带共现采样数（Trailing） | 后置共现占比 | 审计判定 |
| :---: | :---: | :---: | :---: | :---: | :---: |
| **Band 1** (1 block) | 4 / 86 | 4.65% | 7 / 86 | 8.14% | 紧邻区块持续存在池级套利活动 |
| **Band 8** (8 blocks) | 25 / 86 | 29.07% | 24 / 86 | 27.91% | 近三成采样窗口存在近邻套利共现 |
| **Band 32** (32 blocks) | 48 / 86 | 55.81% | 52 / 86 | 60.47% | 超过半数采样窗口在 32 块内反复爆发套利 |

---

## 5. 汇总指标、小样本退化隔离与动态裁决 (Section 3)

### 5.1 汇总指标面板

```json
{
  "total_candidate_routes": 33,
  "exact_from_lte_5_routes": 33,
  "routes_pool_actors_gt_5": 31,
  "routes_pool_actors_gt_20": 26,
  "pct_routes_pool_actors_gt_5": "93.94%",
  "pct_routes_pool_actors_gt_20": "78.79%",
  "avg_extra_actors_per_route": "140.3333",
  "degenerate_routes_count": 22,
  "non_degenerate_routes_count": 11,
  "total_positive_sample_blocks": 86,
  "samples_with_actual_source_hash_join": 86,
  "samples_with_same_block_cooccurrence": 17,
  "samples_with_preceding_8_cooccurrence": 25,
  "samples_with_trailing_8_cooccurrence": 24,
  "total_basis_transactions_loaded": 12403,
  "known_net_usd_records": 12254,
  "unknown_net_usd_records": 149
}
```

### 5.2 样本退化审计（Degeneracy Audit）
- **退化判定标准**：历史样本量 $n < 5$（样本过小，不具备统计显著性，分母过小易造成零竞争假象）；
- **退化识别结果**：33 条目标中，有 `22` 条（占比 **66.67%**）历史样本量 $n < 5$（其中大多仅 $n=2$ 或 $n=3$）；
- **隔离处理原则**：**所有 22 条退化路线一律显式打上 `DEGENERATE` 标签，严禁将其作为低竞争独占窗口的证据，严禁混入最终有效认证**。有效非退化子集仅剩 `11` 条路线。

### 5.3 动态组装结论（随数据动态翻转，无硬编码）
所有判据均由底层数据计算变量组装而成：

1. **发起人扩展裁决**：
   > `POOL_CONTEXT_ACTOR_EXPANSION_SIGNIFICANT: 31/33 (93.94%) routes exhibit >5 distinct actors in pool context, and 26/33 (78.79%) exhibit >20 distinct actors (numeric difference: pool context actors exceed metadata exact route actors by avg 140.33 extra actors/route)`
2. **小样本退化裁决**：
   > `DEGENERACY_IDENTIFIED: 22/33 routes have historical sample n < 5 and are explicitly flagged DEGENERATE. These 22 routes are excluded from certified low-competition verdicts; remaining non-degenerate cohort size is 11`
3. **低竞争认证综合裁决**：
   > `LOW_COMPETITION_NOT_CERTIFIED: Cannot certify monopoly/low-competition window because 31 routes have pool-context actors > 5 (delta to 0 threshold: +31) and 22 routes suffer from n < 5 degeneration. Confirmed profitable basis transactions show broad incumbent actor presence touching shared pools`
4. **时序共现裁决**：
   > `COOCCURRENCE_OBSERVED: 17/86 (19.77%) sample blocks have concurrent basis transactions touching target pools in the exact same block; 25/86 in preceding 8 blocks, 24/86 in trailing 8 blocks (source hash join verified for 86/86 samples)`

---

## 6. 测试套件验证与产物 SHA 清单 (Section 4)

### 6.1 测试套件执行结果 (pytest)
编写并执行了 12 项严密的离线测试用例，覆盖全部指定必测项：
- `test_input_file_hashes`: 校验全部 5 个只读证据文件精确 SHA256；
- `test_confirmed_sink_inclusion`: 校验 CONFIRMED 和 CONFIRMED_SINK 全量 12,403 笔基准记录加载；
- `test_metadata_ordered_vs_stored_projection_partition`: 校验元数据无序路线与存储顺序投影双轨并列及守恒性；
- `test_actual_hash_source_unique_vs_ambiguous_hash_unknown`: 校验唯一哈希与歧义/缺失未知安全回退；
- `test_source_hash_join_not_first_pool_touch`: 校验精确绑定实际源交易，不猜测首个触池交易；
- `test_strict_bool_block_and_evm_ids`: 校验强类型正整数拦截 bool，严格校验 42/66 字符 EVM 标识；
- `test_duplicate_conflict_hash_invalidate_whole`: 校验重复冲突哈希直接整体失效报错；
- `test_decimal_nan_inf_null_unknown`: 校验 Decimal NaN/Inf/null 安全转为 unknown 金额且计数守恒；
- `test_shared_both_pool_dedup`: 双池触碰交易去重不 double count 验证；
- `test_same_tx_excluded_others`: 采样自身交易严格排除出共现统计验证；
- `test_dynamic_verdicts_not_hardcoded`: 动态判据拼装与数据敏感性翻转验证；
- `test_full_pipeline_execution_isolated_dir`: 隔离目录运行全管道，产出 pool_context_details.json 且绝不写入 primary_* 文件。

**执行日志**：
```
============================= test session starts ==============================
rootdir: /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-census-t008-poolcontext
collected 12 items

test_t008_low_route_pool_context.py::test_input_file_hashes PASSED       [  8%]
test_t008_low_route_pool_context.py::test_confirmed_sink_inclusion PASSED [ 16%]
test_t008_low_route_pool_context.py::test_metadata_ordered_vs_stored_projection_partition PASSED [ 25%]
test_t008_low_route_pool_context.py::test_actual_hash_source_unique_vs_ambiguous_hash_unknown PASSED [ 33%]
test_t008_low_route_pool_context.py::test_source_hash_join_not_first_pool_touch PASSED [ 41%]
test_t008_low_route_pool_context.py::test_strict_bool_block_and_evm_ids PASSED [ 50%]
test_t008_low_route_pool_context.py::test_duplicate_conflict_hash_invalidate_whole PASSED [ 58%]
test_t008_low_route_pool_context.py::test_decimal_nan_inf_null_unknown PASSED [ 66%]
test_t008_low_route_pool_context.py::test_shared_both_pool_dedup PASSED  [ 75%]
test_t008_low_route_pool_context.py::test_same_tx_excluded_others PASSED [ 83%]
test_t008_low_route_pool_context.py::test_dynamic_verdicts_not_hardcoded PASSED [ 91%]
test_t008_low_route_pool_context.py::test_full_pipeline_execution_isolated_dir PASSED [100%]

============================== 12 passed in 1.37s ==============================
```

### 6.2 离线产物交付清单与精确 SHA256

所有产物均物化写入目标目录 `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T008_offline_poolcontext`，独占使用 `pool_context_details.json`，严禁写入任何 `primary_*` 前缀文件：

| 产物文件名 | 文件大小 | 精确 SHA256 校验和 |
| :--- | :--- | :--- |
| `pool_context_details.json` | 610,672 字节 | `76e7a866c0b1f39d3925d3c07ae3cc9aa272d765efb1a2e51e0fd2dd7d067264` |
| `sample_cooccurrence_matrix.json` | 153,163 字节 | `d3690804b898a8102f77f8f79e36c068ee9daa418e83cea93b31da98c498065e` |
| `pool_context_summary.json` | 3,365 字节 | `4fe62af55cd4923f28627a9c28bb1ddab744f36ba0aede74620e1795d6fb5faa` |
| `worker_delivery.json` | 2,732 字节 | `9fe98d254133e8a23383a32d563994db945e487f97d6b7d6f74ba843280bebeb` |

---

## 7. 结语与第一性原理总结

普查数据确凿证实：
1. **孤立低频路线是池级高频套利的切片表象**：表面上 $observed\_from \le 5$ 的 33 条目标路线中，93.94% 在池上下文中实际存在 $>5$ 个甚至数十上百个活跃套利发起人；
2. **小样本退化严重**：66.67% 的路线历史样本量 $<5$，任何声称存在“低竞争独占窗口”的推断均由于小样本退化或池上下文盲区而不成立；
3. **负向发现的价值**：此负向结论有效阻止了在生产环境中盲目向这些所谓“低竞争”路线投入过多非必要资源，证实池级竞争对手盘极其充裕活跃，后续建模必须立足于全池上下文（Pool-level Context）及跨池拓扑展开。


## 二级独立验收限定 2026-10-08T06:45:46.348561+00:00

已独核33目标metadataexactroute的n/from和poolcontext所有计数、金额及unknown，与原始basis全12403条(含CONFIRMED_SINK)对齐。31/33目标共享池历史from>5、26/33>20，额外actor的路线关联次数总4631，不是4631独立控制者。86正端点sample的原始sourcehash/block/index连接和六个1/8/32带计数全部独核；同块其它共享池记录存在17/86、前8块25/86、后8块24/86。22/33原路线n<5。当前数字通过，不认证通用parser：其重复hash冲突检查未涵盖所有现金/actor字段，sourcejoin未逐字段认证未来任意输入；源码VERIFIED字串不替代独核。以上不是完整交易覆盖/触发因果/未来低竞争证明。空集合cash0是空和，不是测到零机会。
