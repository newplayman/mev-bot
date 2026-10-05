# rh-hotpath ⇄ Python Governor 控制接口 v0.3（ctl.sock）

> v0.3（2026-10-05 22:10Z）= v0.2 + 实盘主脑桥接（r20/hotpath-bridge 3a2282f，tools/live/HOTPATH_BRIDGE_NOTES.md）三条建议：(1) `order_outcome` 增加 `tx_hash`；(2) Rust 空闲时每 1 s 主动发 `lease_ack`（当前 lease 余量，无 lease 时 `lease_id=null`），作为 Rust→Python 心跳；(3) `token_deltas` 结构固定为 `[{"token": "0x…", "holder": "0x…(executor_address)", "amount": "<十进制有符号字符串>"}]`。其余与 v0.2 相同。
>
> 节点会话 2026-10-05。v0.2 = v0.1 + 实盘主脑对照 `tools/live/governor.py`（final12；L564-612 TTL 过期、L883-1008 reserve/record_outcome/release_reservation）的审阅意见，**Governor 零改动**。原则：Python Governor 唯一权威；Rust 只在有效 lease 内、且上一单已被 Python 记账确认后才发单；任何不确定一律停止发新单（fail-closed）。

## 1. 传输
- UDS `~/hotpath/run/ctl.sock`（目录 0700、属主校验），单客户端（Python 桥；第二连接拒绝），换行分隔 JSON，每条带 `type`、`seq`（发送方单调）、`ts_ms`（仅日志）。连接断开 = 心跳丢失。

## 2. 消息
**Python → Rust**
| type | 字段 | 语义 |
|---|---|---|
| `grant_lease` | `lease_id`, `max_orders`(≤3), `max_spend_wei`(≤ min(6e15, 当日剩余)), `max_gas_wei_per_order`, `ttl_s`(默认 60), `nonce_expected` | 取代旧 lease。Rust 若 `nonce_expected` ≠ 本地/链上 nonce → `halted` |
| `revoke_lease` | `lease_id`, `reason` | 立即停止用该 lease 发单 |
| `heartbeat` | `governor_ok`, `daily_remaining_wei`, `lease_id`, `lease_ttl_refreshed`(bool) | 每 1 s；`governor_ok=false` 等同 revoke |
| `outcome_ack` | `order_id`, `governor_ok`, `lease_remaining_orders`, `lease_remaining_wei` | **必需闸门**：Python 对上一单完成 `record_outcome` 后回发；Rust 未收到上一单的 ack 前不得发下一单 |

**Rust → Python**
| type | 字段 | 语义 |
|---|---|---|
| `hello` | `instance_id`, `version`, `mode`, `address`, `executor`, `state_flock_held`, `armed`, `local_nonce`, `open_orders`(未结 order_sent 列表) | 连接后首条；`state_flock_held=false` → Python 拒发 lease |
| `lease_ack` | `lease_id`(或 null), `orders_left`, `spend_left_wei` | 收到 grant 后立即回；**v0.3：空闲时每 1 s 也发一次**（Rust→Python 心跳；Python 超过 3 s 未收到即视为 Rust 失联，停止续发 lease） |
| `order_sent` | `order_id`, `lease_id`, `nonce`, `tx_hash`, `worst_case_wei`, `quote_block`, `head_block_at_send`, `journal_seq`, `t_int_ns` | 先写 presend journal（fdatasync）+ 本地扣减 lease，再发送，发送后立即推送 |
| `order_outcome` | `order_id`, `tx_hash`(v0.3), `result`∈{success, revert, not_included, expired_unknown, skipped_onchain}, `gas_spent_wei`, `block`, `receipt_status`, `token_deltas` | `token_deltas`（v0.3 结构：`[{token, holder=executor_address, amount=十进制有符号字符串}]`）仅供 Python 交叉核对 |
| `refused` | `order_id`, `reason`, `quote_block`, `head_block` | 全部回报（recon 与现网 runner_orders 对齐） |
| `halted` | `reason` | 永久停止发单，需人工处理 |

## 3. 记账映射（Python 桥接实现；Governor 不改）
1. `grant_lease` 前：evaluate 等价检查通过 → `reserve("lease:<id>", L)`。
2. 收到 `order_sent`：`reserve(order_id, worst_case_wei, target_block=quote_block)`；`reserve("lease:<id>", L_剩余)`（同 id 覆盖金额，不增 orders_total）。
3. 收到 `order_outcome`：Python **用自己的读通道按 tx_hash 取 receipt** 计算 pnl → `record_outcome(order_id, result, pnl, gas_spent_wei)`；与 Rust `token_deltas` 不一致 → `revoke_lease` + 告警。`expired_unknown` 走 Governor 自身全额口径。随后发 `outcome_ack`。
4. 续发：对同一 `lease:<id>` re-reserve 刷新 TTL；保证 `ttl_s` + 续发间隔 < `reservation_ttl_seconds` − 30。
5. lease 结束/撤销/替换：`release_reservation("lease:<id>")`（orders_total −1，lease 不算订单）。
6. **桥接启动对账**：Governor 中残留的 `lease:*` 预留一律 release（lease 从不代表真实支出，真实支出只记在 order_id 上）；读 Rust `hello.open_orders`，对未结单补记 outcome 后才可发 lease。

## 4. Fail-closed（任一成立 → 停止新发单，在途继续跟踪回执）
1. 无有效 lease；lease 过期（单调时钟）；`orders_left=0`；`spend_left_wei` < 本单 worst_case。
2. 心跳 > 3 s 未到 / 连接断开 / `governor_ok=false`。
3. 上一单 `outcome_ack` 未到。
4. `LIVE_STOP` 存在（每单发送前同步 `stat()`）。
5. Rust 侧钥匙不齐（mode=live、RH_LIVE_ARMED=1、CLI 确认）或未持有 submitter state flock。
6. 在途已有 1 笔；报价块 < 当前头 − `max_quote_lag_blocks`（不排队，丢弃并 `refused{STALE_QUOTE_BLOCK}`）。
7. `order_sent` 后 30 s 无回执 → 上报 `expired_unknown`。
8. nonce 不符（含 `nonce_expected`）/ 任何意外发送响应 → `halted`。
任一方重启：Rust 无 lease，须重新握手；Python 先按第 3 节第 6 条对账再发 lease。
