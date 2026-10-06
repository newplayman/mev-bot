# Rust 热路径 Live 模式运行手册

本手册只适用于 `rh-engine` 的 `live` feature 发布构建。首次 P4 实盘必须由用户单独批准并执行；代码交付和 mock 验证本身不构成实盘授权。

## 启动前清单

1. 确认使用最新 `r20/rust-live-enable` 提交，并检查 `git status` 干净。
2. 仅构建 live 发布包：`cd rh_engine && cargo build --release --features live`。
3. 对 `rh_engine/target/release/rh-engine` 执行发布预检，并核对 `--build-info` 中 `profile=release`、`test_bypasses_compiled=false`、`features` 含 `live`。
4. 密钥文件由操作者预先放置；必须属于当前用户且权限为 `0600` 或 `0400`。不要把密钥内容放入命令行、日志或本手册。
5. `--expected-address` 必须与密钥派生地址相同；加载器会拒绝属主、权限或地址不符的文件。
6. 确认 `LIVE_STOP` 不存在；默认位置是 `<state-dir>/LIVE_STOP`。若使用 `--kill-file`，启动和停机都使用该路径。
7. live 读 RPC 固定为 `http://127.0.0.1:8547`，不接受 `--allow-remote-rpc`。WebSocket 默认 `ws://127.0.0.1:8548`。
8. 确认 nonce poller 可读取 `pending` nonce；启动恢复会先对账 journal，缺少回执、nonce 不一致或 journal 损坏时拒绝启动。
9. 确认 Python bridge 能通过 UDS 发放当前 nonce 对应的有效租约，并持续发送 `governor_ok=true` 心跳。
10. live runner 最多等待 30 秒取得有效租约和新鲜心跳；可用 `--bridge-startup-timeout-seconds` 调整。
11. nonce poll 间隔默认 250 ms；P4c2 Gate 对超过 2 秒的快照拒单，启动层也会拒绝超过 10 秒的旧 nonce cache。

## 限额文件

`--limits-file` 必须是完整 JSON；未知字段、缺失字段或非十进制字符串金额都会拒绝启动。示例中的地址和数值仅为格式占位：

```json
{
  "executor_address": "0x<40 hex chars>",
  "allowed_tokens": ["0x<40 hex chars>"],
  "allowed_pools": ["0x<40 hex chars>"],
  "max_amount_in": {"0x<40 hex chars>": "<decimal units>"},
  "max_gas_limit": 3000000,
  "max_fee_per_gas": "<decimal wei per gas>",
  "max_deadline_horizon_s": 120,
  "max_block_horizon": 600
}
```

`max_amount_in` 与 `max_fee_per_gas` 使用十进制字符串，`max_gas_limit` 与两个 horizon 使用整数。Gate 会在签名前检查 gas/fee 上限，签名器会再次检查交易字段。

## 首次 P4 参数

启动必须同时提供 `--mode live`、`--i-understand-this-sends-real-transactions`、`RH_LIVE_ARMED=1`、`--key-file`、`--expected-address`、`--limits-file` 和正数 `--max-worst-gas-wei-session`。`--max-orders-session` 默认 20；P4 首次运行建议显式写 `--max-orders-session 20`。

桥每张 lease 的 `max_orders` 协议上限是 3；`--max-orders-session 20` 是 Rust 进程全会话累计上限，两者独立生效。

```text
RH_LIVE_ARMED=1 rh_engine/target/release/rh-engine run \
  --mode live --i-understand-this-sends-real-transactions \
  --key-file <protected-key-path> --expected-address <derived-address> \
  --limits-file <limits-json-path> --max-orders-session 20 \
  --max-worst-gas-wei-session <decimal-wei-cap> \
  --rpc-url http://127.0.0.1:8547 --node-ws ws://127.0.0.1:8548
```

回执截止默认是发送 head 后 15 个区块或 30 秒；可用 `--receipt-max-block-margin` 与 `--receipt-timeout-seconds` 调整，二者必须大于零。RPC 错误会重试；截止仍无有效回执时上报 `expired_unknown` 并按 worst gas 记账。不会重发或替换交易。在途期间新单拒绝，不排队；session cap 超限会 halt。

## 停机

- 写入 `LIVE_STOP` 立即阻止新单；该文件存在时 live 启动会拒绝。撤销 bridge 租约或 `governor_ok=false` 会暂停新单。
- 用 SIGTERM 请求退出。engine 会先阻止 reserve/commit/send，再让在途回执路径以 `expired_unknown`/worst-case 收尾、等待 ACK 后发出 `halted`；CLI 的处理后 SIGTERM 退出码是 143。
- 若 live 停机路径 10 秒仍未收尾，watchdog 会以非零状态强制退出；重启必须先检查 journal。
- SIGKILL 无法执行收尾逻辑；重启时依赖 presend journal 和本机 nonce/receipt 对账。未结或矛盾记录会 fail closed，先人工核对，不要清空 journal 来绕过。

## 日志与状态

- `<state-dir>/presend_intent.bin`：intent、outcome、ACK 的持久 journal。
- `<state-dir>/events.jsonl` 与 `<state-dir>/ctl_trace.jsonl`：Gate 事件和 UDS 协议轨迹。
- `<diag-dir>/engine_diag.jsonl` 与 `<diag-dir>/metrics.json`：订单诊断和退出汇总；未指定 `--diag-dir` 时使用 `<state-dir>/diag`。
- Receipt worker 在 stderr 记录暂时 RPC 错误、无效回执和超时原因；不要在日志中写入密钥材料。
