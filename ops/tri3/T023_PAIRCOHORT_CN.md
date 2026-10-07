# T-023 821 共享池相邻对与四大高 Revert 发送方群体条件化普查报告

## 1. 任务背景与输入工件

本普查针对在 Arbitrum 测得的 821 笔同池紧邻候选交易对（来自 `T006e_primary/pairs.jsonl`），结合四大高 Revert 发送方（来自 `actual_spray_accounting.json` 的 `top10_by_revert` 前四名）进行群体条件化（Cohort Conditioning）分析与分母区分核算。

### 1.1 严格输入工件与哈希校验

| 工件名称 | 相对路径 | SHA256 哈希 | 大小 / 记录数 |
|---|---|---|---|
| 交易对记录 | `../mev-bot-artifacts/ops/t2/census/T006e_primary/pairs.jsonl` | `835158a1f81cf05c6d36e2f1dbceba5714cb535359dbb830d1a4ee85f2ccff67` | 830 KB / 821 行 |
| 发单统计 | `../mev-bot-artifacts/ops/t2/census/T006e_primary/actual_spray_accounting.json` | `5c18c156f345ebc52a0a2df39c11867140f7d549f390069352e0086eb2ca7fbf` | 3.6 MB / 32,157 笔回执统计 |
| 对回执库 | `../mev-bot-artifacts/ops/t2/census/T006e_primary/pairs_receipts.jsonl` | `a9cbf446c8206d200bc598910078235e1d7cfbfd27eb5c9c34beae5e0f769df8` | 19 MB / 1,501 笔去重回执 |
| 窗口边界 | `../mev-bot-artifacts/ops/t2/feed/T002-logs/segmented-window-boundaries.json` | `9d55541fc6cb41dfd1880482200f89e2482e98d933390f7aa9d0d343c4f923b7` | 2 个有效观测段 / 7,910.45 秒 |
| 资金关系 | `../mev-bot-artifacts/ops/t2/census/T006e_primary/funding_relations.json` | `e971d62c145229db70ddf516a7bf5cb6b3cb96716b677a29ee5ffbce9b806969` | 293 KB / 5 对共享资助 |

---

## 2. 821 对交易精确对账 (Reconciliation)

按照既定准则过滤：
1. `scope == "full_whitelist"`
2. `overlap_required is True`
3. `mode == "immediate_next_transaction"`
4. `in common segments`（时间戳落在 `segmented-window-boundaries.json` 定义的公共观测段单调时钟区间内）
5. 按照 `(block, trigger_hash, candidate_hash)` 三元组去重

### 2.1 对账计算结果

- 原始读取行数：`821`
- 范围排除（`scope != full_whitelist`）：`0`
- 重叠排除（`overlap_required != True`）：`0`
- 模式排除（`mode != immediate_next_transaction`）：`0`
- 窗口外排除（`outside window boundaries`）：`0`
- 去重排除（`duplicates rejected`）：`0`
- 接受交易对数：`821`
- 目标基准数：`821`
- 差值（Delta）：`0`
- 对账裁决（Reconciliation Status）：`EXACT_RECONCILED`

所有 821 对均位于分段单调时钟内（分段 1：`199045118287625` 至 `205622552254745`；分段 2：`206693337553655` 至 `208026351683892`），块号范围为 `82648007` 至 `82736071`。无错误范围混入，精确对账完成。

---

## 3. 四大高 Revert 发送方群体条件化匹配

从 `actual_spray_accounting.json` 的 `top10_by_revert` 中提取按 Revert 交易数排序前 4 位的发送方 EOA：

1. **EOA 1 (`0xad88609d8bb153ee84acb8265a4445b4fb60f6a1`)**：调用目标合约 `0xa8f012faac1c999fa6ee47e4b00c1eea62d35ecb`
2. **EOA 2 (`0x337c2539784f42bdf989ba8bb03d20a95c4b1b6e`)**：调用目标合约 `0xa8f012faac1c999fa6ee47e4b00c1eea62d35ecb`
3. **EOA 3 (`0x835df89eee7c6654079babf00b8fbb724a1ba427`)**：调用目标合约 `0xc4dddf1ee0708dca794c9417f00398eb67497c78`
4. **EOA 4 (`0x0a45dcd332083d412c047f7a20ce804a3fc32c25`)**：调用目标合约 `0xc4dddf1ee0708dca794c9417f00398eb67497c78`

### 3.1 双分母定义与严格隔离

必须显式区分两个完全不同的分母，不得混淆：
- **分母 A（821 紧邻共享池候选对分母，Cohort Denominator = 821）**：表示本观测窗口内所有满足紧邻且共享池条件的候选交易总数。
- **分母 B（各 EOA 窗口内全部入块尝试分母，All Attempts Denominator）**：表示该 EOA 在观测窗口内向所选目标发出的全部入块交易总数。

