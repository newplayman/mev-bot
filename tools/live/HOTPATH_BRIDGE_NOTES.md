# Hotpath Bridge (Python ⇄ Rust 控制接口 v0.2) 实现文档

本文档记录 `tools/live/hotpath_bridge.py` 与 `CTL_INTERFACE_v0.2_c16d091.md` 的逐条映射与实现细节，并提供与 Rust 热路径进程（`rh-hotpath`）的联调指南。

---

## 一、设计原则与核心生命周期

1. **Governor 零改动**：Governor（`tools/live/governor.py`）作为唯一的风控与记账权威，接口完全不作修改，所有映射与适配均由 `HotpathBridge` 完成。
2. **唯一控制端**：Python 桥接作为控制器，通过 UDS socket 发放、续期与撤销 lease。
3. **Rust 发单闸门**：Rust 只在有效 lease 额度内、且上一单已收到 Python 的 `outcome_ack` 确认记账后方可发送下一单。
4. **不信任外部数据**：订单结算时，Python 使用自己的只读 RPC 通道直接查询链上 receipt 并计算 gas 与 pnl，Rust 上报的数值仅用于交叉核对。核对不一致立即 fail-closed 并撤销 lease。
5. **Fail-Closed 闭环**：任何心跳超时（> 3 s）、未持有 flock、钥匙缺失、未 ack 违规、或者 kill-file 出现均立即停止发单并撤销 lease。

---

## 二、CTL_INTERFACE_v0.2 逐条映射表

### 1. 传输与基础格式 (Section 1)

| 规格要求 | 实现位置 | 说明 |
|---|---|---|
| UDS 路径与连接校验 | `hotpath_bridge.py` L111, L698-725 (`connect`, `listen`) | 支持作为单客户端连接至 socket，目录权限需 0700 |
| 换行分隔 JSON | `hotpath_bridge.py` L186-201, L744-754 (`send_msg`, `poll_once`) | 每条消息以 `\n` 分隔并以 JSON 序列化/反序列化 |
| 消息头字段 (`type`, `seq`, `ts_ms`) | `hotpath_bridge.py` L186-193 (`send_msg`) | `seq` 单调自增，`ts_ms` 记录毫秒时间戳 |
| 连接断开 = 心跳丢失 | `hotpath_bridge.py` L738-741 (`poll_once`) | 连接断开时立即触发 `halt("CONNECTION_CLOSED")` 并撤销 lease |

---

### 2. 消息定义 (Section 2)

#### Python → Rust
| 消息类型 | 字段 | 实现函数及行号 | 逻辑说明 |
|---|---|---|---|
| `grant_lease` | `lease_id`, `max_orders`, `max_spend_wei`, `max_gas_wei_per_order`, `ttl_s`, `nonce_expected` | `maybe_grant_lease()` (L311-394) | 评估通过后 reserve 预留并发送，附带 RPC 获取的 pending nonce |
| `revoke_lease` | `lease_id`, `reason` | `revoke_lease()` (L396-405) | 释放 lease 预留并通知 Rust 立即停止发单 |
| `heartbeat` | `governor_ok`, `daily_remaining_wei`, `lease_id`, `lease_ttl_refreshed` | `check_heartbeat_and_timers()` (L645-685) | 每 1 s 发送；包含风控放行状态及 TTL 刷新标记 |
| `outcome_ack` | `order_id`, `governor_ok`, `lease_remaining_orders`, `lease_remaining_wei` | `handle_order_outcome()` (L598-612) | 完成 `record_outcome` 后回发，作为下一单的必需闸门 |

