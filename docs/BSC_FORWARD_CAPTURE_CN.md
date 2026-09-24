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

针对第 3 轮实测结论，第 4 轮（R4）实施**多连接独立日志订阅架构（Multi-Connection Logs Subscription）**：每个 `logs` 订阅组各自建立一条独立的 WebSocket 连接（每条连接仅挂载 1 个 `logs` 订阅），从根本上绕过单连接仅首个 `logs` 订阅生效的限制。

### 1.4 核心设计原则
1. **零签名、零广播、零发交易**：纯只读监听。
2. **纯上链数据**：仅采集已开采的块头与已确认日志，不订阅 pending 交易（减少带宽与干扰）。
3. **每组独立 WS 连接（One WS Connection per Logs Group）与 `newHeads` 分配策略**：
   - 采集器根据 `--max-topics-per-sub`（默认 3）将 7 个 topic 拆分为 3 个订阅组（3/3/1），并为每个日志订阅组建立一条独立的 WS 连接（共 3 条连接：连接 0、连接 1、连接 2）。
   - 新增参数 `--max-ws-connections`（默认 4）：若分组所需的连接数超出该上限，程序立即报错退出，防止并发连接过多触发服务端 IP 封禁。
   - **`newHeads` 订阅策略选择及理由**：选择**仅由连接 0（`conn_0`）额外负责订阅 `newHeads`**，而连接 1..N-1 仅订阅各自的单个 `logs` 组。
     - **理由**：(a) 避免 N 条连接重复推送完全相同的块头，节省约 $(N-1)/N$ 的块头带宽与 JSON 解析开销；(b) 消除多连接间 `newHeads` 到达微秒级时序差（race condition）导致的同一区块重复触发状态机跃迁问题；(c) 以连接 0 作为唯一区块时钟源（authoritative block clock），在收到每个 `newHeads` 时由线程安全的状态机统一校验所有连接 `[0 .. N-1]` 是否全部处于连续已连接且无重连挂起的状态，若任一非 0 连接断开，状态机同样立即将受影响区块降级为 `GAP` 并标明 `conn_{k}`，兼顾了时序唯一性与全连接完整性约束。
4. **全块头字段保留**：header 记录完整保留 WS `newHeads` 原始帧的全部字段（包括 `number`, `hash`, `parentHash`, `timestamp`, `miner`, `gasUsed`, `gasLimit`, `baseFeePerGas`, `extraData` 等），供后续出块方与 builder 归因。
5. **短缺口 HTTP 逐块补齐**：仅针对前向采集过程中因短时断线产生的短缺口（$\le 200$ 块）使用 HTTP 单块通配 `eth_getLogs` 逐块补齐；默认单次请求查询全部 7 个 topic（支持 `--http-topics-per-request` 分批）；**严禁回采历史区块**。
6. **零外部网络库依赖**：仅使用 Python 标准库（`ssl`, `socket`, `select`, `threading`, `gzip`, `json` 等）与 `pycryptodome`。严禁引入 `websockets`, `aiohttp`, `zstandard`, `requests`。

---

## 2. 覆盖语义与状态机

### 2.1 块覆盖状态定义
系统维护严格的块级覆盖语义：
- **`COVERED_WS`**：一个块只有在其 header 已收到，且**所有 WS 连接（`conn_0 .. conn_{N-1}`）及所有日志订阅在从该块之前到之后均连续有效、未断开、未重建**时，才判定为 `COVERED_WS`。
- **`GAP`**：任何因任一 WS 连接断线、任一订阅失败/断开、连接重建或 header 块号跳变导致的未覆盖块，均显式标记为 `GAP`，并记录缺口区间 `[start_block, end_block, reason]`。`reason` 必须明确指明连接编号（例如 `conn_1_...`）或订阅编号。
- **`COVERED_HTTP_BACKFILL`**：短缺口成功通过 HTTP 单块通配 `eth_getLogs` 补齐日志后，状态转换为 `COVERED_HTTP_BACKFILL`。

### 2.2 缺口判定与多连接连续性规则
1. **单连接独立重连退避与全连接完整性约束**：
   - 采集器为每条连接启动独立工作线程，维护独立的指数退避重连机制（1s $\to$ 2s $\to$ 4s $\dots$ 最大 60s）与重连计数 `connection_reconnect_counts`。
   - 若任一连接 `k` 断开（例如 `conn_1` 断开）：在断开前刚收到的最新块（因无法保证 `conn_1` 负责的订阅组在该块尾部的日志已全部送达）立即从 `COVERED_WS` 降级为 `GAP`，原因记录为 `conn_{k}_{reason}_post_head`（例如 `conn_1_socket_eof_post_head`）。
   - 在连接 `k` 重新连接并完成首个过渡块之前，连接 0 新收到的所有区块一律标记为 `GAP`，原因标记明确列出所有未就绪的连接编号（例如 `connection_disconnect:conn_1_inactive` 或 `connection_reconnect_transition:conn_1_pending`）。
   - 只有在全部 `total_connections` 条连接均处于活跃状态且度过重连过渡块后，后续区块才恢复为 `COVERED_WS`。
