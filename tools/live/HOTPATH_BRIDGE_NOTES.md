# Hotpath Bridge (Python ⇄ Rust 控制接口 v0.3 398d5aa) 实现文档

本文档记录 `tools/live/hotpath_bridge.py` 与 `CTL_INTERFACE_v0.3_398d5aa.md` 的逐条映射与实现细节，并提供与 Rust 热路径进程（`rh-hotpath`）的联调指南。

---

## 一、设计原则与核心生命周期

1. **Governor 零改动**：Governor（`tools/live/governor.py`）作为唯一的风控与记账权威，接口完全不作修改，所有映射与适配均由 `HotpathBridge` 完成。
2. **唯一控制端**：Python 桥接作为控制器，通过 UDS socket 发放、续期与撤销 lease。
3. **Rust 发单闸门**：Rust 只在有效 lease 额度内、且上一单已收到 Python 的 `outcome_ack` 确认记账后方可发送下一单。
4. **不信任外部数据**：订单结算时，Python 使用自己的只读 RPC 通道直接查询链上 receipt 并计算 gas 与 pnl，Rust 上报的数值仅用于交叉核对。核对不一致立即 fail-closed 并撤销 lease。
5. **Fail-Closed 闭环**：任何心跳超时（> 3 s）、未持有 flock、钥匙缺失、未 ack 违规、或者 kill-file 出现均立即停止发单并撤销 lease。

---

## 二、CTL_INTERFACE_v0.3 (398d5aa) 逐条映射表

### 1. 传输与基础格式 (Section 1)

| 规格要求 | 实现位置 | 说明 |
|---|---|---|
| UDS 路径与连接校验 | `hotpath_bridge.py` L111, `connect`, `listen` | 支持作为单客户端连接至 socket，目录权限需 0700 |
| 换行分隔 JSON | `hotpath_bridge.py` `send_msg`, `poll_once` | 每条消息以 `\n` 分隔并以 JSON 序列化/反序列化 |
| 消息头字段 (`type`, `seq`, `ts_ms`) | `hotpath_bridge.py` `send_msg` | `seq` 单调自增，`ts_ms` 记录毫秒时间戳 |
| 连接断开 = 心跳丢失 | `hotpath_bridge.py` `poll_once` | 连接断开时立即触发 `halt("CONNECTION_CLOSED")` 并撤销 lease |

---

### 2. 消息定义 (Section 2)

#### Python → Rust
| 消息类型 | 字段 | 实现函数 | 逻辑说明 |
|---|---|---|---|
| `grant_lease` | `lease_id`, `max_orders`, `max_spend_wei`, `max_gas_wei_per_order`, `ttl_s`, `nonce_expected` | `maybe_grant_lease()` | 评估通过后 reserve 预留并发送，附带 RPC 获取的 pending nonce |
| `revoke_lease` | `lease_id`, `reason` | `revoke_lease()` | 释放 lease 预留并通知 Rust 立即停止发单 |
| `heartbeat` | `governor_ok`, `daily_remaining_wei`, `lease_id`, `lease_ttl_refreshed` | `check_heartbeat_and_timers()` | 每 1 s 发送；包含风控放行状态及 TTL 刷新标记 |
| `outcome_ack` | `order_id`, `governor_ok`, `lease_remaining_orders`, `lease_remaining_wei` | `handle_order_outcome()` | 完成 `record_outcome` 后回发，作为下一单的必需闸门 |

#### Rust → Python
| 消息类型 | 字段 | 实现函数 | 逻辑说明 |
|---|---|---|---|
| `hello` | `instance_id`, `version`, `mode`, `address`, `executor`, `state_flock_held`, `armed`, `local_nonce`, `open_orders` | `handle_hello()` | 接收握手信息；校验版本为 `0.3`（缺省记告警但按 v0.3 处理，非 0.3 拒发 lease）；校验 flock 与钥匙，对账 open_orders 后发 lease |
| `lease_ack` | `lease_id`(或 null), `orders_left`, `spend_left_wei` | `handle_lease_ack()` | **v0.3**：空闲时 Rust 每 1 s 发送作为心跳（接受 `lease_id=null`），刷新 `last_rx_from_rust`；超过 3 s 未收到触发 `RUST_SILENT` |
| `order_sent` | `order_id`, `lease_id`, `nonce`, `tx_hash`, `worst_case_wei`, `quote_block`, ... | `handle_order_sent()` | 校验单飞状态，立即 reserve order_id 并更新 lease 剩余预留 |
| `order_outcome` | `order_id`, `tx_hash`(v0.3 必需), `result`, `gas_spent_wei`, `block`, `receipt_status`, `token_deltas` | `handle_order_outcome()` | **v0.3**：`tx_hash` 必带且与 sent 记录一致，否则协议违规 halt；`token_deltas` 严格解析为 `[{token, holder=executor_address, amount=十进制有符号字符串}]`，不符则 halt，与 receipt 比对不符则 revoke + 告警 |
| `refused` | `order_id`, `reason`, `quote_block`, `head_block` | `handle_refused()` | 写入 `bridge_events.jsonl` 与 `runner_orders.jsonl` 对齐现网 |
| `halted` | `reason` | `handle_halted()` | 标记 halted 并撤销所有活跃 lease |

