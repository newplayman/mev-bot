# T008o 聚焦研究离线输入包规范与物化报告

- **任务代号**: `T008_offline_focusedinputs` (T008o)
- **交付作者**: `worker` (严禁伪造 primary 批准标签，所有数字须由 primary 独立复核)
- **执行模式**: 纯离线前台执行 (FOREGROUND ONLY, 无网络 / RPC / 生产部署 / 进程控制)
- **状态裁决**: `DELIVERY_COMPLETE_OFFLINE_STAGING`

---

## 1. 核心公理与设计原则

1. **确定性候选人群公理 (Selected Population vs Blind Merge)**:
   - 本研究输入包为前瞻性聚焦研究专属物化，绝非旧 736 个扩展白名单池的盲目混入；
   - 目标群体严格界定为：8 个历史 T018 仿真盈利种子池，叠加对手套利后出现 $\ge 2$ 个独立正采样区块且历史观察交易发起人地址 $\le 5$ 的双池候选路由；
   - 路由筛选基于上游经 Primary 验收的 `t008_residual_episode_summary.json` 执行精确上游汇总筛选（upstream-summary selection，绝不声称未实现的 raw recomputation）；实测准确筛选出 33 条候选路由；
   - 候选对标识必须采用全量规范化 `candidatepair ID`（例如 `pair_{token0}_{token1}__pools_{pool0}_{pool1}`），严禁使用缩写代币符号或截断哈希。

2. **字节等价复制、零合成与 Rust Loader 兼容公理 (Byte-Equivalent Value Copy & Rust Loader Compatibility)**:
   - 离线 `focused_watchlist.json` 必须严格从既有 `baseline_watchlist.json` 与 `extended_watchlist.json` 复制元数据 values；
   - `pair_index` 结构必须严格符合实际 Rust loader 规范（`rh_replay/src/types.rs:207,214`）：`Vec<ExportedPairItem>`，即 JSON 列表 `[{"pair": [token0, token1], "pools": [pool0, ...]}]`，严禁序列化为字典；
   - `v3_onchain_fee_venues` 必须直接从 baseline 复制实际列表，缺失源字段立即 fail/reject 报错，严禁发明任何默认 fallback 列表；
   - 严禁伪造或合成 `fee`、`decimals`、`tick_spacing`、`hooks`、`factory` 或原生代币包装别名（wrapper aliases）；
   - 若目标候选池在 baseline 与 extended 两份词典中存在属性差异，**严禁 First-Win**，单独排除冲突池并显式上报为 `UNRESOLVED_METADATA_CONFLICT`，不引发无关池的全局崩溃。

3. **缺失覆盖显式隔离公理 (Explicit Unknown Missing Coverage)**:
   - 候选池若在基准与扩展 watchlist 中均无元数据，必须单独在 `unresolved_missing_pools` 中列出；
   - 绝不可仅因池地址存在于白名单或日志中就宣称已解析（resolved bare address）。

4. **小样本退化独立标注公理 (Small Sample Degeneracy)**:
   - 单路线历史观测样本量 $n < 5$（历史总记录数或交易数 $< 5$）必须显式标记为 `DEGENERATE`，并从低竞争独占窗口的判定中排除；
   - 绝不因低观察发起人地址数量少（$\le 5$）就盲目宣称低竞争或护城河，更不作正样本因果存活宣称（no positive-only survival causal claim）。

5. **排序准则与未来 EV 隔离公理**:
   - 候选集 Top 10 最大子集筛选必须严格依据显式历史观测字段（`positive_sample_blocks_count` 降序、`raw_positive_records_count` 降序、`historical_txs_count` 降序、`candidate_pair_id` 字典序升序）；
   - 严禁引入任何未经执行器穿透验证的 future EV。

6. **离线采样预注册公理 (Offline Sampling Preregistration)**:
   - Baseline 对照组与 Focused 试验组必须严格逐个单组运行（one-at-a-time，严禁并发）；
   - 每次采样运行时长必须 $\ge 60$ 分钟；
   - 执行前必须获得明确的 P4 recovery 授权并完成健康防护检查（healthguard）；
   - 当前时间窗口严格处于 NO RPC 状态，严禁任何实盘或网络启动。

---

## 2. 输入源凭证与校验和

所有输入源均为只读挂载，其实测 SHA256 校验和如下：

