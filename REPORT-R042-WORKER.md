# R042 块内位置分解与时序归因报告

- **执行角色**：三级执行器（liq/r042-block-position）
- **状态**：[DONE]
- **截止时间**：2026-10-10T14:30:50.595685+00:00
- **基准日历事实**：2026-10-10 为周六（非交易日），“美股开盘”假设作废，不预设任何外部因果结论。
- **可复现脚本**：[`tools/r042_block_position.py`](file:///Volumes/My%20Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-r042-block-position/tools/r042_block_position.py)
- **单元与回归测试**：[`tests/test_r042_block_position.py`](file:///Volumes/My%20Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-r042-block-position/tests/test_r042_block_position.py)
- **外置盘大文件交付目录**：`/Volumes/My Passport/Local-Migrations/onchain-research-data/20261010/R042/`
  - `per_nonce_32.json` / `per_nonce_32.csv`（逐笔 32 行全量明细）
  - `preceding_txs_details.json` / `preceding_txs_details.csv`（94 笔领先交易全量明细）
  - `summary.json`（统计与时钟、分位、退化汇总）
  - `input_sha256.json`（输入文件 SHA256 审计清单）
  - `rpc_cache/`（`preceding_receipts.json`, `blocks_quadruple.json`）
- **Repo 证据索引**：[`ops/t2/liq/T001/R042-EVIDENCE/r042-summary-index.json`](file:///Volumes/My%20Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-r042-block-position/ops/t2/liq/T001/R042-EVIDENCE/r042-summary-index.json)

---

## 1. 逐笔样本集概况与两轮统计对比

样本覆盖全部 32 笔实测交易：
- **R038**：nonce 224..235，共 12 笔。
- **R041**：nonce 236..255，共 20 笔。
- **全部 32 笔均落入 N+1 块**（`delta_blocks = 1`，0 笔同块 N，0 笔跨 2 块及以上）。

### 两轮核心指标对比

| 指标项 | R038 (n=12) | R041 (n=20) | 全量 (n=32) | 差值 / 变化说明 |
| :--- | :--- | :--- | :--- | :--- |
| **内部引擎延迟 feed_to_send (p50)** | 28.162 ms | 0.697 ms | - | **减少 27.465 ms**（Rust sidecar 显著降低解码延迟） |
| **内部引擎延迟 feed_to_send (p90)** | 43.107 ms | 1.075 ms | - | **减少 42.032 ms** |
| **N 块平均总交易数（含系统）** | 5.333 | 5.400 | 5.375 | +0.067 |
| **N+1 块平均总交易数（含系统）** | 4.000 | 6.200 | 5.375 | +2.200 |
| **我方在 N+1 块交易索引 (mean)** | 2.417 (idx 1..7) | 3.250 (idx 1..7) | 2.938 | **+0.833**（后移不足 1 位） |
| **领先交易中同池命中数** | 0 / 12 | 1 / 20 (nonce 255) | 1 / 32 | 同池竞争极度稀疏 (3.1%) |
| **领先交易重复 sender 候选 bot** | 0 个 | 4 个地址 (共 9 次) | 4 个地址 | 重复地址仅标记候选，不预设结论 |
| **DEGENERATE 退化块数 (总tx < 5)** | 8 / 12 (66.7%) | 4 / 20 (20.0%) | 12 / 32 (37.5%) | 分母过小，已依规排除出无偏裁决 |

---

## 2. N+1 块内领先交易（Preceding Txs）分解

共分解 94 笔我方交易前的链上交易（每笔明细详见外置盘 `preceding_txs_details.json` 与 `.csv`）：

1. **idx 0 系统交易**：
   - 32 个 N+1 块中，**全部 32 笔 idx 0 均为系统合约交易**（`from = to = 0x00000000000000000000000000000000000a4b05`，`selector = 0x6bf6a42d`）。
   - 依规单列，不归为外部用户或 bot 竞争者。
2. **同池交易判定**：
   - 判据：严格基于 V4 manager + poolId 或 V3 pool 合约地址与 trigger swap 日志匹配，仅地址/selector 相同不计为同池。
   - 结果：94 笔中**仅 1 笔**与 trigger 同池（nonce 255，N+1 块 idx 2，hash `0x3e018813554c55d2534a35cc4aa6aeaa98ec4fb3054e91eac1f1279723a966ec`，池 `0x69bfaf19c9f377bb306a89aed9f6b07e2c1a8d9a`）。
   - 其余 93 笔均为系统交易或跨池交易。
3. **重复 Sender 分类**：
   - 排除系统合约后，出现频次大于 1 的 sender 共 4 个（`0x0312...4980`: 3次，`0xc89e...1081`: 2次，`0x8319...4957`: 2次，`0x06e6...f1f6`: 2次）。
   - 依规全部标记为 `CANDIDATE_BOT_REPEATED_SENDER`，不直接认定为 bot。
4. **归一化位置分布**：
   - **含系统交易** (全量 n=32)：p50 = 0.5000, p90 = 0.7978。
   - **排除系统交易且排除 DEGENERATE 块** (有效 n=20，剔除 12 笔分母 < 5)：p50 = 0.3667, p90 = 0.7550。

---

## 3. 时钟映射与整秒区块时间戳量化

1. **时钟映射差与 NTP 不确定性**：
   - 以 `SEND_START.send_start_mono_ns` 与 `send_start_utc` 成对映射。
   - 双线路 `send_start_utc` 微秒测量差均值：**394.06 μs**（由于 Python 异步协程先后发起系统调用造成）。
   - 异步日志写入延迟 `eira_journal_async_lag_ms` 均值约 12 ms，证明**不可使用异步 `journal.timestamp_utc` 充当真实发送时刻**。
   - 系统级 UTC/NTP 未知误差：标定为 `SYSTEM_NTP_UNKNOWN_UNCERTAINTY_ESTIMATED_0_5_MS`。
2. **Feed Recv UTC 恢复与区块整秒量化**：
   - 基于 `trigger_recv_mono_ns` 严格线性恢复 feed recv UTC。
   - **区块时间戳精度事实**：RH 链上的区块 header `timestamp` 均为整秒 Unix epoch（如 `1791626790`）。
   - **四块时间戳原值及差值**（N-1, N, N+1, N+2）：
     - 32 笔中，相邻块时间戳差为 0 秒的比例：
       - $N - (N-1)$ 为 0 秒：30 / 32 (93.75%)
       - $(N+1) - N$ 为 0 秒：29 / 32 (90.62%)
       - $(N+2) - (N+1)$ 为 0 秒：27 / 32 (84.38%)
     - **判据结论**：区块整秒时间戳差可能为 0，仅代表排序器在同一秒钟内产出了连续区块，**无法由整秒时间戳反推毫秒级真实出块与传播时序**。真实毫秒出块间隔与传播延迟明确标为 `UNKNOWN`，严禁伪报毫秒。

---

## 4. 双路广播与 CANONICAL_WINNER 语义核查

1. **代码语义核查**：
   - runner 代码逻辑核查表明：`CANONICAL_WINNER` 仅在轮询 RPC 成功检索到首个交易 Receipt 时记录（用于解锁 nonce 和核算 gas 消耗）。
   - **无法证明线路**：同一已签 hash 通过 BlockRazor 和 Eira 双路广播，首个发现 receipt 仅反映节点同步或 RPC 响应，不能证明是哪条链路被排序器收录。因此路线归因标记为 `UNKNOWN`。
2. **分路由 ACK 往返时延（Adapter 端）**：
   - **BlockRazor US**：
     - R038 (n=12, 0 缺失)：p50 = 4.057 ms, p90 = 4.359 ms
     - R041 (n=20, 0 缺失)：p50 = 4.177 ms, p90 = 4.656 ms
     - 全量 (n=32, 0 缺失)：p50 = 4.164 ms, p90 = 4.604 ms
   - **Eira AZ3**：
     - R038 (n=11, 1 缺失)：p50 = 69.137 ms, p90 = 73.666 ms
     - R041 (n=20, 0 缺失)：p50 = 62.814 ms, p90 = 76.252 ms
     - 全量 (n=31, 1 缺失)：p50 = 62.901 ms, p90 = 73.666 ms
   - **反造假结论**：BlockRazor 的 adapter ACK 时延显著低于 Eira（差值约 58 ms），但由于 ACK 仅代表 adapter 接收，**不能由 BR ACK 更快推出 BR 先被排序器收录**。

---

## 5. 链路时序分解与可辨识性矩阵

| 链路环节 | 可辨识值 / 区间 | 状态 | 原因与边界 |
| :--- | :--- | :--- | :--- |
| **Feed 链上传播延迟** | [0, 1.0) 秒量化区间 | **UNKNOWN** | 区块仅整数秒，排序器具体广播时刻缺失 |
| **Feed 解码与决策延迟** | R038: 28.162 ms; R041: 0.697 ms | **KNOWN** | 内部单调时钟精确测量（$\Delta = -27.465$ ms） |
| **Adapter ACK 延迟** | BR: 4.164 ms; Eira: 62.901 ms | **KNOWN** | 本地单调时钟端到端往返测量 |
| **排序器真实收录时刻** | 无法折算 | **UNKNOWN** | 无排序器内部私有 ingress timestamp header |
| **出块节奏实测间隔** | 0 秒 或 1 秒量化 | **UNKNOWN** | 链上整秒离散，缺乏节点 p2p 毫秒到达采样 |

### 数据所能支持 vs 不能支持的推论

- **能支持的事实**：
  1. R041 Rust feed sidecar 成功将本地内部延迟从 28.16 ms 降至 0.70 ms。
  2. 32 笔样本全部落入 N+1 块，同池竞争在领先交易中近乎不存在（仅 1 笔）。
  3. R041 的 N+1 块平均总交易数（6.2 笔）比 R038（4.0 笔）略多，导致我方在 N+1 块的绝对索引有小幅后移（从 2.42 到 3.25）。
- **不能支持的假说**：
  1. 不能归因于美股开盘（日期为周六）。
  2. 不能声称测出毫秒级出块时钟或 feed 传播延迟。
  3. 不能认定 BlockRazor 或 Eira 赢得了排序器入口。

### 最小补测需求（非推荐产品/新连接）
若后续需精确区分线路与毫秒出块：
1. **多探针单向时钟差标定**：需在机房网卡级配置 PTP/硬件时间戳；
2. **排序器直接反馈探针**：需具有带收录纳秒时间戳的私有 RPC 响应字段，否则任何公网 RPC 均只能标记为 UNKNOWN。

---

## 6. 证据文件与审计 SHA256 清单

### 输入证据 SHA256
- `journal-r038-live.jsonl`: `29e445519b06bb0988e742292531ff5df01258e2a3a782ee4edbc6c6d446cc42`
- `results-r038.json`: `c1e00eff4d20199d16e8ec3ef57b23688a144813a77b93e848c9d6a87b88008b`
- `canonical-evidence.json (R038)`: `872a6ed75d70f3f899d35202da450402f740f99890fae3711d553030fa817030`
- `journal-r041-live.jsonl`: `fb9672ee4873d982af3832fddaafba0a423cee8006f68136cbd8115e48717c0c`
- `results-r041.json`: `94e77b317e90f399a0383bbfd76f8389a5d8433fa68ef8e2ca121dd265466ee1`
- `canonical-evidence.json (R041)`: `27751e1af29d12c3b5dea140a6c13eaffc16593410f0e5fe4d85603488134656`

### 交付物状态
- [x] `tools/r042_block_position.py` (可完全重算)
- [x] `tests/test_r042_block_position.py` (5项单测全部通过)
- [x] `ops/t2/liq/T001/R042-EVIDENCE/r042-summary-index.json`
- [x] 外置盘 32 笔全量 JSON/CSV 与 94 笔领先交易明细
- [x] `REPORT-R042-WORKER.md` (完整交付事实与证据，不宣布最终裁决)