---

### 3. 记账映射规则 (Section 3)

| 记账规则 | 规格说明 | 实现位置 | 详细机制 |
|---|---|---|---|
| **3.1 grant 前** | evaluate 等价检查通过 → `reserve("lease:<id>", L)` | `maybe_grant_lease()` | 构造 dummy 订单评估一单最坏情况，通过后调用 `governor.reserve(f"lease:{lease_id}", max_spend_wei)` |
| **3.2 order_sent** | `reserve(order_id, worst_case_wei)` 并对同 lease id 覆盖金额 | `handle_order_sent()` | 立即 reserve 该单，并调用 `governor.reserve(f"lease:{lease_id}", spend_left_wei)` 覆盖预留（同 id 不增 orders_total） |
| **3.3 order_outcome** | 独立读通道查 receipt 算账；与 Rust 交叉核对不符则 revoke；30s 无回执 expired_unknown；随后发 ack | `handle_order_outcome()` | `ReadRpcClient.get_receipt` 查询；校验 tx_hash 与 token_deltas；不一致时记录 `OUTCOME_MISMATCH` / `OUTCOME_DELTAS_MISMATCH` 并 revoke；30s 查不到走全额 `expired_unknown`；更新状态后发 ack |
| **3.4 续发刷新 TTL** | 对同一 `lease:<id>` re-reserve 刷新 TTL | `refresh_lease_ttl()` | 周期心跳检查时对同一 lease 重新调用 `reserve` 刷新 `created_at_utc` |
| **3.5 lease 结束/撤销** | `release_reservation("lease:<id>")` | `revoke_lease()` | 释放预留，Governor 内部 `orders_total - 1`，lease 不计入订单数 |
| **3.6 启动对账** | 释放 Governor 残留 `lease:*`；对 `hello.open_orders` 补记 outcome | `startup_reconcile()`, `reconcile_open_orders()` | 启动清理所有 `lease:*`；逐笔追溯 open_orders receipt 记账，完成后才允许发 lease |

---

### 4. Fail-closed 闭环规则 (Section 4)

| 编号 | 触发条件 | 实现检验点 | 处理动作 |
|---|---|---|---|
| 4.1 | 无有效 lease / lease 过期 / 额度耗尽 | `maybe_grant_lease()` | 拒绝新发单，等待新 lease 发放 |
| 4.2 | 心跳 > 3 s 未到 / 连接断开 / governor_ok=false | `check_heartbeat_and_timers()` | 触发 `RUST_SILENT`，revoke lease，停止发 lease；恢复收到消息不自动发 lease，需重新握手对账 |
| 4.3 | 上一单 outcome_ack 未到 | `handle_order_sent()` | 检查 `in_flight_order_id`，若有未 ack 单又来新单，判违规并 revoke |
| 4.4 | LIVE_STOP 存在 | `is_governor_ok()` | 检测 `kill_file_present` 为真立即停发并 revoke |
| 4.5 | 钥匙不齐或未持 flock / 版本不符 | `check_live_keys()` | 检查 `state_flock_held`、`mode=="live"`、`armed==True`、`version=="0.3"`，不符则拒发 lease |
| 4.6 | 30 s 无回执 | `handle_order_outcome()` | 记为 `expired_unknown`，由 Governor 计入全额 gas，无 pnl 变动 |
| 4.7 | 数值不符 / tx_hash 缺失或不符 / deltas 结构不符 | `handle_order_outcome()` | 比对 gas、result 与 token_deltas，不一致触发告警并 revoke；协议结构违规直接 halt |
| 4.8 | 桥接重启对账 | `startup_reconcile()` / `reconcile_open_orders()` | 必须完整补记 open_orders 后才开始发 lease |