| 输入凭据文件 | 文件大小 (bytes) | SHA256 校验和 | 角色说明 |
|---|---|---|---|
| `T005_basis.jsonl` | 26,217,406 | `2d51e3f6ace4e414740d8805e066c64b7adcaa64a94b8ec0af9c03ab38dbd3b1` | 历史 20 小时套利基准交易与参与者基准 |
| `T007_endstates.jsonl` | 7,505,523 | `12b9f54369fc1bbb610f9bd6e224130c221a7a3fa4e6821231071cd07452f5b5` | 3117 笔对手套利末态切片凭证 |
| `baseline_watchlist.json` | 2,421,585 | `83d328569691e28a01cb691333fb8534e8fcb17a939bf344cd2850e8e8125ea3` | 基准 3023 池离线元数据 |
| `extended_watchlist.json` | 2,476,270 | `0c467af3dfb756fd23e5faec2bc82938482d14f7d78ff9345342ea6a7b5d98da` | 扩展 3101 池离线元数据 (3023+78) |
| `pool_whitelist.json` | 236,828 | `73ac9f5ce3550e8bd3a6d0a7b65bd99bdb037211dd53d99298c35c59db9d0308` | 3674 资金池白名单快照 |
| `T008_primary_seed_static_inventory.json` | 6,774 | `d4403f7ceb32cca044b75723395807deaab56a7083e058e770f7f922346a633c` | 8 个种子池静态清单 |
| `t008_residual_episode_summary.json` | 951,495 | `6c046256d2ce57175277e5f3b2a6fd8bea6679055ee6111d1f6e04939b9c3ab7` | 独立 episode 采样与路由汇总 |

---

## 3. 候选集与池清单对账审计

### 3.1 总体规模与构成
- **种子池数量 (Seed Pools)**: 8 个 (精确对应 T018 仿真盈利池)
- **候选双池路由数量 (Candidate Routes)**: 33 条
- **候选双池涉及的独立池数 (Candidate Distinct Pools)**: 54 个
- **总体唯一样本池总数 (Total Distinct Pools)**: $8 + 54 - 1 (\text{交集}) = 61$ 个
- **已解析元数据池 (Watchlist Resolved Pools)**: 57 个
- **未解析缺失元数据池 (Unresolved Missing Pools)**: 4 个

### 3.2 4 个缺失元数据候选池隔离审计
以下 4 个池地址虽然属于 33 条候选路由之一，但在 `baseline_watchlist.json` 与 `extended_watchlist.json` 中均无完整结构化元数据：
1. `0xeb3ad9bd8ce398eee5cbff417a13e16c3388e750`: 缺失于 baseline/extended 及 pool_whitelist；
2. `0xd8d4383140295276815125fb1886cc3f5d6fbfe2`: 存在于 pool_whitelist，但在 watchlists 中无元数据；
3. `0xfb5637e6163279cb22fdf15b0fe5239b79e7e025`: 缺失于 baseline/extended 及 pool_whitelist；
4. `0xc97894fc00c6eeb060838559d905b4c2253fd429`: 存在于 pool_whitelist，但在 watchlists 中无元数据。

> **处理决策**:
> 严格将其隔离记录于 `target_registry.json` 的 `missing_coverage_details` 中，状态标记为 `UNRESOLVED_MISSING_METADATA`。严禁为其伪造任何费率或 tickspacing 字段，更不将其注入 `focused_watchlist.json`。

### 3.3 小样本退化与竞争认证阻断
对 33 条候选路由的样本规模核验表明：
- **$n < 5$ 退化路由数量 (Degenerate Routes)**: **22 条** (占比 66.67%)
- **$n \ge 5$ 非退化路由数量 (Non-Degenerate Routes)**: **11 条** (占比 33.33%)

> **判据动态拼装结论**:
> 在筛选出的 33 条低观察发起人路由中，退化路由占比达到 66.67%（22/33 条）。数据表明，绝大多数低观察发起人现象（$\le 5$）本质上是由样本极其稀疏（历史总交互数 $< 5$）所致，而非真正的结构性低竞争蓝海。所有 22 条退化路由已显式附带 `DEGENERATE` 标志，严禁将其作为低竞争或独占护城河向策略层背书。

---

## 4. Top 10 聚焦最大子集明细 (基于纯历史观测字段)

按照 `positive_sample_blocks_count DESC`, `raw_positive_records_count DESC`, `historical_txs_count DESC` 排序选取的 Top 10 子集如下：

| 排名 | 候选对规范 ID | 独立正块数 | 原始正记录 | 历史总交易 | 观察发起人 | 退化标志 |
|---|---|---|---|---|---|---|
| 1 | `pair_0x0bd7d308..._0x5fc5360d...__pools_0x52e65b17..._0xe163485c...` | 10 | 10 | 14 | 4 | `NON_DEGENERATE` |
| 2 | `pair_0x0bd7d308..._0x39dbed3a...__pools_0x51b6ca77..._0x544e1492...` | 5 | 5 | 5 | 5 | `NON_DEGENERATE` |
| 3 | `pair_0x020bfc65..._0x0bd7d308...__pools_0x5eaed561..._0xd42a4910...` | 4 | 4 | 7 | 3 | `NON_DEGENERATE` |
| 4 | `pair_0x0bd7d308..._0x45242320...__pools_0x23760991..._0x2aa3a242...` | 4 | 4 | 4 | 4 | `DEGENERATE` |
| 5 | `pair_0x020bfc65..._0x0bd7d308...__pools_0x5da1aa1a..._0xd42a4910...` | 3 | 3 | 4 | 4 | `DEGENERATE` |
| 6 | `pair_0x5fc5360d..._0xaa07a0e9...__pools_0x75ee7173..._0xf2590eba...` | 3 | 3 | 4 | 4 | `DEGENERATE` |
| 7 | `pair_0x0bd7d308..._0x5fc5360d...__pools_0x7a351689..._0xc5a01c57...` | 3 | 3 | 3 | 3 | `DEGENERATE` |
| 8 | `pair_0x0bd7d308..._0x5fc5360d...__pools_0xc5a01c57..._0xfae65eaa...` | 3 | 3 | 3 | 3 | `DEGENERATE` |
| 9 | `pair_0x5fc5360d..._0xaa07a0e9...__pools_0xcf357ba9..._0xf2590eba...` | 3 | 3 | 3 | 3 | `DEGENERATE` |
| 10 | `pair_0x5fc5360d..._0xd0601ce1...__pools_0x960ade7a..._0xdac1904d...` | 2 | 2 | 8 | 4 | `NON_DEGENERATE` |

