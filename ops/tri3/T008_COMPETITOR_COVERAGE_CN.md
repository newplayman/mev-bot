# T-008b 新对手覆盖地图与多时窗离线覆盖分析报告

## 1. 证据链输入与哈希清单 (Input Evidence & SHA-256 Manifest)

本报告由离线确定性分析工具 `tools/chain_census/t008_competitor_coverage.py` 流式处理生成。
所有结论句均由判据变量动态拼接组装，严禁写死结论，禁止用形容词替代计算，退化判据显式标记 DEGENERATE。

| 证据源文件 / 输入项 | 状态 | SHA-256 校验和 | 规模 / 说明 |
| :--- | :--- | :--- | :--- |
| `T005_basis.jsonl` | **PRESENT** | `2d51e3f6ace4e414740d8805e066c64b7adcaa64a94b8ec0af9c03ab38dbd3b1` | 见正文 |
| `actual_spray_accounting.json` | **PRESENT** | `5fb3a56b5c71a65948c29c1175a9d7efda0803332ccae7a2879c6a34fd9e44cd` | 见正文 |
| `baseline_watchlist.json` | **PRESENT** | `83d328569691e28a01cb691333fb8534e8fcb17a939bf344cd2850e8e8125ea3` | 见正文 |
| `extended_watchlist.json` | **PRESENT** | `0c467af3dfb756fd23e5faec2bc82938482d14f7d78ff9345342ea6a7b5d98da` | 见正文 |
| `pairs.jsonl` | **PRESENT** | `a9e8f878a2024a99373b47ca387a10adb3373df07ffd4bcc466bc32168226654` | 见正文 |
| `pairs_receipts.jsonl` | **PRESENT** | `56b904b7ac8ef4436fff59d9d301d0cff58a07ee74136f177af41f182e471e57` | 见正文 |
| `pool_whitelist.json` | **PRESENT** | `73ac9f5ce3550e8bd3a6d0a7b65bd99bdb037211dd53d99298c35c59db9d0308` | 见正文 |
| `t018_fillsim.jsonl` | **PRESENT** | `07c92404a40d1b0deb5324890a4d44966f9048149e96409d11757f20514e4cd6` | 见正文 |
| `t018_shadow_candidates.jsonl` | **PRESENT** | `316379962b2872addc2af47a2d9dfeaf3cb0cf29f6bd56e195ae34dac1e2e9e8` | 见正文 |

## 2. 核心判据动态裁决声明 (Dynamic Verdict Statements)

- **T018 正路线匹配判据**：`T018_SIMULATED_POSITIVE_ROUTE_MATCH(t005_coverage=8/8=1.0000, t006e_coverage=5/8=0.6250, non_degenerate=6, degenerate=2)`
- **全量监控池 Universe 覆盖判据**：`UNIVERSE_COVERAGE_STATEMENT(baseline=917/3023=0.3033, no_observed=2106; extended=995/3101=0.3209, no_observed=2106; whitelist=1189/3674=0.3236, no_observed=2485)`
- **时间窗口断裂与不重叠约束**：`TEMPORAL_WINDOW_DISJOINT_STATUS(disjoint=True, gap_t005_to_t006e=232440_blocks, gap_t006e_to_t018=102959_blocks, absence_proof_accepted=False, unobserved_classification='NO_OBSERVED_CONFIRMED_ARBITRAGE', persistent_spread_unexecuted='UNKNOWN')`
- **多 Leg 交叉池收益非可加性约束**：`PROFIT_NON_ADDITIVITY_ASSERTION(dedup_net=2081.6022120788486968781186, summed_pools_net=5727.5757794319104249975752, overlap_delta=3645.9735673530617281194566, pool_profit_sum_allowed=False)`

## 3. T005 Basis 流式对手与池/币对累加统计 (T005 Competitor Census)

- **总处理交易记录数 (非 metadata)**：12403
- **元数据段数 (Metadata Segments)**：1（涵盖 seg1 至 seg5，区块范围 81709409 至 82415567）
- **独立竞争对手 (Distinct Actors)**：968
- **实测独立物理池 (Distinct Pools)**：2489
- **实测精确代币对 (Exact Canonical Token Pairs)**：1390
- **交易级去重已知净收益**：`2081.6022120788486968781186` USD（涵盖 12254 笔交易）
- **各池关联收益简单求和**：`5727.5757794319104249975752` USD
- **池收益重叠差值 (Overlap Delta)**：`3645.9735673530617281194566` USD

> [!IMPORTANT]
> **池重叠收益不可直接相加规则**：在多 Leg 循环套利中，单笔交易触碰多个池，若将各池的关联交易收益相加，将导致重复核算。因此全局收益严格基于去重交易哈希核算，单池收益仅作为该池关联交易流量权重，两者差值明确记录为 +
> 3645.9735673530617281194566 USD。

## 4. T006e 头部发送者与 Swap Pool 覆盖核算 (T006e Spray Accounting)

