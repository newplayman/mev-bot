# BSC 前向逐块采集器（R14-BSCFWD）设计与使用规范

## 1. 背景与设计目标

### 1.1 背景
在 Binance Smart Chain (BSC) 的免费公共节点实测中，已知：
- 官方 dataseed 节点不支持 `eth_getLogs`。
- 免费公共 RPC 节点普遍不支持 `head-128` 之前的历史状态查询（返回 `missing trie node` 或 HTTP 403）。
- 公共节点 `bsc-rpc.publicnode.com` 支持 WebSocket（`wss://bsc-rpc.publicnode.com`），其实测支持 `newHeads` 与 `newPendingTransactions` 订阅。
- 对于 `eth_getLogs`，按合约地址过滤支持最大 5000 块跨度，但在**不带地址的通配（wildcard）查询**下，跨度只能为 0（即单块 `fromBlock == toBlock`）。

### 1.3 生产实测发现与端点 Topic 限制证据（2026-09-24 实测）
在 2026-09-24 08:2x UTC 对公共端点 `bsc-rpc.publicnode.com` 的生产实测中，发现了关键的节点实现差异：
1. **WS logs 订阅 topic0 上限（静默丢弃）**：
   - 第 2 轮探针使用单一 `eth_subscribe("logs", {"topics": [[7 个 topic0]]})` 发起订阅。在 40 秒观察期内，按 topic 统计收到的日志数量如下：
     - `PancakeV2_Swap`: 1320 条
     - `PancakeV2_Sync`: 1377 条
     - `UniswapV3_Swap`: 252 条
     - `PancakeV3_Swap`: **0 条**
     - `PancakeV4_Swap`: **0 条**
     - `PancakeInfinity_CL_Swap`: **0 条**
     - `Venus_LiquidateBorrow`: **0 条**
   - 现象：列表中的前 3 个 topic0 正常推送大量日志，而后 4 个 topic0 始终为 0。
2. **HTTP 单块 eth_getLogs 交叉验证与签名确认**：
   - 探针同时使用 HTTP 单块 `eth_getLogs`（参数 `topics: [[PancakeV3_Swap, PancakeV4_Swap, PancakeInfinity_CL_Swap]]`）查询同一时段的一个生产区块（`0x75fdcaf`）：
   - HTTP 请求成功返回 **25 条**日志，其中：
     - `0x19b47279`（`PancakeV3_Swap`）：19 条
     - `0x04206ad2`（`PancakeInfinity_CL_Swap`）：4 条
     - `0x40e9cecb`（`PancakeV4_Swap`）：2 条
   - **结论**：
     - `bsc-rpc.publicnode.com` 端点的 WS logs 订阅**只对 topic0 OR 列表的前 3 个生效，静默丢弃第 4 个及以后的 topic0**。
     - HTTP 端点则支持 3 个以上的 OR 列表查询。
      - 实网返回的 4 条日志彻底确认了 `PancakeInfinity_CL_Swap` 签名的有效性（signature_source 已更新为 `"live_probe_2026-09-24: http getLogs block 0x75fdcaf, 4 logs"`）。
3. **第 3 轮生产实测发现：单条 WS 连接仅首个 `logs` 订阅生效（2026-09-24 实测）**：
   - 第 3 轮探针在同一条 WS 连接上发起 3 个独立的 `logs` 订阅（分组为 3/3/1）：
     - 40 秒观察期内 `per_topic_counts`：第 1 组的 `PancakeV2_Swap` (1363)、`PancakeV2_Sync` (1387)、`UniswapV3_Swap` (487) 正常推送；第 2 组与第 3 组所有 topic 计数全部为 **0**。
     - `ws_vs_http_block_check`（块 `123732835`）：第 1 组三个 topic 的 WS 与 HTTP 条数完全相等（10 vs 10、11 vs 11、4 vs 4，diff 均为 0）；第 2 组 `PancakeV3_Swap`（ws 0 vs http 11，diff=+11）、`PancakeV4_Swap`（ws 0 vs http 1，diff=+1）、`PancakeInfinity_CL_Swap`（ws 0 vs http 5，diff=+5），`Venus_LiquidateBorrow`（0 vs 0）；探针判定 `status=FAIL`（交叉核验判定逻辑生效）。
   - **实测结论**：`bsc-rpc.publicnode.com` 端点在**每条 WebSocket 连接上只有第一个 `logs` 订阅实际生效并推送事件**（后续 `logs` 订阅虽然返回了合法的 `subscription_id` RPC 确认，但服务端静默不推送任何日志）。同时，由于无地址过滤的 `eth_getLogs` 只能单块查询，若用 HTTP 轮询替代，按出块间隔约 0.45 秒计算需 $\approx 2.2\text{ 次/秒}$，远超 $0.2\text{ 次/秒}$ 的端点限速。