### 3.2 匹配数据与子集分解

| EOA 地址 | 分母 B (全部入块单数) | 窗口内总 Revert 数 / 率 | 匹配到候选单数 (n) | 分母 A 占比 (n / 821) | 分母 B 捕获率 (n / 全部入块) | 候选中 Revert 数 | 候选中 status1 有 Swap 数 | 候选中进入确证纯现金子集数 | 判据有效性 (Degeneracy) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---|
| `0xad88...f6a1` | 1551 | 1162 (74.9194%) | 15 | 1.8270% (15/821) | 0.9671% (15/1551) | 0 | 15 | 8 | `DEGENERATE_SMALL_SAMPLE_N_15` |
| `0x337c...1b6e` | 458 | 432 (94.3231%) | 1 | 0.1218% (1/821) | 0.2183% (1/458) | 0 | 1 | 0 | `DEGENERATE_SMALL_SAMPLE_N_1` |
| `0x835d...b427` | 435 | 411 (94.4828%) | 0 | 0.0000% (0/821) | 0.0000% (0/435) | 0 | 0 | 0 | `DEGENERATE_ZERO_COHORT_MATCHES` |
| `0x0a45...2c25` | 422 | 405 (95.9716%) | 0 | 0.0000% (0/821) | 0.0000% (0/422) | 0 | 0 | 0 | `DEGENERATE_ZERO_COHORT_MATCHES` |
| **Top 4 合计** | **2866** | **2410 (84.0893%)** | **16** | **1.9488% (16/821)** | **0.5583% (16/2866)** | **0** | **16** | **8** | `ALL_EOAS_DEGENERATE_SMALL_SAMPLE` |
| **非 Top 4 发送方** | - | - | **805** | **98.0512% (805/821)** | - | - | - | - | - |

---

## 4. 判据退化（Degeneracy）报告

设定统计学有效推断最小样本阈值 $n \ge 30$：
1. **EOA 3 与 EOA 4**：在 821 笔紧邻候选交易对中的匹配样本数 $n = 0$，触发 `DEGENERATE_ZERO_COHORT_MATCHES`。由于样本量为零，无法计算其在紧邻池回跑场景中的执行表现。
2. **EOA 2**：在 821 笔紧邻候选交易对中的匹配样本数 $n = 1 < 30$，触发 `DEGENERATE_SMALL_SAMPLE_N_1`。单一样本极易受到随机噪声干扰，不能作为行为模式的统计裁决依据。
3. **EOA 1**：匹配样本数 $n = 15 < 30$，触发 `DEGENERATE_SMALL_SAMPLE_N_15`。虽然具有 15 笔观测，但仍不足 30 笔基准线。
4. **总判决退化状态**：`ALL_EOAS_DEGENERATE_SMALL_SAMPLE`（4 个 EOA 中 0 个达到有效样本门槛）。按照规则，退化层级已被严格排除在总体有效推断之外，不混入总裁决。

---

## 5. 事实计算与负面结论分析（无形容词、不粉饰）

根据第一性原理与实际数值，得出以下事实结论：

1. **紧邻候选与喷射发单的脱节（脱节量 2850 笔）**：
   四大高 Revert 发送方在观测窗口内的全部入块尝试单数高达 2866 笔，但其中仅有 16 笔出现在 821 紧邻候选对中，未匹配尝试单数为 2850 笔（脱节率高达 $2850 / 2866 = 99.4417\%$）。
   这表明：这四大机器人的海量喷射尝试绝大多数（99.44%）**并非紧随特定公开池交易的紧邻回跑**，可能为定时盲发、竞争其他无白名单池或时序落后的孤立尝试。

2. **821 候选对的主体非高 Revert 机器人（差值 789 笔）**：
   在 821 笔紧邻候选交易对中，四大高 Revert 机器人仅占 16 笔（1.9488%），其余 805 笔（98.0512%）均由其他发送方发出。
   两者差值为：$805 - 16 = 789$ 笔。
   这直接推翻了“821 笔紧邻交易主要是由上述高失败率喷射机器人所构成”的假设。

3. **候选中 Revert 状态归零与全量 Revert 的反差（差值 1162 vs 0）**：
   EOA 1 在其全部 1551 笔尝试中产生了 1162 笔 Revert（Revert 率 74.9194%）；然而在匹配进 821 紧邻候选的 15 笔交易中，Revert 数量为 0（Revert 率 0.0000%），15 笔全部为 status1 且均包含标准 Swap 日志，其中 8 笔进入了确证纯现金循环子集。
   但由于 $n = 15 < 30$，此差异标为退化样本，不能外推为“紧邻时必然 100% 成功”。

---

## 6. 触发与候选关系及认识论边界 (Epistemological Boundaries)

### 6.1 可观测字段计算