- **采样时限**：2.1973 小时 (7910.45 秒)
- **实际采样区块范围**：[82648007, 82736071]（覆盖 88,132 区块跨度）
- **已匹配收据交易总量**：32157
- **涉及独立发送者 (Actors)**：4430
- **pairs.jsonl 候选池数**：388
- **receipts 产生 Swap 事件物理池数**：683

> [!NOTE]
> **非盲目轻信 status 机制**：T006e 头部发送者（如 `0xad88609d...` 发送 1551 笔、389 笔 status=0x1、1162 笔 revert）的实际池覆盖不仅看 status，更基于收据 logs 中实际触发的 Swap 事件（0xd78ad9...、0xc42079...、0x40e9ce...）进行物理验证。

## 5. T018 Block-Final 正路线物理池匹配与退化检验 (T018 Matching & Degeneracy)

T018 块末模式实际模拟产出 7 笔 ArbExecuted 成功交易，对应 4 条独立正路线、涉及 8 个物理池：

| 物理池地址 / PoolKey | 协议 | T005 交易数 n | T005 竞争对手数 | T005 净收益 USD | T006e 覆盖 | 退化判定 |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| `0x008d840b94c02cd33de9346fff07e2d810789791` | `other_v3_factory_0x5481864d` | 30 | 25 | 1.29224463770133168583 | NO | NON_DEGENERATE (n >= 5) |
| `0x08c61bce766fd0d83145a71e14c282c592f3ab4b` | `other_v3_factory_0x5481864d` | 47 | 32 | 3.8437540868152022222 | YES | NON_DEGENERATE (n >= 5) |
| `0x0e40080f39c897b93a60eadfd2b45ffb3e143b39` | `other_v3_factory_0xaa5865dc` | 3 | 2 | 0.052085452172151651 | NO | **DEGENERATE** (n < 5) |
| `0x24107d152f14a76d292123265ae3f3c71f863fc2f4ef7ba49d64e78d28ea379e` | `uniswap_v4` | 817 | 222 | 198.69667178872935384576 | YES | NON_DEGENERATE (n >= 5) |
| `0x39a200271525e9641e799127bdab299daef21953` | `uniswap_v3` | 2 | 2 | 0.044367845266904324 | NO | **DEGENERATE** (n < 5) |
| `0x4e3c581d3043cfc06bfd425011cc3f590f2db319cd9f2103927f5a978194914d` | `uniswap_v4` | 90 | 65 | 5.1914818475204177042 | YES | NON_DEGENERATE (n >= 5) |
| `0x8132252bd65e7c03f7b57739e1db1c58d6ee792f` | `other_v3_factory_0xaa5865dc` | 319 | 105 | 13.00091757417133180633 | YES | NON_DEGENERATE (n >= 5) |
| `0x93cc54eb4e1928e841cb8b2e488bd82e8d97d56e0aab16cf078ef71c576dcded` | `uniswap_v4` | 21 | 15 | 1.1606603077814185579 | YES | NON_DEGENERATE (n >= 5) |

- **T018 物理池在 T005 覆盖率**：8/8 (**1.0000**，差值：0)
- **T018 物理池在 T006e pairs 覆盖率**：5/8 (**0.6250**，未直接配对：3)
- **非退化合格池数 (n >= 5)**：**6** / 8
- **退化排除池数 (n < 5)**：**2** / 8（`0x0e4008...` n=3，`0x39a200...` n=2，因样本过小排除出主裁决）

## 6. 全量监控池 Universe 覆盖对照与缺记录判定

| 资产池清单类别 | 总池数 (Denominator) | T005 实测覆盖池数 | 实测覆盖率 | 无记录池数 (NO_OBSERVED_CONFIRMED_ARBITRAGE) |
| :--- | :--- | :--- | :--- | :--- |
| **Baseline Watchlist** | 3023 | 917 | **0.3033** | 2106 |
| **Extended Watchlist** | 3101 | 995 | **0.3209** | 2106 |
| **Pool Whitelist** | 3674 | 1189 | **0.3236** | 2485 |

> [!IMPORTANT]
> **缺记录定性约束**：对于上述未在 T005 捕获交易的池（如 Baseline 2106 个池），**只能判定为 NO_OBSERVED_CONFIRMED_ARBITRAGE**，严禁判定为 NO_COMPETITOR 或「无价差」。
> 时间窗口断裂说明：T005 (区块 81709409..82415567)、T006e (82647960..82736091)、T018 (82839030..82876764) 互不重叠（间隙分别达 232,393 区块与 102,939 区块）。
> **严禁将不重叠时窗缺记录认证为低竞争**；若未同时采集价格与全量交易，则长期有价差无出手的情况严格标记为 **UNKNOWN**。

## 7. 排序 TargetMap 优先级排名 (Top Ranked Target Pools)

下表展示可复跑的排序 TargetMap（按 Priority Tier、交易量 n、对手数、净利综合排序，退化与无记录项已降级）：

