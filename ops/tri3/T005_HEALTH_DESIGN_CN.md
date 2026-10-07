# T005: 节点只读健康观测器与 RPC Gate 安全设计文档 (ops/tri3)

## 1. 概述与核心目标

本设计针对 tri3 研究环境（U26D/Mac 本地观测）实现节点只读健康监控与安全 RPC 准入门控：
1. **RPC Gate (`ops/tri3/rpc_gate.py`)**：前置只读速率与健康门控。支持 `--max-rps` 可配置（默认 0 无限速）；无限速模式下强制绑定 `--health-file`（缺失/陈旧/异常即 fail-closed 暂停）；支持 P4 暂停文件（暂停期间绝对禁止对上游发起健康探测）；在获取令牌后与向上游转发前即时二次校验准入状态，消除陈旧准入竞争；执行严格的只读方法白名单，阻断所有签名、发送、钱包及管理类调用。
2. **Health Watch (`ops/tri3/research_health_watch.py`)**：只读健康观测器。对比官方 Sequencer Feed（Nitro BroadcastFeedMessage）与节点本地 WebSocket `newHeads`。依据验证后的源数据将 sequenceNumber 映射为实时 L2 区块（offset=1），明确剔除 `header.blockNumber`（L1 类似序号）；追踪节点追赶官方头块的到达时间，持续滞后 > 1.0s 判定失败（fail-closed）；连接中断或数据陈旧触发 fail-closed；原子化输出健康状态 JSON；零硬编码结论句，判据退化显式标记 `DEGENERATE`。

---

## 2. 第一性原理与规范约束落地

### 2.1 结论动态拼装与零粉饰原则（Rule 1）
- **禁止硬编码结论句**：脚本与日志中严禁预设任何“运行正常”、“性能良好”等静态结论文本。
- **变量动态拼装**：所有状态 verdict 必须由实时判据变量格式化生成（包含 `feed_seq`, `expected_head`, `node_head`, `head_gap_blocks`, `behind_duration_s`, `sustained_threshold_s`, `feed_age_s`, `node_age_s`, `clock_skew_s`, `status`）。
- **负面结论完全接受**：状态随数据即时翻转，滞后超标、数据陈旧、连接断开等负面裁决为预期安全机制。

### 2.2 计算代替形容词与明确折算限制（Rule 2）
- 严禁使用“一致”、“印证”、“接近”、“优于”、“充裕”、“稳健”等定性形容词替代数值。
- 所有裁决必须输出确定数值与差值（例如 `head_gap_blocks = expected_head - node_head`，`behind_duration_s = now_mono - behind_since_mono`）。
- 遇到无法计算指标（例如采样时间差 $\Delta t < 1e-6$ 时计算速率），显式输出：`"无法折算，原因是 采样时间跨度dt接近0 (<1e-6s)"`。

### 2.3 判据退化自检与隔离（Rule 3）
- 当采样量不足（`feed_msg_count < min_samples` 或 `node_msg_count < min_samples`）或分母接近 0 时，显式标记 `is_degenerate = True` 与 `status = "DEGENERATE"`。
- 退化状态绝不混入成功裁决，直接输出 `fail_closed = True` 并列出退化原因。

---

## 3. 详细设计

### 3.1 RPC Gate (`rpc_gate.py`)

```
   HTTP POST Request
           │
           ▼
   [ 方法白名单校验 ] ──(非只读/黑名单)──> 返回 JSON-RPC 200 (error -32601)
           │ (白名单允许)
           ▼
    [ 初始准入检查 ] ──(已暂停/P4/健康异常)──> 等待 wait_open()
           │
           ▼
     [ 令牌桶消费 ] ──(max_rps=0: 立即返回; max_rps>0: 桶等待)
           │
           ▼
    [ 二次准入复核 ] ──(在等待期间进入暂停)──> 重新等待 (关闭陈旧准入)
           │ (校验通过)
           ▼
    [ 转发上游 RPC ]
```