---

## 5. 离线采样预注册规范说明 (Preregistration Note)

为了防范过拟合与数据污染，离线实验必须遵循以下预注册限制：
1. **单组执行约束**: Baseline 组与 Focused 组严禁并行启动，必须逐一串行测量；
2. **时效下限约束**: 每一轮离线采样的持续时间不得低于 60 分钟；
3. **P4 门禁约束**: 未获得明确的 P4 恢复授权以及健康防护检查通过之前，系统保持严格断网；
4. **当前窗口状态**: `CURRENT_WINDOW_NO_RPC_NO_LAUNCHES`；
5. **正样本证据规格**: 必须具备已知的执行器、固定交易哈希、规范类型为 true、原始 raw E full plan 以及实际 gas 费用，严禁采用强加缺席假设（forced absence route）。

---

## 6. 物化交付物与校验和清单

所有文件已生成至离线 staging 目录：
`/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T008_offline_focusedinputs`

| 产物文件名 | 文件大小 (bytes) | SHA256 校验和 | 内容描述 |
|---|---|---|---|
| `target_registry.json` | 64,984 | `63a20b856a71ed80a90ef85357f11caafed98e01015a9136f1867d8e1943cbc1` | 包含 8 种子池、33 候选路由、Top 10 子集、退化标志与缺失覆盖报告 |
| `focused_watchlist.json` | 45,650 | `e1fc8f6819c2c21718956dcd7cc6b7aadfd9559fef75a3a35c2bfa6aa22d0608` | 符合 Rust loader 规范的 57 池 byte-equivalent 离线观察清单 (Vec<ExportedPairItem>) |
| `focused_whitelist.json` | 244,178 | `8ecb7ad92cddf93202dbdca8f65534764907871fb94221e9b4e88221e617e06d` | 白名单合法性快照副本 (snapshot-only) |
| `group_sources.json` | 3,155 | `b60739690f65e7a5b8456c5f4e3cd941e53526a01ec4eb604fb74318e8c56056` | 数据源凭证哈希、纳入排除原因与离线预注册说明 |
| `worker_delivery.json` | 1,575 | `a071dc1f7a6cf343edbeb81c37ad29310f6f8452bbc8ead1fe9e9160d3ece141` | 工件元数据清单 (作者为 worker，绝无伪造 primary approval) |

---

## 7. 单元测试与验收结论

执行测试命令:
```bash
pytest test_t008_focused_research_input_bundle.py -v
```
测试结果: **13 passed in 0.31s** (100% 通过)。

测试覆盖要点:
1. `test_input_sha256_binding`: 输入凭证严格 SHA 绑定 (7 个源文件)；
2. `test_seed_pools_frozen_count`: 8 个旧 T018 仿真盈利种子池冻结核验；
3. `test_candidate_routes_derived_counts`: 上游汇总精确筛选出 33 条候选路由，22 条标记 DEGENERATE (n<5)，11 条 NON_DEGENERATE；
4. `test_top10_subset_selection`: 仅凭历史显式观测字段稳定单调降序选取 Top 10，严禁 future EV；
5. `test_metadata_raw_value_copy_and_schema`: 逐字段 byte-equivalent 复制，无合成属性；
6. `test_focused_watchlist_pair_index_json_list_schema`: pair_index 严格遵循 Rust loader `Vec<ExportedPairItem>` 规范，两 token 按 canonical 排序；
7. `test_missing_venue_field_rejects_without_default`: baseline 缺失 v3 交易场所配置时严格抛错拒绝，绝无预设 fallback 默认列表；
8. `test_metadata_missing_pools_explicit`: 4 个缺失池显式隔离上报，绝不臆造；
9. `test_target_metadata_conflict_handled_individually`: 目标池冲突时单独排除并上报 UNRESOLVED，拒绝 first-win，无关池冲突不引发全局崩溃；
10. `test_no_synthetic_metadata_or_zero_defaults`: 无凭证字段严格保持 UNKNOWN，严禁补零；
11. `test_offline_preregistration_note`: 严格预注册离线单组执行 $\ge 60$ min 与 P4 恢复授权门禁；
12. `test_deterministic_bundle_generation`: 相同输入完全确定性复现，生成相同哈希；
13. `test_frozen_actual_counts`: 全量冻结计数 (8 种子, 33 候选, 10 Top10, 22 退化, 57 解析, 4 缺失) 严格对账。