- **同发送方 (`same_from`)**：在 821 对中，触发交易与候选交易来自同一 EOA 的仅有 **1 对**（块号 82657703，发送方 `0x87aeb03aefef5224513ebbc28eff82fbccd63298`），占比 $1 / 821 = 0.1218\%$。其余 820 对均为不同发送方。
- **同目标合约 (`same_to`)**：在 821 对中，触发交易与候选交易调用同一目标合约的有 **281 对**，占比 $281 / 821 = 34.2266\%$（主要调用公共路由如 Uniswap Universal Router）；其余 540 对调用不同目标合约。
- **共同资助者 (`shared_funder`)**：基于 `funding_relations.json` 的链上转账关系，在触发块前存在共同资助 EOA 的仅有 **5 对**，直接相互资助为 **0 对**。

### 6.2 链上不可观测字段判定（恒定为 UNKNOWN）

| 属性字段 | 裁决状态 | 认识论与工程依据 |
|---|---|---|
| `same_controller` | **UNKNOWN** | 链上不同 EOA 地址既可能属于同一实体（如分布式机器人集群），也可能属于互不相干的独立套利者；同理，相同 `to` 仅代表调用同一公共合约，不可反推控制人同一。链上不存在控制人身份映射。 |
| `causal_trigger` | **UNKNOWN** | 紧邻相邻（Block Index 相差 1 且共用流动性池）仅是套利回跑的时序必要条件，不能直接证明候选交易是因触发交易而产生的因果响应。 |
| `blind` | **UNKNOWN** | 74%~96% 的高 Revert 率支持反复尝试和付费失败的事实，但无法证明发单时是否基于本地公开池模拟、已出块信号或外部信息，不能排除反应式竞速。 |
| `private_channel` | **UNKNOWN** | 821 对交易同块且处于同一个 Feed 消息到达，是 Arbitrum 公共 Sequencer Feed 广播协议的技术特性（一个消息包含一个完整 L2 块），不能证明存在私有通道、排序器优先权或私有 RPC 通道。 |

### 6.3 分析范围严正声明

- **分析范畴**：`DESCRIPTIVE_ADJACENT_COHORT_RATES_ONLY`（仅为描述性相邻群体比率）。
- **非盈利概率**：`not_probability_of_profit = True`。本比率不可作为交易盈利概率。
- **非策略期望**：`not_strategy_replication_ev = True`。本数据无法折算为策略复制的期望收益（EV），原因是：缺乏未观测的链下网络延迟分布、私有 Gas 竞价拍卖成本以及多代币未平仓库存定价。

---

## 7. 测试套件验证记录

编写并运行专用测试套件 `test_t023_paircohort.py`，全部 8 项测试均在前台通过，测试耗时 0.077 秒。

```text
test_candidate_failure_and_swap_accounting (test_t023_paircohort.TestPairCohort.test_candidate_failure_and_swap_accounting)
Distinguish status0 (revert) vs status1 with Swap vs status1 without Swap. ... ok
test_degeneracy_handling (test_t023_paircohort.TestPairCohort.test_degeneracy_handling)
Check that small n (< 30) or n=0 is marked DEGENERATE and excluded from primary verdicts. ... ok
test_different_froms_not_proof_controller_and_unobservables (test_t023_paircohort.TestPairCohort.test_different_froms_not_proof_controller_and_unobservables)
Different froms must NOT prove different controller; unobservables must be UNKNOWN. ... ok
test_duplicate_pairs_dedup (test_t023_paircohort.TestPairCohort.test_duplicate_pairs_dedup)
Duplicate pairs on (block, trigger_hash, candidate_hash) must be deduplicated. ... ok
test_missing_receipt_handled (test_t023_paircohort.TestPairCohort.test_missing_receipt_handled)
Missing receipts must be reported in missing counts and not crash analysis. ... ok
test_outside_window_filtered (test_t023_paircohort.TestPairCohort.test_outside_window_filtered)
Pairs outside window boundaries must be rejected. ... ok
test_reconciliation_exact_821_integration (test_t023_paircohort.TestPairCohort.test_reconciliation_exact_821_integration)
Integration test with actual primary artifacts to reconcile exactly 821 pairs. ... ok
test_wrong_scope_and_mode_filtered (test_t023_paircohort.TestPairCohort.test_wrong_scope_and_mode_filtered)
Non-full_whitelist, overlap_required False, or wrong mode must be filtered. ... ok

----------------------------------------------------------------------
Ran 8 tests in 0.077s

OK
```

---

## 8. 交付物与提交清单

按照指令，仅修改并交付三个白名单文件：
1. `tools/chain_census/t023_paircohort.py`
2. `test_t023_paircohort.py`
3. `ops/tri3/T023_PAIRCOHORT_CN.md`

输出数据生成路径：
`/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T023_paircohort/t023_paircohort_analysis.json`
