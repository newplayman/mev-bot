# T006e 候选配对身份拓扑离线分析报告 (T006e_IDENTITY_CN)

## 1. 分析目标与范围

本分析针对 Arbitrum Sequencer Feed 派生的双交易候选配对（Pair）进行离线发起者身份（Identity / Sender Provenance）拓扑分析。
所有数据源均基于本地已有快照与日志文件，严禁引入网络、RPC、外部私钥或进程控制。分析旨在通过第一性原理验证 Trigger 交易与 Candidate 交易是否具备同主体性（Same-party Hypothesis）。

- **分析范围约束**：
  - `scope` == `"full_whitelist"`
  - `overlap_required` == `True`
  - `mode` == `"immediate_next_transaction"`
  - 双笔交易的 feed 单调纳秒时间戳（`mono_ns`）必须共同落在 `segmented-window-boundaries.json` 划定的公共观测窗口区间内。
- **输出产物目录**：
  - `../mev-bot-artifacts/ops/t2/census/T006e_actual/`
  - 交付文件：`tx_index.jsonl`、`identity.json`、`receipt_candidates.json`。

---

## 2. 证据源与输入哈希凭证

| 证据项 | 本地文件路径 | SHA256 校验和 | 样本量/行数 |
| :--- | :--- | :--- | :--- |
| 窗口边界 | `T002-logs/segmented-window-boundaries.json` | `d057aef2840dbfc1d3a45b0a9bc1b68aced4459150cdf6c33cd6b8493bc7efa1` | 2 个独立窗口 |
| 泛化配对日志 | `T002-logs/frame-pair-partial-generic/pairs.jsonl` | `014cd9762aa0dc06a6ccd657f3b0f99084b27dc92674a927bd7c451d11ce7467` | 总行数 29093，过滤入选 766 |
| 恢复配对日志 | `T002-logs/recovery-closed-pairs/pairs.jsonl` | `e0539216cd28a418921c52f69709f20e9a500d7eda3f16af1be818537963f5c9` | 总行数 2883，过滤入选 55 |
| Capture 1 | `T002-capture/feed_stage0_full7210_20261008_012649_271669000.jsonl.gz` | (只读流式解析) | 窗口 1: [199045118287625, 205622552254745] |
| Capture 2 | `T002-capture/feed_stage0_full7210_20261008_033417_829792000.jsonl.gz` | (只读流式解析) | 窗口 2: [206693337553655, 208026351683892] |

去重规则：以 `(block, trigger_hash, candidate_hash)` 为主键去重，两文件合计获得 821 笔有效配对，覆盖 1501 个独立交易哈希。

---

## 3. 第一性原理与方法论设计

1. **按需恢复发起者签名，杜绝全量 ECDSA 计算膨胀**：
   - 离线 capture 包含数百万条 feed 消息，逐笔执行 ECDSA secp256k1 恢复耗时极大且不必要。
   - 本工具先读取过滤后的 821 笔配对，提取出 1501 个目标哈希集合；随后扫描 gzip capture 流，仅在哈希命中时调用 `feed_stage0_decoder.py` 的只读 `decode_raw_signed_transaction(raw, recover_sender=True)` 解析 RLP 并恢复 `from` 地址。
   - 绝对不生成、签名或发送任何新交易。
2. **相同顶层目标（`same_to`）绝不等于同主体**：
   - 在以太坊与 Arbitrum 生态中，大量不同交易发起者（EOA）均调用相同的公共基础设施（如 Uniswap Universal Router、Multicall 合约、公共交换池合约）。
   - 若 Trigger 与 Candidate 调用相同的 `to` 合约，但发起方 `from` 地址不同（`diff_from_same_to`），第一性原理判定其为**不同参与者对同一公共流动性目标的并发竞争**，绝对不能归类为同一实体。
3. **未知资金链与窗口外数据保持 UNKNOWN**：
   - 缺乏外部资助关系图谱或超出时间戳窗口的交易严格归入 UNKNOWN，不作主观假设。

---

## 4. 实测统计与计算数据

所有计算均以严格数值与占比呈现，杜绝形容词代替数据。

### 4.1 总体计数与配对拓扑分类

- **总去重配对数（n）**：`821`
- **独立交易哈希数**：`1501`
- **成功恢复签名交易数**：`1501 / 1501` (`100.00%`)，未恢复/缺失数：`0` (`0.00%`)
- **独立 Candidate 哈希数**：`821`
- **独立 Trigger 哈希数**：`821`

| 关系分类 | 判定条件 | 配对数量 | 占比 (%) | 差值与说明 |
| :--- | :--- | :--- | :--- | :--- |
| **`both_same`** | `from` 相同 且 `to` 相同 | `0` | `0.00%` | 差值 = 821 - 0 = 821 笔不满足 |
| **`same_from`** | 仅要求 `from` 相同 | `1` | `0.12%` | 差值 = 821 - 1 = 820 笔不同发起人 |
| **`same_to`** | 仅要求 `to` 相同 | `281` | `34.23%` | 281 笔共享顶层合约目标 |
| **`diff_from_same_to`** | `from` 不同 但 `to` 相同 | `281` | `34.23%` | 281 笔多方并发竞争相同合约目标 |
| **`diff_from_diff_to`** | `from` 不同 且 `to` 不同 | `539` | `65.65%` | 539 笔完全正交的多方交易 |
| **`same_from_diff_to`** | `from` 相同 但 `to` 不同 | `1` | `0.12%` | 仅 1 笔配对存在同 EOA 调用不同目标 |
| **`unknown_or_missing`** | 任一方 `from` 缺失 | `0` | `0.00%` | 全量 821 笔配对均具备完整身份字段 |

