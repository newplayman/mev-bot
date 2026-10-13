[REJECT-1] 首轮未验通过：压缩帧未解码、付费触发AND错误及排除其他provider结论不足。下文仅保留原交付历史，不作通过证据。二级反例与接续见REPORT-G1-STREAM-SOURCE-DIAG-R1-ACCEPT.md；第二质量轮high89092在跑。

# G1 预言机 Flashblock 流来源诊断与实证方案报告

- **G1⑤ 资格裁决**：**FAIL（流来源）/ UNKNOWN（真实样本）**。坚决不把官方文档当生产流来源 PASS。
- **生产 observer 现状**：源码 blob `c15806a9...` / SHA256 `c32e25e4...`，第 1095 行硬编码 `feed_logs_enabled = False`；第 1693–1700 行仅以 HTTP RPC `eth_getLogs` 单块轮询，完全缺失 Flashblock 流接入与 transmit 证据。
- **health_tick 链头差定位**：`ops/c2/bin/health_tick.sh` 第 36–38 行 `lag = head - last_processed_block`，阈值 `lag >= 150`（300s）或 `age >= 600s` 报 WARN；代码已证，无 SSH 免扰生产。

### 1. 官方公开免费端点实测矩阵（本机纯只读单连接 ≤60s，零 token/零 key2/RSS 38.7MB）
| 端点 URL | 角色定义 | 实测状态 / HTTP 码 | 15s 接收 / 帧数 | Raw 证据 SHA256 |
|---|---|---|---|---|
| `wss://mainnet.flashblocks.base.org/ws` | Node Operator 原始基础设施流 | 握手成功 (PASS) | 333,856 B / 83 帧 | `063e9bc4d3dd5a0112bcb9b805507ff6cc88c531bf32dcf2007fcbb66fd1d9a9` |
| `wss://sepolia.flashblocks.base.org/ws` | Node Operator 原始测试网流 | 握手成功 (PASS) | 136,159 B / 83 帧 | `3792cf128ac9dc6696c06c6f084ef517b7063b6bc69456b6fd8a63f3d903ac69` |
| `wss://mainnet.base.org` | 官方公共 RPC（无 WS） | 握手被拒 (HTTP 405) | 0 B / 0 帧 | `62e49561202355aab75ec2d4f57f817ad345550c82da1c127c47cf61e2f4b470` |
| `wss://sepolia.base.org` | 官方公共测试网 RPC | 握手被拒 (HTTP 405) | 0 B / 0 帧 | `62e49561202355aab75ec2d4f57f817ad345550c82da1c127c47cf61e2f4b470` |

### 2. Payload 字段与识别缺口（txhash / block / flashblockindex / timestamp / transmit）
- **官方原始流（Node Operator）**：带 `index` (flashblockindex)、`base.block_number`、`base.timestamp`；但 `diff.transactions` 为 raw RLP hex（无 txhash 字段）；**无 receipts / logs**（官方最新 schema 已移除 `metadata.receipts`），无法直接过滤识别 Chainlink transmit，需应用层本地全重跑 EVM，不可直接作为 observer 来源。
- **应用级流（第三方 Provider，如 pendingLogs / newFlashblockTransactions）**：
  - `pendingLogs`：带 `transactionHash`、`blockNumber`、`blockTimestamp`、`topics`、`data`；可识别 transmit 事件；**但无 `flashblock_index`**，且为 pending 态，存在 sequencer reorg 缺口（依赖 `removed: true`）。
  - `newFlashblocks`：有 `index` 与 `block_number`，但无 logs；若要关联 transmit，必须在本地用 txhash 对照。

### 3. 最小用户开户 / Provider 硬 Cap 前提方案（不开账户付款、不用现有密钥）
- **前提要求**：官方无免费应用级 WS。必须由用户本人在 Alchemy 注册独立项目（非默认全项目共享）。
- **硬 Cap 设置**：控制台 Billing Settings 必须设置 **Usage Limit 硬上限 = $18/月**（预留 $2 税费/汇率防超 $20），并设 `$10/$15` 告警；用户出具保存生效截图。本地 monthly ledger 独立记账，累计达 $18 立即 fail-closed 拒发请求；仅在免费端点报错且有 HF<1.03 仓位时作为备份接入。

### 4. G1 真实实证采样方式（免 SSH / 不扰生产）
- **采样方案**：本地独立部署 Shadow 探针，通过已核验 provider WS 订阅 Chainlink feed 的 `pendingLogs`，记录 `{recv_utc, tx_hash, block, topics, data}`；待该 block canonical 封块后（约 2s），调规范 RPC 比对规范块中的 receipt 与执行提前量 Δt。
- **G1 判定闭环**：未录制到真实 transmit 与规范块对齐样本前，G1⑤ 维持 UNKNOWN，录得并证明提前量与一致性后方可转 PASS。