4. **第 4 轮生产实测与决定性实验结论（2026-09-24 实测）**：
   - **单连接单 topic 决定性实验**：新开一条独立 WS 连接、只订阅单个 topic：`PancakeV3_Swap`（`0x19b47279…`）订阅确认成功但 20 秒推送 **0 条**；`PancakeInfinity_CL_Swap`（`0x04206ad2…`）同样 **0 条**；对照 `PancakeV2_Swap` 10 秒推送 **370 条**。
   - **第 4 轮双模式（单连接多订阅 / 每组独立连接）实测**：两种模式的 `ws_vs_http_block_check` 均判定 **FAIL**：`PancakeV2_Swap`/`PancakeV2_Sync`/`UniswapV3_Swap` 差值均为 0；但 `PancakeV3_Swap` 差值为 $-10/-11$、`PancakeV4_Swap` 为 $-1$、`PancakeInfinity_CL_Swap` 为 $-2/-8$。
   - **HTTP 单块对照**：同一区块（如块 `123758295`）用 HTTP 单块 `eth_getLogs` 能稳定查到：`PancakeV3_Swap` 11 条、`PancakeInfinity_CL_Swap` 8 条、`PancakeV4_Swap` 1 条。
   - **最终结论**：`bsc-rpc.publicnode.com` 端点的 WS 服务**根本不推送 `PancakeV3_Swap` / `PancakeInfinity_CL_Swap` / `PancakeV4_Swap` 等事件**（与连接数或订阅组合无关）。而 HTTP 地址过滤 `eth_getLogs` 支持最大跨度 **5,000 块**（`reports/BSC_ENDPOINT_CAPABILITY.json`），无地址（通配）仅支持单块。

针对上述决定性结论，**第 5 轮（R5）正式切换为「混合采集架构（WS + HTTP 地址白名单轮询）」**：WS 负责能正常推送的事件，HTTP 地址白名单轮询负责 WS 不推送的事件。

### 1.4 第 5 轮（R5）混合采集架构设计
1. **事件分类（配置化，支持 `--ws-events` 与 `--http-events` 覆盖）**：
   - **WS 类（默认）**：`PancakeV2_Swap`、`PancakeV2_Sync`、`UniswapV3_Swap`（仅需 1 条 WS 连接、1 个 `logs` 订阅，$\le 3$ 个 topic0，配合 `newHeads` 订阅）。
   - **HTTP 类（默认）**：`PancakeV3_Swap`、`PancakeV4_Swap`、`PancakeInfinity_CL_Swap`、`Venus_LiquidateBorrow`。
2. **HTTP 类地址白名单轮询（`poll_http_events`）**：
   - 每 `--http-poll-sec`（默认 60）秒对块区间 `[上次已采到的块 + 1, 当前最新头 - --confirmations(默认 3)]` 执行 `eth_getLogs`。
   - `topics` 参数为 HTTP 类 `topic0` OR 列表，`address` 参数为当前白名单地址列表。
   - **分批与分段限制**：
     - 地址列表按 `--http-address-batch`（默认 200）分批查询；
     - 区块跨度上限为 5,000 块，若待轮询区间超过 5,000 块则自动按 $\le 5,000$ 块分段请求。
   - **共享限速器**：所有 HTTP 请求（包括 HTTP 轮询、动态地址发现、WS 短缺口补齐）共享同一个 `ForwardRpcClient` 限速器，总速率严格限制在 $\le 0.2\text{ 次/秒/端点}$（最小请求间隔 $\ge 5.0\text{s}$）。