#### Rust → Python
| 消息类型 | 字段 | 实现函数及行号 | 逻辑说明 |
|---|---|---|---|
| `hello` | `instance_id`, `version`, `mode`, `address`, `executor`, `state_flock_held`, `armed`, `local_nonce`, `open_orders` | `handle_hello()` (L441-454) | 接收握手信息；校验 flock 与钥匙，对账 open_orders 后才发 lease |
| `lease_ack` | `lease_id`, `orders_left`, `spend_left_wei` | `handle_lease_ack()` (L456-458) | 记录确认日志 |
| `order_sent` | `order_id`, `lease_id`, `nonce`, `tx_hash`, `worst_case_wei`, `quote_block`, ... | `handle_order_sent()` (L460-498) | 校验单飞状态，立即 reserve order_id 并更新 lease 剩余预留 |
| `order_outcome` | `order_id`, `result`, `gas_spent_wei`, `block`, `receipt_status`, `token_deltas` | `handle_order_outcome()` (L532-620) | 独立 RPC 查 receipt 算账、交叉比对、记账后回发 outcome_ack |
| `refused` | `order_id`, `reason`, `quote_block`, `head_block` | `handle_refused()` (L621-632) | 写入 `bridge_events.jsonl` 与 `runner_orders.jsonl` 对齐现网 |
| `halted` | `reason` | `handle_halted()` (L633-636) | 标记 halted 并撤销所有活跃 lease |

---

### 3. 记账映射规则 (Section 3)

| 记账规则 | 规格说明 | 实现位置 | 详细机制 |
|---|---|---|---|
| **3.1 grant 前** | evaluate 等价检查通过 → `reserve("lease:<id>", L)` | `maybe_grant_lease()` L350-357 | 构造 dummy 订单评估一单最坏情况，通过后调用 `governor.reserve(f"lease:{lease_id}", max_spend_wei)` |
| **3.2 order_sent** | `reserve(order_id, worst_case_wei)` 并对同 lease id 覆盖金额 | `handle_order_sent()` L489-493 | 立即 reserve 该单，并调用 `governor.reserve(f"lease:{lease_id}", spend_left_wei)` 覆盖预留（同 id 不增 orders_total） |
| **3.3 order_outcome** | 独立读通道查 receipt 算账；与 Rust 交叉核对不符则 revoke；30s 无回执 expired_unknown；随后发 ack | `handle_order_outcome()` L542-595 | `ReadRpcClient.get_receipt` 查询；不一致时记录 `OUTCOME_MISMATCH` 并 revoke；30s 查不到走全额 `expired_unknown`；更新状态后发 ack |
| **3.4 续发刷新 TTL** | 对同一 `lease:<id>` re-reserve 刷新 TTL | `refresh_lease_ttl()` L407-416 | 周期心跳检查时对同一 lease 重新调用 `reserve` 刷新 `created_at_utc` |
| **3.5 lease 结束/撤销** | `release_reservation("lease:<id>")` | `revoke_lease()` L396-405, L614-616 | 释放预留，Governor 内部 `orders_total - 1`，lease 不计入订单数 |
| **3.6 启动对账** | 释放 Governor 残留 `lease:*`；对 `hello.open_orders` 补记 outcome | `startup_reconcile()` L268-275, `reconcile_open_orders()` L277-307 | 启动清理所有 `lease:*`；逐笔追溯 open_orders receipt 记账，完成后才允许发 lease |

---

### 4. Fail-closed 闭环规则 (Section 4)