#### 关键参数与逻辑：
1. `--max-rps`:
   - 默认值 `0.0`（无限速）。当 `max_rps == 0.0` 时，`Bucket.take(n)` 立即返回，不进行令牌休眠。
   - 正数保留令牌桶平滑限流。
   - 校验逻辑拒绝负数、NaN、无穷大（`validate_max_rps` 抛出 `ArgumentTypeError`）。
2. `--health-file` 强制安全性：
   - 当 `max_rps == 0.0` 时，`--health-file` 参数为必选配置。
   - 门控在判定准入时读取健康文件：若文件不存在、为空、格式损坏、文件年龄大于 `--max-health-age-s`（默认 5.0s）、或载荷中 `healthy != True` / `fail_closed == True`，Gate 立即 fail-closed 暂停。
3. `--pause-file` 与探测保护：
   - 检测到 P4 暂停文件存在时，Gate 立即暂停。
   - **严格约束**：在健康探测循环 `probe_loop` 中，若检测到 pause-file 存在，探测循环直接休眠跳过，**严禁对上游节点发起 `eth_getBlockByNumber` 探测**。
4. 二次准入复核（Admission Recheck）：
   - `wait_admission(n)` 在从令牌桶取得凭证后、调用 `upstream(body)` 前，立即再次执行 `is_paused()` 检查。若在令牌排队等待期间健康状态劣化或被外部 P4 暂停，立即重新进入等待，关闭竞争窗口。
5. 只读方法白名单（Read-only Method Allowlist）：
   - 白名单包含：`eth_blockNumber`, `eth_getBlockByNumber`, `eth_getBlockByHash`, `eth_getTransactionByHash`, `eth_getTransactionReceipt`, `eth_call`, `eth_estimateGas`, `eth_getCode`, `eth_getStorageAt`, `eth_getBalance`, `eth_getTransactionCount`, `eth_getLogs`, `eth_chainId`, `eth_syncing`, `net_version`, `web3_clientVersion` 等。
   - 前缀黑名单：`eth_send`, `eth_sign`, `personal_`, `admin_`, `debug_`, `miner_`, `engine_`, `txpool_`。
   - 不在白名单中或命中黑名单的请求一律拦截并返回 `-32601` 错误。

---

### 3.2 健康观测器 (`research_health_watch.py`)

#### 3.2.1 序号与真实 L2 区块偏移溯源（Offset Provenance）
- **官方 Sequencer 消息体规范**：
  ```json
  {"version": 1, "messages": [
    {"sequenceNumber": 72896474, "message": {"message": {"header": {
      "kind": 3, "blockNumber": 26060062, "timestamp": 1727334860
    }}}}
  ]}
  ```
- **数据源验证与字段剔除**：
  - 必须验证 `version == 1` 与 `sequenceNumber >= 0`。
  - **严禁使用 `header.blockNumber`**：如 `tools/shadow/seq_feed.py` 与 `tools/fixtures/seqfeed/capture_meta.json` 中实测证实，`header.blockNumber` 为 L1 阶段序号（相差数千万），不能作为 L2 区块高度。
  - **偏移应用**：按照任务要求，在验证源数据有效后，应用偏移量 `expected_l2_head = sequenceNumber + offset`（默认 `--seq-to-block-offset 1`）。
  - **溯源备忘**：在历史校准 `tools/shadow/seq_feed.py`（lines 103-130）中曾使用 0 偏移，本次根据实时官方 feed 与当前节点联调规范设定为 1，并对外提供命令行可配置参数 `--seq-to-block-offset`。