3. **双源地址白名单机制（`WhitelistManager`）**：
   - **(a) 静态配置（单例/核心合约地址）**：从 `config/bsc_http_whitelist.toml`（或 `config/bsc-radar.toml`）读取（如 Infinity `CLPoolManager`、PancakeSwap V4 `PoolManager`、Venus `Comptroller`/vTokens、重点 V3 池地址）。**严禁在代码中写死任何合约地址**，由主审核验后填入配置文件。若某事件配置为空且尚未动态发现任何地址，则将该事件标记为 `WHITELIST_EMPTY` 并递增计数。
   - **(b) 动态单块通配发现（`discover_addresses`）**：每 `--discover-every-sec`（默认 600）秒对最新确认块（`head - confirmations`）发起一次单块通配 `eth_getLogs`（不带 `address` 过滤，仅含 HTTP 类 `topic0`），将出现的新合约/池地址自动加入白名单，并原子持久化到 `data/bsc_forward/http_whitelist.json`（记录 `first_seen_block`、`seen_count` 及所属事件名）。
4. **来源标注与 Manifest 记录**：
   - HTTP 轮询落盘的日志记录均显式携带 `"source": "http_whitelist"`（WS 实时日志为 `"source": "ws"`，WS 缺口补齐为 `"source": "http_backfill"`）。
   - `manifest.json` 顶层与各封存段记录均显式写入 `event_classification`（区分 `ws_events` 与 `http_events`）及 `event_sources` 映射。
   - 离线分析器（`tools/bsc_forward_analyze.py`）对 HTTP 类段及事件显式标注 `source="http_whitelist"`。

---

## 2. 覆盖语义与状态机

### 2.1 WS 类块覆盖状态定义
- **`COVERED_WS`**：一个块只有在其 header 已收到，且 WS 连接及日志订阅在从该块之前到之后均连续有效、未断开、未重建时，才判定为 `COVERED_WS`。
- **`GAP`**：任何因 WS 连接断线、订阅断开、连接重建或 header 块号跳变导致的未覆盖块，均显式标记为 `GAP`。
- **`COVERED_HTTP_BACKFILL`**：短缺口（$\le 200$ 块）成功通过 HTTP 单块 `eth_getLogs` 补齐后，状态转换为 `COVERED_HTTP_BACKFILL`。

### 2.2 HTTP 类覆盖记账与白名单召回率（`whitelist_recall`）
1. **独立覆盖记账（`http_coverage`）**：
   - HTTP 类事件的覆盖区间单独记账，在 `reports/BSC_FORWARD_CAPTURE_STATUS.json` 的 `http_coverage` 字段中记录：
     - `http_covered_intervals`：已完成轮询的 `[start_block, end_block]` 归并区间列表及总块数 `http_covered_blocks_total`；
     - `last_polled_block` 与 `http_lag_sec`（相对于最新区块头的滞后秒数）；
     - `whitelist_size`（当前白名单总地址数与各事件地址数）；
     - `poll_history`（最近每次轮询的块区间、返回日志条数、分批请求数）；
     - `whitelist_empty_counts`（因白名单为空跳过轮询的事件计数）。
2. **覆盖边界声明**：
   - 状态文件的 `http_coverage.scope_notice` 明确固定声明：**`"HTTP 类仅覆盖白名单地址，白名单外的池不在覆盖内"`**。
3. **白名单召回率度量（`whitelist_recall`）与退化保护（反造假铁律三）**：
   - 每次执行动态发现（`discover_addresses`）时，将该单块的通配查询结果（`wildcard_count`）与白名单地址过滤在同一块的结果（`whitelist_matched_count`）进行对比：
     $$\text{whitelist\_recall} = \frac{\text{whitelist\_matched\_count}}{\text{wildcard\_count}}$$
   - 当该块通配日志条数 `wildcard_count == 0`（分母为 0）时，显式判定 `status = "DEGENERATE"`，`whitelist_recall = null`，绝不混入有效召回率均值统计。

### 2.3 链重组（REORG）处理
- 若 WS 或补齐日志中包含 `removed: true`，在落盘段记录中**原样保留 `removed: true`**。
- 若接收到与先前相同高度（`number`）但不同区块哈希（`hash`）的 header，记录为 `REORG` 事件，递增 `reorg_count` 并将详情记录在状态心跳中。

---

## 3. 请求速率与资源消耗估算

### 3.1 预估 HTTP 请求速率公式
在混合采集架构下，常态 HTTP 请求由周期性白名单轮询与周期性单块动态发现组成：

$$\text{HTTP Request Rate} = \frac{\lceil |\text{Whitelist}| / B_{\text{addr}} \rceil}{\Delta t_{\text{poll}}} + \frac{1}{\Delta t_{\text{discover}}} + R_{\text{backfill}}$$

