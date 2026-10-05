# rh-hotpath ⇄ Python Governor 控制接口草案 v0.1（ctl.sock）

> 节点会话 2026-10-05。供实盘主脑对照 `tools/live/governor.py`（evaluate / reserve / record_outcome / release_reservation，reservation_ttl_seconds 默认 120 s）确认。原则：**Python Governor 是唯一权威；Rust 只在有效 lease 内发单；任何不确定一律停止发单（fail-closed）**。

## 1. 传输
- Unix domain socket `~/hotpath/run/ctl.sock`（目录 0700、属主校验），一条连接，换行分隔 JSON，每条带 `type`、`seq`（发送方单调递增）、`ts_ms`（墙钟，仅日志用）。
- Rust 是服务端；Python 桥接是唯一客户端（第二个连接直接拒绝）。连接断开即视为心跳丢失。

## 2. 消息
**Python → Rust**
| type | 字段 | 语义 |
|---|---|---|
| `grant_lease` | `lease_id`, `max_orders`(≤3), `max_spend_wei`(≤ min(6e15, Governor 当日剩余)), `max_gas_wei_per_order`, `ttl_s`(≤ reservation_ttl_s − 30，即 ≤ 90) | 新 lease 取代旧 lease（旧的立即失效）。Python 发之前须：LIVE_TRADING 两半均真、evaluate 等价检查通过、已 `reserve("lease:<id>", max_spend_wei)` |
| `revoke_lease` | `lease_id`, `reason` | 立即停止用该 lease 发单（在途 tx 继续跟踪回执） |
| `heartbeat` | `governor_ok`(bool), `daily_remaining_wei` | 每 1 s 一次；`governor_ok=false` 等同 revoke |

**Rust → Python**
| type | 字段 | 语义 |
|---|---|---|
| `hello` | `instance_id`, `version`, `mode`(shadow/dry_sign/refuse/live), `address`, `executor`, `state_flock_held`(bool), `armed`(四钥匙中 Rust 侧三把是否齐) | 连接后第一条；`state_flock_held=false` 时 Python 不得发 lease |
| `lease_ack` | `lease_id`, `orders_left`, `spend_left_wei` | 收到 grant 后立即回 |
| `order_sent` | `order_id`, `lease_id`, `nonce`, `tx_hash`, `worst_case_wei`(=gas_limit×maxFeePerGas), `quote_block`, `head_block_at_send`, `journal_seq`, `t_int_ns` | **先记账后发送**：Rust 在写 presend journal（fdatasync）并本地扣减 lease 后才发；此消息在发送后立即推送 |
| `order_outcome` | `order_id`, `result` ∈ {success, revert, not_included, expired_unknown, skipped_onchain}, `gas_spent_wei`, `block`, `receipt_status`, `token_deltas` | Python 据此调用 `record_outcome(order_id, result, realized_pnl_usd, gas_spent_wei)`（pnl 由 Python 按现网口径计算），并把 lease 预留缩减为剩余额度 |
| `refused` | `order_id`, `reason` | 仅统计 |
| `halted` | `reason` | Rust 永久停止发单（需人工处理后重启）|

## 3. 记账语义（对齐现网 spend-cap-settle-actual）
- 发送时按 `worst_case_wei` 从 lease 扣减；outcome 到达后按实际 `gas_spent_wei` 结算，差额退回 lease。
- `order_sent` 后 `receipt_timeout_s`（默认 30 s）内无 outcome：Rust 上报 `expired_unknown`，Python 按 worst_case 全额记（与 Governor `_expire_stale_reservations` 同口径）。
- Python 侧 lease 预留 `lease:<id>` 必须在 `reservation_ttl_s` 内被续发的新 lease 替换（release 旧、reserve 新），避免 TTL 到期按全额记账。

## 4. Fail-closed（任一成立 → Rust 立即停止**新**发单，在途继续跟踪）
1. 无有效 lease；lease 过期（单调时钟 `ttl_s`）；`orders_left=0`；`spend_left_wei` 不足本单 worst_case。
2. 心跳超过 **3 s** 未到，或连接断开，或 `governor_ok=false`。
3. `LIVE_STOP` 存在（每单发送前同步 `stat()`）。
4. Rust 侧三把钥匙不齐（mode=live、RH_LIVE_ARMED=1、CLI 确认），或未持有 submitter state flock。
5. 在途已有 1 笔；本单报价块 < 当前头 − `max_quote_lag_blocks`（不排队，直接丢弃，记 `refused{STALE_QUOTE_BLOCK}`）。
6. nonce 与链上对账不一致、或任何意外发送响应 → `halted`。
重启后 Rust 无 lease，必须等 Python 重新 `grant_lease`；Python 重启后先读 Rust `hello` 与未结 `order_sent`，补记 outcome 后才可发 lease。

## 5. 待实盘主脑确认
(a) lease 默认 `max_orders=3`、`ttl_s=60`（心跳续发）；(b) pnl 由 Python 计算、Rust 只给 receipt/token_deltas 是否够用；(c) `expired_unknown` 的 receipt_timeout 用 30 s 与现网一致；(d) Python 侧 `lease:<id>` 预留与 per-order `record_outcome` 并存时的计数是否需要 Governor 小改（避免同一笔 gas 被预留和实际各计一次）。