---

## 三、与 Rust 侧（rh-hotpath）联调步骤

### 1. 环境准备
确保 UDS 目录已创建且权限为 0700：
```bash
mkdir -p ~/hotpath/run
chmod 700 ~/hotpath/run
```

### 2. 启动服务
**场景 A：Rust 作为服务端监听（标准生产模式）**
1. 启动 `rh-hotpath`，绑定监听 `~/hotpath/run/ctl.sock`。
2. 启动 Python 桥接（连接客户端模式）：
```bash
python -m tools.live.hotpath_bridge \
  --ctl-sock ~/hotpath/run/ctl.sock \
  --state-dir ~/.local/state/ats/bridge \
  --limits-file ~/rh/secrets/live_limits.approved.toml \
  --read-rpc-url https://arbitrum-one.publicnode.com \
  --grant-leases
```

**场景 B：本地联调演练（Dry / 观测模式）**
省略 `--grant-leases`，桥接将仅与 Rust 进行握手与心跳观测，不发放任何交易 lease：
```bash
python -m tools.live.hotpath_bridge \
  --ctl-sock ~/hotpath/run/ctl.sock \
  --state-dir ~/.local/state/ats/bridge \
  --limits-file config/live_limits.toml
```

### 3. 联调检查清单
1. **握手检查**：检查 `bridge_events.jsonl` 中是否出现 `HELLO_RECEIVED`（version 为 0.3）与 `LEASE_GRANTED`。
2. **心跳流**：观察双方每秒是否有 `heartbeat` 与 Rust 的 `lease_ack(lease_id=...)` 往返，`governor_ok` 保持为 true。
3. **首单闭环**：
   - Rust 发送 `order_sent`，Python 日志确认 `ORDER_SENT_RECORDED`，并在 `runner_orders.jsonl` 追加 `outcome: "sent"`。
   - 链上出块后，Rust 发送 `order_outcome`（附带 `tx_hash` 与规范的 `token_deltas`），Python 查询 RPC receipt 并记录 `outcome: "settled"`。
   - Rust 确认收到 `outcome_ack` 后，方可下发第二单。
4. **异常测试**：
   - 在 state 目录下 `touch LIVE_STOP`，确认桥接在 1 秒内发出 `revoke_lease`。
   - 模拟 Rust 静默超过 3 s，确认桥接记录 `RUST_SILENT` 并撤销 lease；恢复发消息后需重新 hello 才能发放新 lease。
   - 人为构造单飞冲突（未等 ack 连发），确认桥接发出 `ORDER_SENT_BEFORE_PREVIOUS_ACK` 撤销指令。

---

## 四、接口 CTL_INTERFACE_v0.3 (398d5aa) 落地总结

本版本已完整实现 CTL_INTERFACE_v0.3（398d5aa）规定的全部三处演进与安全加固：
1. **`order_outcome` 必带 `tx_hash` 且校验一致性**：若缺失或与 `order_sent` 记录不一致，判为协议违规立即 revoke lease 并进入 halted 状态；按 order_id 回溯仅在日志中记录作为诊断依据，不再作为放行放行依据。
2. **Rust 心跳与静默安全闭环**：支持 Rust 空闲时每 1 s 发送 `lease_ack`（包含无 lease 时 `lease_id=null`）维持心跳；超过 3 s 未收到任何合法消息触发 `RUST_SILENT` 撤销 lease 并停止续发与新发；恢复收到非 hello 消息不自动恢复发 lease，严格要求重新握手 hello 并执行启动对账。同时在 hello 中严格校验协议版本为 `0.3`。
3. **`token_deltas` 严格结构解析与二阶核验**：标准化解析 `[{"token": "0x...", "holder": "0x...(executor_address)", "amount": "<十进制有符号字符串>"}]`；结构非法立即协议违规 halt；与读通道 receipt 从 Transfer/ArbExecuted 事件计算的 token 净变动交叉核验，若不一致触发 `OUTCOME_DELTAS_MISMATCH` 告警并撤销 lease。

---

## 五、mock-live 联调

为了支持在开发与 CI 测试环境中与 `rh-ctl-harness` 联调全链路（`grant_lease` → `order_sent` → `order_outcome` → `outcome_ack`），热路径桥接提供了 `--accept-mock-live` CLI 开关。