- 默认参数下（$\Delta t_{\text{poll}} = 60\text{s}$，$B_{\text{addr}} = 200$，$\Delta t_{\text{discover}} = 600\text{s}$）：
  - 若白名单地址数 $\le 200$，每 60 秒产生 1 次轮询请求（$\approx 0.0167\text{ 次/秒}$），每 600 秒产生 1 次动态发现请求（$\approx 0.0017\text{ 次/秒}$），常态总速率仅 $\approx 0.018\text{ 次/秒}$，远低于 $0.2\text{ 次/秒/端点}$ 的硬上限，留有充足余量供短缺口补齐共享。
- **速率硬约束**：`ForwardRpcClient` 限速器保证单个端点的所有 HTTP 请求间隔 $\ge 5.0\text{s}$（$\le 0.2\text{ 次/秒/端点}$）。

---

## 4. 存储架构与安全保护

### 4.1 按小时滚动段文件、封存与版本兼容
- 存储路径：`data/bsc_forward/segments/segment_YYYYMMDD_HH_seqNNNN.jsonl.gz`
- 跨小时触发滚动：关闭上一小时的 gzip 句柄，将文件重命名为 `.sealed`，计算 sha256 并写入清单 `data/bsc_forward/manifest.json`。
- 清单 `manifest.json` 显式记录 `event_classification`、`event_sources`、`topic_set_sha256`、`subscription_groups` 与订阅 topic 列表。

### 4.2 磁盘安全阀（Disk Guard）
- 阈值参数：`--min-free-gb`（默认 20.0 GB）。当剩余空间不足时立即封存当前段并置状态为 `DISK_GUARD_TRIPPED`，绝不删除已有数据。

### 4.3 状态心跳文件
- 文件位置：`reports/BSC_FORWARD_CAPTURE_STATUS.json`（每 60 秒原子替换更新），包含 WS 覆盖率统计与 `http_coverage` 独立账本。

---

## 5. 命令行使用规范

### 5.1 混合前向采集模式（--run）
```bash
PYTHONPATH=/home/d3/r14/pydeps python3 tools/bsc_forward_capture.py \
  --run \
  --http-poll-sec 60 \
  --confirmations 3 \
  --http-address-batch 200 \
  --discover-every-sec 600 \
  --whitelist-config config/bsc_http_whitelist.toml \
  --whitelist-file data/bsc_forward/http_whitelist.json \
  --max-backfill-blocks 200 \
  --min-free-gb 20.0
```

### 5.2 能力探针模式（--probe）
```bash
PYTHONPATH=/home/d3/r14/pydeps python3 tools/bsc_forward_capture.py \
  --probe \
  --probe-duration 40 \
  --max-topics-per-sub 3 \
  --max-ws-connections 4 \
  --probe-mode both
```

### 5.3 离线日志分析模式
```bash
PYTHONPATH=/home/d3/r14/pydeps python3 tools/bsc_forward_analyze.py --data-dir data/bsc_forward
```

### 5.4 单元测试（零网络）
```bash
ATS_TEST_MODE=1 PYTHONPATH=/home/d3/r14/pydeps python3 -m unittest discover -s tools -p "test_*.py"
```

---

## 6. systemd --user 运维单元配置草案

> **注意**：本单元文件仅作为草案记录于文档中，**不进行实际安装**。

文件位置建议：`~/.config/systemd/user/bsc-forward-capture.service`

```ini
[Unit]
Description=BSC Forward Block and Log Capture Daemon (R14-BSCFWD)
After=network.target

[Service]
Type=simple
WorkingDirectory=/home/d3/r14/bscfwd/repo
Environment="PYTHONPATH=/home/d3/r14/pydeps"
Environment="PYTHONUNBUFFERED=1"
ExecStart=/usr/bin/python3 tools/bsc_forward_capture.py --run --max-backfill-blocks 200 --min-free-gb 20.0
Restart=always
RestartSec=10s
KillMode=process
TimeoutStopSec=30s

# 资源保护与沙箱
LimitNOFILE=65536
StandardOutput=journal
StandardError=journal

[Install]
WantedBy=default.target
```

运维管理命令参考（供日后部署参考）：
```bash
# 重载 user unit 并启用启动
systemctl --user daemon-reload
systemctl --user enable --now bsc-forward-capture.service

# 查看实时采集日志与状态
systemctl --user status bsc-forward-capture.service
journalctl --user -u bsc-forward-capture.service -f
```