#### 3.2.2 滞后判定状态机
- **到达时间戳捕获**：每条 feed 消息与 node `newHeads` 消息到达时，均记录单调时间（`recv_mono`）与墙上时间（`recv_wall`）。
- **瞬态滞后（Transient Lag）**：若节点当前高度 `node_head < expected_head`，但滞后持续时长 `behind_duration_s <= 1.0s`，标记为 `TRANSIENT_LAG_HEALTHY`（允许微秒/毫秒级网络抖动）。
- **持续滞后超标（Sustained Lag > 1s）**：若 `node_head < expected_head` 持续时间超过 `--sustained-behind-s`（1.0s），判定失败，标记为 `SUSTAINED_BEHIND_FAIL`，`fail_closed = True`。
- **匹配头追赶时延**：当节点广播的区块号追平官方宣告区块时，精确计算追赶时间差 `last_matched_catchup_lag_s = t_node_mono - t_feed_mono`。
- **连接超时 / 陈旧**：
  - 距上次收到 feed 消息时长超过 `--feed-stale-s`（默认 3.0s）-> `FEED_STALE_OR_DISCONNECTED`。
  - 距上次收到 node 消息时长超过 `--node-stale-s`（默认 3.0s）-> `NODE_STALE_OR_DISCONNECTED`。
- **时钟一致性**：校验 $|(t_{node}^{wall} - t_{feed}^{wall}) - (t_{node}^{mono} - t_{feed}^{mono})|$，记录时钟偏移。
- **原子输出**：评估结果经 JSON 序列化写入目标路径的 `.tmp` 文件并 `os.fsync`，通过 `os.replace` 原子替换，确保下游 Gate 读取时永远不会遇到写一半的文件。

---

## 4. 逻辑局限性与操作说明

### 4.1 局限性说明（Limitations）
1. **网络传输抖动**：WebSocket 帧到达本地的单调时间包含局域网/回环网络抖动，瞬时到达时间差不代表链上状态出块差，故设定 1.0s 持续滞后阈值过滤抖动。
2. **纯只读与无进程控制**：Health Watch 与 RPC Gate 均为纯只读服务，不对外部 node 进程执行任何启停、重启或配置修改（进程生命周期全权交由 Primary 处理）。
3. **P4 演练机制**：Mac/U26D 上创建 P4 暂停文件可同时阻断 Gate 转发与探测请求，实现平滑脱机。

### 4.2 离线测试套件验证结果
测试文件 `ops/tri3/test_research_health.py` 覆盖 15 项纯注入用例，所有测试夹具完整保留于外部磁盘 `ops/tri3/test_fixtures_retained/`：
- `test_unlimited_mode_requires_health_file`: 无限速模式强制要求健康文件。
- `test_unlimited_blocks_missing_or_stale_health`: 缺失、过期或异常健康文件触发 fail-closed。
- `test_healthy_no_rate_ceiling`: 健康状态下无限速模式无吞吐上限。
- `test_cap_mode_validation_and_tokens`: 限速模式参数校验（拒绝负数/NaN/Inf）与令牌桶扣减。
- `test_pause_forbids_upstream_probes`: P4 暂停存在时绝对不向上游发送探测。
- `test_admission_recheck_closes_stale_admission`: 令牌等待后二次复核成功阻断陈旧准入。
- `test_primary_mutates_health_gate_to_kill_negative_test`: Primary 变更健康状态可即时切断 Gate 准入。
- `test_read_only_allowlist_and_deny_prefixes`: 只读白名单通过，签名/发送/管理接口拦截。
- `test_source_validation_and_offset_provenance`: Sequencer 格式与 offset=1 验证，排除 header.blockNumber。
- `test_sustained_gt_1sec_lag_vs_transient`: 瞬态（<=1s）合格 vs 持续滞后（>1s）判定失败。
- `test_feed_disconnect_and_stale`: 数据源断开/超时 fail-closed。
- `test_observed_node_catching_official_matched_head`: 节点追平官方区块头延迟测算。
- `test_degeneration_detection`: 样本不足自检标记 DEGENERATE 并排除。
- `test_atomic_write_preserves_files`: 原子化写入与夹具保留验证。