### 1. 为什么需要 mock-live 模式
在生产环境下，热路径桥接严格要求 Rust 对端在 `hello` 握手中上报 `mode == "live"` 才允许发放交易 lease。但在本地或测试自动化环境中，测试桩或 harness 通常以 `mode = "mock-live"` 启动，既能模拟真实生产的订单生命周期状态流转，又避免被误判为真实线上热路径进程。

### 2. 严格安全前置检查（Fail-Closed 安全屏障）
开启 `--accept-mock-live` 开关时，桥接将在启动阶段进行严格的前置安全校验，**必须同时满足**以下全部条件，否则立即以非零状态码退出并打印原因：
1. **生产路径隔离与防逃逸**：
   - `--state-dir`、`--out-dir`、`--ctl-sock`、以及 Governor 的 `state_file`、`audit_log_path`、`kill_switch_file` 均**不在** `/home/ubuntu/rh` 之下。
   - 使用规范化绝对路径与 `realpath` 进行深度前缀比较，坚决拒绝符号链接（symlink）逃逸。
2. **环回 RPC 隔离（Loopback Only）**：
   - `--read-rpc-url` 必须显式提供，且其主机名严格限定为 `127.0.0.1` 或 `localhost`，禁止外联任何远程或外部 RPC 节点。
3. **机密配置隔离**：
   - `--limits-file` 若提供，严禁指向 `/home/ubuntu/rh/secrets/` 及其子路径。
4. **启动横幅与审计事件**：
   - 安全检查全部通过后，启动时在终端打印醒目横幅：
     ```
     ================================================================================
                           MOCK-LIVE TEST MODE (loopback only)                       
     ================================================================================
     ```
   - 并在 `bridge_events.jsonl` 中写入事件 `MOCK_LIVE_ENABLED`。

### 3. 模式与开关双向互斥矩阵
为了彻底防止测试配置与生产实盘混淆，桥接实现了严格的模式互斥：
| `--accept-mock-live` 开关 | Rust `hello.mode` | 处理动作 | 事件记录 |
|---|---|---|---|
| 关闭（默认） | `"live"` | **允许**发放 lease | `LEASE_GRANTED` |
| 关闭（默认） | `"mock-live"` | **拒绝**发放 lease | `LEASE_NOT_GRANTED reason=mock_live_not_accepted` |
| 开启 | `"mock-live"` | **允许**发放 lease | `LEASE_GRANTED` |
| 开启 | `"live"` | **拒绝**发放 lease（防误连真实 Rust） | `LEASE_NOT_GRANTED reason=live_mode_rejected_in_mock_live` |

### 4. 联调启动示例
在联调时，启动 harness 并使用 loopback RPC 运行桥接：
```bash
python -m tools.live.hotpath_bridge \
  --ctl-sock /tmp/hotpath_test/run/ctl.sock \
  --state-dir /tmp/hotpath_test/state \
  --out-dir /tmp/hotpath_test/logs \
  --limits-file config/live_limits.toml \
  --read-rpc-url http://127.0.0.1:8545 \
  --grant-leases \
  --accept-mock-live
```

---

## 六、fix4: 断连状态机与账本 lease 预留告警 (FIX4)

### 1. 断连状态机与写保护（Disconnected State Machine）
- **现象复盘**：对端断开后（`CONNECTION_CLOSED`），桥接撤销 lease 触发向已关闭 socket 发送 `revoke_lease` 导致 `BrokenPipe`，错误处理再次触发 `halt` / `revoke_lease`，引发递归死循环（`RecursionError: maximum recursion depth exceeded`）。
- **状态机保障**：
  1. 一旦检测到对端关闭连接（`recv` 返回空）或写操作失败（BrokenPipe 等异常），立即标记 `self.disconnected = True` 并关闭清空 socket 连接。
  2. **断连后写保护**：`self.disconnected` 为真时，`send_msg` 立即返回，**绝不再向 socket 写入任何数据**（0 次写）。
  3. **本地清理与防递归**：`revoke_lease` 在断连状态下仅执行本地操作（释放 Governor 预留 `self.gov.release_reservation("lease:*")`、记录 `LEASE_REVOKED` 事件、清空 `active_lease`，停止发放新 lease），绝不调用 socket 写入，杜绝任何递归。
  4. **halt 路径严格幂等**：`halt(reason)` 具有严格幂等保护（`if self.halted: return`），多次调用无任何重复副作用或重入。
  5. **干净退出码**：进程主循环在断连或 halt 后干净退出，返回非零退出码 `1`。