### 4.2 Candidate 发起方（`from`）Top 10 排行

| 排名 | 发起方地址 (`candidate_from`) | 出现次数 | 占 Candidate 总量比例 (%) |
| :--- | :--- | :--- | :--- |
| 1 | `0xfe68082a448f17a3d1700957b9f63176cecd334e` | 19 | 2.31% |
| 2 | `0x824abda7e8bfcf47c543761c50bc7bf6756deda9` | 19 | 2.31% |
| 3 | `0xd83e60d273fd0cb3b05c2611db940fecb7b6ca64` | 18 | 2.19% |
| 4 | `0xc27a2b4bd5b374c3cb3c711e17901628824f8258` | 16 | 1.95% |
| 5 | `0xad88609d8bb153ee84acb8265a4445b4fb60f6a1` | 15 | 1.83% |
| 6 | `0xfde88016a65b2371f2c6e4f698a0c79598e46435` | 13 | 1.58% |
| 7 | `0xa056368acf1689fe53b449d6489e4f805e618aa4` | 9 | 1.10% |
| 8 | `0x3285a53c2b68eacae5aa6ee679be9af926600ce1` | 8 | 0.97% |
| 9 | `0x8c068b91ff273ef761b092e5c7872b67a5e7e7a4` | 8 | 0.97% |
| 10 | `0x453e790d0d6787477ed4d41a968c00893dc8360e` | 7 | 0.85% |

### 4.3 Candidate 目标合约（`to`）Top 10 排行

| 排名 | 目标地址 (`candidate_to`) | 出现次数 | 占 Candidate 总量比例 (%) |
| :--- | :--- | :--- | :--- |
| 1 | `0x62fc80823e766e4cc7cce3ca745d6bb39fbcf4ca` | 91 | 11.08% |
| 2 | `0x65050a9b7e5075a2ba5ced7b1b64ee66262c40dc` | 91 | 11.08% |
| 3 | `0x0d9187d447dd0387ad6cd0e04309e5ce4d8ec6f3` | 85 | 10.35% |
| 4 | `0x9689992f5b5c09447f15906d8d11214944488341` | 77 | 9.38% |
| 5 | `0x28df563f52cd1e94c25cecb8947aed5ac091d181` | 30 | 3.65% |
| 6 | `0x28c14d5d39752f65f645681c1e22cb9993f075e5` | 30 | 3.65% |
| 7 | `0x076b36019cfb1604ae452a31fafda70dea87fbb0` | 25 | 3.05% |
| 8 | `0x203bffa697bee74d39d255c1c028e3efa689b5f7` | 25 | 3.05% |
| 9 | `0x399acc46b32145ddda5b1ae6117d7b85f30f710e` | 17 | 2.07% |
| 10 | `0x1521027b665fa38fa4a642991607ad708376dd7b` | 17 | 2.07% |

---

## 5. 判据装配、退化检测与结论

### 5.1 退化检测（Degeneracy Analysis）
- 判据规则：样本量 $n < 30$ 或计算分母为 0 时显式标记 `DEGENERATE`。
- 本次实测总配对数 $n = 821 \ge 30$，分母非零，退化标志为 `False`，不属于退化样本。

### 5.2 变量装配裁决
- **同主体假说裁决**：
  $$\text{same\_from} = 1 / 821 \quad (0.12\%)$$
  $$\text{diff\_from} = 820 / 821 \quad (99.88\%)$$
  数据清晰证明：**否定 Trigger 与 Candidate 为同主体发起的假说**。配对中 99.88% 为不同 EOA 发起。
- **公共路由重合裁决**：
  $$\text{diff\_from\_same\_to} = 281 / 821 \quad (34.23\%)$$
  数据明确证实：34.23% 的配对虽指向同一目标路由合约，但发起方完全不同，表明多个外部主体同时在同一路由上交互，合约目标重合属于公共流动性聚集效应，不能用于推断同一人身份。
- **负向结论接受**：
  本次分析结论为负（即 Candidate 并非 Trigger 的自发同主体关联交易，而是独立的外部参与者或竞争者），此结论直接反映数据事实，不予任何粉饰。

---

## 6. 协调产物与 Primary 职责边界

- 本工作区严格遵循只读离线分析原则，生成以下 3 项协调产物至 `../mev-bot-artifacts/ops/t2/census/T006e_actual/`：
  1. `tx_index.jsonl`：逐笔还原的 1501 条交易记录（含 `hash`, `from`, `to`, `nonce`, `selector`, `block`, `feed_mono_ns`, `provenance`）。
  2. `identity.json`：包含输入哈希、拓扑统计、Top 10 排行、动态判据装配以及 821 笔配对明细。
  3. `receipt_candidates.json`：包含 1501 个排序去重的待查询哈希数组，格式严格符合 Primary 回执采集脚本 `T006e_receipts_probe.py` 的校验断言。
- **Primary 职责**：后续链上真实回执（Receipt）、交易执行状态、实际 Gas 消耗等运行时数据，由 Primary 独占负责通过受控 RPC 环境采集，本离线分析工具不作任何收益率（Profitability）或因果时间判定推断。