2. **块号跳变**：
   - 在 WS 保持连接但收到的连续两个 header 块号出现跳跃（`current > last + 1`）时，中间跳过的块区间 `[last + 1, current - 1]` 记录为缺口，原因标记为 `block_number_jump`。
3. **补齐门槛**：
   - 缺口长度 $\le \text{max\_backfill\_blocks}$（默认 200 块）且缺口起点距离当前最新头 $\le \text{max\_backfill\_blocks}$ 时，启动单块 HTTP `eth_getLogs` 逐块补齐。
   - 补齐请求经 `ForwardRpcClient` 限速，严格遵守 $\le 0.2\text{ 次/秒/端点}$（请求间隔 $\ge 5.0\text{s}$）。
   - 缺口 $> 200$ 块或补齐失败的块，**永久保持 `GAP`**，绝对不静默丢弃，也绝对不伪造为已覆盖。

### 2.3 链重组（REORG）处理
- 若 WS 或补齐日志中包含 `removed: true`，在落盘段记录中**原样保留 `removed: true`**。
- 若接收到与先前相同高度（`number`）但不同区块哈希（`hash`）的 header，记录为 `REORG` 事件，递增 `reorg_count` 并将详情记录在状态心跳中。

---

## 3. 请求速率与资源消耗估算

### 3.1 预估 HTTP 请求速率公式
采集器设计遵循"以 WS 为主源、HTTP 仅作短缺口兜底"的架构：

$$\text{HTTP Request Rate} = \frac{0\text{ requests}}{\text{block}} + \sum_{\text{gap} \in \text{ShortGaps}} \frac{\text{len}(\text{gap})}{\Delta t_{\text{backfill}}}$$

- **常态运行**：WS 连接连续稳定时，**每块产生 0 个 HTTP 请求**。
- **缺口补齐**：当发生短时断线并产生长度为 $G$（$G \le 200$）的短缺口时，启动 $G$ 次单块 `eth_getLogs` HTTP 请求。
- **速率硬约束**：限速器保证单个端点的 HTTP 请求间隔 $\ge 5.0\text{s}$，即实测速率严格限制在 $\le 0.2\text{ 次/秒/端点}$。
- *注：公式不写死 BSC 出块时间。*

### 3.2 磁盘占用估算公式
采集数据以 gzip 压缩的 JSONL 格式存储在 `data/bsc_forward/segments/`：

$$\text{Daily Disk Usage (Bytes)} = N_{\text{blocks/day}} \times \left( \text{Bytes}_{\text{header}} + L_{\text{block}} \times \text{Bytes}_{\text{log}} \right) \times (1 - C_{\text{gzip}})$$

其中参数含义：
- $N_{\text{blocks/day}}$：每日产出区块数，由探针实测的出块间隔中位数 $p50$ 折算：$N_{\text{blocks/day}} = \frac{86400}{p50_{\text{measured}}}$（**待探针实测**）。
- $L_{\text{block}}$：关注的主题事件平均每块日志数（**待探针实测**）。
- $\text{Bytes}_{\text{header}}$：单个块头 JSON 序列化大小（保留全字段后约 400~600 字节，**待探针实测**）。
- $\text{Bytes}_{\text{log}}$：单条事件日志 JSON 序列化大小（约 400~600 字节，**待探针实测**）。
- $C_{\text{gzip}}$：gzip 对 JSONL 的平均压缩比率（经验折算约 75%~85%）。

---

## 4. 存储架构与安全保护

### 4.1 按小时滚动段文件、封存与版本兼容
- 存储路径：`data/bsc_forward/segments/segment_YYYYMMDD_HH_seqNNNN.jsonl.gz`
- 跨小时触发滚动：关闭上一小时的 gzip 句柄，将文件重命名为 `.sealed`（例如 `segment_20260924_14_seq0001.jsonl.gz.sealed`），计算 sha256 并写入清单 `data/bsc_forward/manifest.json`。
- **封存保护**：已被封存的段文件（`.sealed`）严禁再次打开追加或覆写；任何试图覆写或重开封存文件的行为都会抛出 `RuntimeError`。
- **重启兼容、分组哈希与历史版本有效性追溯**：
  1. 程序重启时自动扫描段目录，封存上次残留的未封存段文件，并分配自增的 `seq` 编号打开全新段文件，绝不覆盖已有历史数据。
  2. 清单 `manifest.json` 与各段记录显式记录当前段使用的订阅版本哈希（`topic_set_sha256`）、订阅分组列表（`subscription_groups`）与订阅 topic 列表。`topic_set_sha256` 纳入了订阅分组方式（订阅分组也参与哈希计算），使多订阅切分（如 3/3/1）与旧版单订阅具有不同的唯一哈希。
  3. **历史段静默丢弃修正（`NOT_SUBSCRIBED_EFFECTIVE`）**：
     - 在第 1 轮（R1，单订阅 4 topics）与第 2 轮（R2，单订阅 7 topics）历史段中，端点仅对单个订阅列表中的前 3 个 topic0 产生推送，后序 topic 被静默丢弃。
     - 离线分析器（`tools/bsc_forward_analyze.py`）读取段时，针对单订阅 $>3$ 个 topic 的历史段，自动将位置 $\ge 4$（0-indexed $\ge 3$）的 topic0 在对应区间的统计标记为 **`NOT_SUBSCRIBED_EFFECTIVE`**（有效未订阅），避免将端点静默丢弃误读为链上 0 发生。
     - 未被任何订阅声明覆盖的 topic 则标为 **`NOT_SUBSCRIBED`**。