| 编号 | 触发条件 | 实现检验点 | 处理动作 |
|---|---|---|---|
| 4.1 | 无有效 lease / lease 过期 / 额度耗尽 | `maybe_grant_lease()` L313, L331-341 | 拒绝新发单，等待新 lease 发放 |
| 4.2 | 心跳 > 3 s 未到 / 连接断开 / governor_ok=false | `check_heartbeat_and_timers()` L648-656 | 触发 `revoke_lease("HEARTBEAT_TIMEOUT")` / `revoke_lease("GOVERNOR_NOT_OK")` |
| 4.3 | 上一单 outcome_ack 未到 | `handle_order_sent()` L469-477 | 检查 `in_flight_order_id`，若有未 ack 单又来新单，判违规并 revoke |
| 4.4 | LIVE_STOP 存在 | `is_governor_ok()` L212-214 | 检测 `kill_file_present` 为真立即停发并 revoke |
| 4.5 | 钥匙不齐或未持 flock | `check_live_keys()` L246-264 | 检查 `state_flock_held`、`mode=="live"`、`armed==True`、`LIVE_TRADING`，不符则拒发 lease |
| 4.6 | 30 s 无回执 | `handle_order_outcome()` L586-590 | 记为 `expired_unknown`，由 Governor 计入全额 gas，无 pnl 变动 |
| 4.7 | 数值不符 | `handle_order_outcome()` L559-580 | 比对 gas 与 result，不一致触发 `OUTCOME_MISMATCH` 告警并立即 revoke |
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
1. **握手检查**：检查 `bridge_events.jsonl` 中是否出现 `HELLO_RECEIVED` 与 `LEASE_GRANTED`。
2. **心跳流**：观察双方每秒是否有 `heartbeat` 往返，`governor_ok` 保持为 true。
3. **首单闭环**：
   - Rust 发送 `order_sent`，Python 日志确认 `ORDER_SENT_RECORDED`，并在 `runner_orders.jsonl` 追加 `outcome: "sent"`。
   - 链上出块后，Rust 发送 `order_outcome`，Python 查询 RPC receipt 并记录 `outcome: "settled"`。
   - Rust 确认收到 `outcome_ack` 后，方可下发第二单。
4. **异常测试**：
   - 在 state 目录下 `touch LIVE_STOP`，确认桥接在 1 秒内发出 `revoke_lease`。
   - 人为构造单飞冲突（未等 ack 连发），确认桥接发出 `ORDER_SENT_BEFORE_PREVIOUS_ACK` 撤销指令。

---

## 四、对接口 CTL_INTERFACE_v0.3 的建议

在 r20/hotpath-bridge fix1 落地及现网生产代码复用审查中，发现若干跨进程契约可进一步强化的接口点，建议在 CTL_INTERFACE_v0.3 规范中做如下演进：

1. **`order_outcome` 必须附带 `tx_hash`**：
   - **现状**：v0.2 规范中 `order_outcome` 消息仅定义了 `order_id`、`result`、`gas_spent_wei` 等，未强制要求携带 `tx_hash`。Python 端需要根据 `order_id` 回溯内存中的 `order_sent` 记录获取 `tx_hash`。若遭遇非正常重放或重启，无法独立查验链上回执。
   - **建议**：v0.3 中 `order_outcome` 必须显式携带 `tx_hash` 字段（0x-hex 格式），使 outcome 成为自闭环的结算凭据。

2. **Rust 侧引入空闲心跳机制（双向活跃检测）**：
   - **现状**：当前心跳由 Python 端每 1 s 单向发送给 Rust，Rust 仅在收到后处理；Rust 在没有订单生成的空闲期间不主动发送消息，Python 仅能通过 TCP/UDS 连接断开检测判断对端生死。
   - **建议**：在没有交易发生的空闲时段，Rust hotpath 侧周期性（例如每 1 s）发送空闲心跳或 `idle_ping`/`lease_ack`，Python 侧据此维护高精度双向心跳超时断开（> 3 s 超时 fail-closed 撤销租约）。

3. **`token_deltas` 数据结构规范化**：
   - **现状**：v0.2 规范中 `token_deltas` 结构定义模糊，未明确定义资产地址规范（大小写/0x前缀）、精度、以及有符号余额变动的数值类型（字符串 hex vs 整数 vs 浮点数）。
   - **建议**：在 v0.3 中正式标准化 `token_deltas` 为结构体数组：`[{"token": "0x...", "delta_raw": int, "decimals": int}]`，正数表示盈利入账，负数表示支出或滑点损失，以便桥接做严密的二阶损益与滑点交叉核验。