### 2. lease 预留与 ReceiptLedger 告警预期性说明 (方案 a)
- **告警根因**：Governor 中的 `lease:<id>` 属于热路径桥接为并发与发单设置的额度预留，非链上交易订单，因此不进入 `ReceiptLedger` 账本注册条目。在订单结算调用 `settle_order_receipt` 时，`ReceiptLedger` 会执行 `sync_with_governor()` 对账，对 Governor 中存在但账本中不存在的预留报告 `{"event":"alert","kind":"GOVERNOR_PENDING_NOT_IN_LEDGER","order_id":"lease:..."}` 并写入 `receipt_ledger.jsonl`。
- **方案 a 处理机制**：
  - 本告警属于 Governor 与 ReceiptLedger 在热路径 lease 架构下的正常预期现象（lease 本就不在账本中）。
  - 不修改 `receipt_ledger.py`。
  - 桥接自身通过 `get_unexpected_ledger_alerts()` 显式识别并过滤 `lease:` 前缀的告警，不将其视作异常，**绝不因此触发 halt**。

---

## 七、fix5: 心跳 lease_id 规范、排空结算 (drain) 与启动独立对账

### 1. 心跳 lease_id 形态与规范条款 (F2)
- **文档条款对照**：
  - `CTL_INTERFACE_v0.3_398d5aa.md` Section 2 规定：
    - `heartbeat` 消息字段列表：`governor_ok`, `daily_remaining_wei`, `lease_id`, `lease_ttl_refreshed`(bool)。
    - 对照 `lease_ack` 明确标注了 `lease_id(或 null)`，而 `heartbeat` 表中并未允许 `null`。
- **问题根因**：
  - 桥接在无活跃租约时原先序列化出 `lease_id: null`。Rust 端旧版协议反序列化使用 `get_string` 读取字段，当字段显式为 JSON `null` 或缺失时类型不匹配导致消息被静默丢弃。
- **解决方案与选择**：
  - Python 桥接端：保持"无租约时省略 lease_id"（不发送 `lease_id` 键），绝不输出 `null`；仅在存在有效 `active_lease` 时发送 `lease_id: "<id>"`。
  - Rust 依赖说明：Rust 端解析由节点会话在 P4c-2 第 6 项改为"lease_id 缺失或 null = 无租约心跳"。**依赖警告**：在完成该 Rust 改造集成前，旧版 Rust 会丢弃无租约心跳；若无租约期间开启了 `--halt-on-heartbeat-timeout`，可能会误触发 halt。集成验收时必须核对该项。

### 2. halt 与断连排空结算 (drain 模式) (F1)
- **问题根因**：
  - 桥接收到 Rust `halted` 或连接断开时直接退出主循环，导致已发送链上（已有 `tx_hash`）但尚未拿到回执的在途订单无法获得桥接侧结算，残留 Governor 预留悬挂直到 TTL 超时。
- **排空状态机 (drain)**：
  1. **Fail-Closed 立即生效**：进入 `draining` 状态时立即撤销/拒绝任何 lease，主循环继续运行。
  2. **在途订单结算**：主循环轮询读 RPC 通道回执，按生产路径 `settle_order_receipt` 结算、写 journal 与事件。
  3. **超时与降级**：若超过 `--drain-timeout-s`（默认 120s）仍未拿到回执，走现有生产路径 `ledger.settle_expired_unknown` 全额 worst-case 记账并触发 `ALERT`（`DRAIN_TIMEOUT_EXPIRED_UNKNOWN`）。
  4. **未广播意图保护**：无 `tx_hash` 的意图保持 Governor 预留，绝不释放、不清零，触发 `ALERT`（`DRAIN_UNBROADCAST_INTENT_UNKNOWN`）。
  5. **消息抑制与退出**：drain 期间收到的 Rust 消息只记录 `DRAIN_RUST_MSG_IGNORED` 不处理（不发租约）；全部结算完毕或超时后干净退出，退出码非零（1）。

### 3. 重启独立启动对账 (startup_reconcile) (F1)
- **问题根因**：
  - 重启后若 Rust `hello.open_orders` 为空，旧逻辑跳过未结单对账，导致真实订单无法结算。