| 排名 | 物理池地址 | 优先级分类 | T018正路线 | T006e覆盖 | 交易数 n | 对手数 | 已知净收益 USD | 退化标记 |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| 1 | `0x24107d152f14a76d292123265ae3f3c71f863fc2f4ef7ba49d64e78d28ea379e` | `HIGH_PRIORITY_CONFIRMED_T018_MATCH` | YES | YES | 817 | 222 | 198.69667178872935384576 | OK |
| 2 | `0x8132252bd65e7c03f7b57739e1db1c58d6ee792f` | `HIGH_PRIORITY_CONFIRMED_T018_MATCH` | YES | YES | 319 | 105 | 13.00091757417133180633 | OK |
| 3 | `0x4e3c581d3043cfc06bfd425011cc3f590f2db319cd9f2103927f5a978194914d` | `HIGH_PRIORITY_CONFIRMED_T018_MATCH` | YES | YES | 90 | 65 | 5.1914818475204177042 | OK |
| 4 | `0x08c61bce766fd0d83145a71e14c282c592f3ab4b` | `HIGH_PRIORITY_CONFIRMED_T018_MATCH` | YES | YES | 47 | 32 | 3.8437540868152022222 | OK |
| 5 | `0x008d840b94c02cd33de9346fff07e2d810789791` | `HIGH_PRIORITY_CONFIRMED_T018_MATCH` | YES | NO | 30 | 25 | 1.29224463770133168583 | OK |
| 6 | `0x93cc54eb4e1928e841cb8b2e488bd82e8d97d56e0aab16cf078ef71c576dcded` | `HIGH_PRIORITY_CONFIRMED_T018_MATCH` | YES | YES | 21 | 15 | 1.1606603077814185579 | OK |
| 7 | `0x52e65b17fb6e5ba00ed806f37afcd2daa50271ca` | `HIGH_PRIORITY_CONFIRMED_T006E_MATCH` | NO | YES | 2153 | 554 | 318.264511331819026248271 | OK |
| 8 | `0x91e9823a895a2d05a2c853fbd1619da089b36054f0a342039a0e8046608bbece` | `HIGH_PRIORITY_CONFIRMED_T006E_MATCH` | NO | YES | 833 | 205 | 66.7213949889544608864 | OK |
| 9 | `0x0e44ed3a915856c833274e7b4915ab7a0e767347e68c12678db81880d7dc0d29` | `HIGH_PRIORITY_CONFIRMED_T006E_MATCH` | NO | YES | 804 | 200 | 71.6872813687337352478 | OK |
| 10 | `0xf4d0171f995d576b972aa982080eaf4da456cf9e` | `HIGH_PRIORITY_CONFIRMED_T006E_MATCH` | NO | YES | 770 | 337 | 40.2187980498665891260406 | OK |
| 11 | `0x3b0cbf0603ecc67b5fc9bb4fbb6ac9e08d3b2f406b63d1662a36063a7fe5e866` | `HIGH_PRIORITY_CONFIRMED_T006E_MATCH` | NO | YES | 615 | 214 | 84.34770851097263190253 | OK |
| 12 | `0x40521592c1698c730b85f2e0f3c1a59b33ae2f98` | `HIGH_PRIORITY_CONFIRMED_T006E_MATCH` | NO | YES | 611 | 224 | 48.78896030784998543715 | OK |
| 13 | `0x7a35168956f129c032ec035cc47383a605a71df0` | `HIGH_PRIORITY_CONFIRMED_T006E_MATCH` | NO | YES | 601 | 211 | 78.236561814645139228531 | OK |
| 14 | `0x05e146f995aa70d0bf8481ee3d27368a537a8e0d` | `HIGH_PRIORITY_CONFIRMED_T006E_MATCH` | NO | YES | 522 | 188 | 45.02079527277122174798 | OK |
| 15 | `0x6444a8e0b267406a15db74ca00c4a24bdfa81ed3180f5b6d0851f8ed6f4f29c5` | `HIGH_PRIORITY_CONFIRMED_T006E_MATCH` | NO | YES | 397 | 182 | 38.01962037980418196265 | OK |

## 8. 总结与工人交付声明 (Worker Delivery Assertion)

- 本报告由 worker 独立生成并交付，primary 负责独立验收。
- 结论为负或存在退化项属于客观数据反映，完全可接受且如实呈现，绝不粉饰。
- 主判据裁决：`T018_SIMULATED_POSITIVE_ROUTE_MATCH(t005_coverage=8/8=1.0000, t006e_coverage=5/8=0.6250, non_degenerate=6, degenerate=2)` 且 `TEMPORAL_WINDOW_DISJOINT_STATUS(disjoint=True, gap_t005_to_t006e=232440_blocks, gap_t006e_to_t018=102959_blocks, absence_proof_accepted=False, unobserved_classification='NO_OBSERVED_CONFIRMED_ARBITRAGE', persistent_spread_unexecuted='UNKNOWN')`。