### 4.2 磁盘安全阀（Disk Guard）
- 阈值参数：`--min-free-gb`（默认 20.0 GB）。
- 当所在磁盘剩余空间 $< 20\text{ GB}$ 时：
  1. 立即停止向段文件写入任何新数据。
  2. 封存当前活跃段文件。
  3. 将状态文件的状态字段置为 `DISK_GUARD_TRIPPED`。
  4. 进程继续保持状态心跳与报警，**绝不擅自删除任何已有数据文件**。

### 4.3 状态心跳文件
- 文件位置：`reports/BSC_FORWARD_CAPTURE_STATUS.json`（原子替换写入，避免读半态）。
- 刷新频率：每 60 秒原子更新一次。
- 核心指标包括：最新头块号、头时间戳、本地滞后秒数、累计 `COVERED_WS` 块数、累计 `COVERED_HTTP_BACKFILL` 块数、累计 `GAP` 块数、当前覆盖率（分母为自启动以来的头跨度）、最近 100 个缺口区间、REORG 统计、各端点请求与错误计数、WS 重连次数、写入字节数、剩余磁盘空间、当前订阅版本（`topic_set_sha256`）、订阅分组（`subscription_groups`）与 topic 列表。

---

## 5. 命令行使用规范

### 5.1 能力探针模式（--probe）
一次性测试端点能力（限制最多 30 个 HTTP 请求，每端点 $\le 0.2\text{ 次/秒}$）：
```bash
PYTHONPATH=/home/d3/r14/pydeps python3 tools/bsc_forward_capture.py \
  --probe \
  --probe-duration 40 \
  --max-topics-per-sub 3 \
  --max-ws-connections 4 \
  --probe-mode both
```
- 测试内容与两模式对比（Dual-Mode Comparison）：
  1. 一次探针运行内对比两种连接架构（`--probe-mode both`）：
     - **模式 (a) `single_connection_multi_sub`**：同一条 WS 连接上发起 3 个独立的 logs 订阅（历史基线）。
     - **模式 (b) `multi_connection_independent`**：为每个日志订阅组建立一条独立的 WS 连接（3 条独立 WS 连接）。
  2. 两种模式各自观察 `--probe-duration` 秒，各自做一次 `ws_vs_http_block_check` 交叉核验（总 HTTP 请求数 $\le 30$）。
  3. **逐 topic 差值比对与动态推荐结论（`per_topic_diff_comparison` & `recommended_mode`）**：
     - 输出两种模式的每 topic 差异对比表；
     - 判定规则由差值变量动态计算（严禁写死），判定逻辑：
       - 若任一模式判定退化（`DEGENERATE`），返回 `inconclusive_degenerate_samples`；
       - 若模式 (b) PASS 且模式 (a) FAIL，则动态推荐 `multi_connection_independent`；
       - 若模式 (a) PASS 且模式 (b) FAIL，则动态推荐 `single_connection_multi_sub`；
       - 若两者均 PASS，优先推荐连接数更少资源开销更小的 `single_connection_multi_sub`；
       - 若两者均 FAIL，推荐 `neither_mode_passed`。
  4. WS 与 HTTP 块级日志抽样交叉核对：
     - 随机抽取 1 个已观测区块，通过 HTTP 单块 `eth_getLogs` 获取全部 7 个 topic 的日志，与 WS 在该块收到的条数逐 topic 对比。
     - 差值全为 0 才判定订阅完整（`PASS`）。差值不为 0 时 `overall_status` 严禁判定为 `CAPABLE_FOR_FORWARD_CAPTURE`。
- 输出文件：`reports/BSC_FORWARD_PROBE.json`。

### 5.2 长期前向采集模式（--run）
长期稳定运行前向采集：
```bash
PYTHONPATH=/home/d3/r14/pydeps python3 tools/bsc_forward_capture.py \
  --run \
  --max-topics-per-sub 3 \
  --max-ws-connections 4 \
  --max-backfill-blocks 200 \
  --min-free-gb 20.0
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