- **独立对账机制**：
  1. `startup_reconcile` 不依赖 `hello.open_orders`，直接扫描账本中所有未结算且有 `tx_hash` 的订单，主动查 RPC 回执并结算。
  2. 在未完成独立对账与未结算订单清理之前，严格禁止发放任何租约（`maybe_grant_lease` 拦截门禁）。
  3. 收到 `hello` 时比对 `hello.open_orders` 与账本记录，任一侧多出均写 `RECONCILE_MISMATCH` 事件（`side="ledger_extra"` / `side="rust_extra"`）。Rust 报告而账本缺失的维持现有保守 cap 逻辑。已被独立对账结算的订单不再产生 `ledger_extra` 告警（去噪）。

---

## 八、fix6 (v0.3.1 协议消费与版本握手)

### 1. 版本握手 fail-closed (B1)
- **版本校验**：Rust `hello` 消息的 `version` 字段必须存在且严格等于 `"0.3"`。若缺失或版本不符，立即记录 `ALERT` `HELLO_REJECTED_VERSION` 并调用 `halt("HELLO_UNSUPPORTED_VERSION")`，拒绝发放租约并进入 drain 排空结算后以退出码 1 退出。
- **增量扩展**：`ext` 字段为扩展名称列表。对于未识别的扩展名，仅记录 `HELLO_UNKNOWN_EXT` 审计事件，忽略并不触发 halt（扩展为增量兼容）。

### 2. v0.3.1 unacked_outcomes 消费说明 (B2)
- **协议语义与合法性校验**：
  - 仅当 `hello.ext` 中明确声明包含 `"unacked_outcomes"` 时，桥接才处理 `hello.unacked_outcomes` 列表。
  - 若 `ext` 未声明但 `hello` 消息中携带了 `unacked_outcomes` 字段，判定为协议违规，触发 `ALERT` `UNACKED_OUTCOMES_EXT_UNDECLARED` 并立即 halt。
- **执行时机与租约门禁**：
  - 消费过程必须在 `startup_reconciled` 成立之后、发放任何租约之前执行完毕。
  - `maybe_grant_lease` 增设双重门禁：`if not self.startup_reconciled or not self.unacked_processed: return None`。
- **幂等键**：
  - 以 `(order_id, tx_hash)` 为唯一幂等键。若上报列表中包含重复元素，去重后仅处理一次，且只发送一次 `outcome_ack`。
- **与账本比对及冲突判据**：
  1. **未知订单**：账本中无该 `order_id` → 记录 `ALERT` `UNACKED_OUTCOME_UNKNOWN_ORDER` 并 halt，绝不发送 ack。
  2. **交易哈希不符**：账本中记录的 `tx_hash` 与上报的 `tx_hash` 不一致 → 记录 `ALERT` `UNACKED_OUTCOME_TX_MISMATCH` 并 halt，绝不发送 ack。
  3. **未结算订单**：若该单尚未结算，必处于 A1 启动对账的在途轮询集合中，等待 A1 从链上回执完成结算（或超时 worst 结算）后再比对。
  4. **已结算订单**：
     - 不重复执行结算（严禁再次调用 Governor 或 Ledger 记账，保持 Governor 预留/余额完全不变）。
     - 比较 Rust 上报的 `result` 与 `gas_spent_wei` 和账本中的结算记录（来自链上真实回执）：
       - 若完全一致：调用生产 `outcome_ack` 构造发送 ack，并记录 `UNACKED_OUTCOME_ACKED`。
       - 若账本为 `expired_unknown`（worst-case 预估记账）而 Rust 上报 `success` 或 `revert`：视为严重冲突，触发 `ALERT` `UNACKED_OUTCOME_CONFLICT` 并 halt，不发送 ack（交由人工处置，不自动改账）。
       - 若 `result` 或 `gas_spent_wei` 与链上回执不符：以链上真实结果为准，记录 `ALERT` `UNACKED_OUTCOME_CONFLICT`（两边值均写入事件 payload）并 halt，不发送 ack。
- **与 Rust ACK 记录的关系**：
  - Rust 侧会将已发生的 outcome 暂存于 journal 中；唯有当收到 Python 桥接的 `outcome_ack` 后，Rust 才会向 journal 写入匹配的 ACK 记录并将该 outcome 从 unacked 集合中移除。
  - Python 桥接发送的 `outcome_ack` 为幂等确认，重复接收 ack 对 Rust 侧安全无害（Duplicate acks harmless）。



