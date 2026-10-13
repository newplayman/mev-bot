[BLOCKED] T-020：C032b 部署与 C027 batch1 未启动；保留长录制

- 用户明确接受 controller `56692da8…`、runner `023dd552…`、transport `2d8a3f4d…` 并授权本轮操作。C032b 回归与回放证据见 `REPORT-C032b.md`；accepted immutable runner SHA `99f9b550…` 未改。
- 顾问 #8 nonce 条件只读复核（2026-10-12 17:16Z）：距 `SEND_START`（16:16:46Z）>120 s；旧 hash 的 transaction 与 receipt 在 `rh_official` 和独立 Alchemy 均 NOT_FOUND；两端 pending/latest 均 256/256。顾问 #8 的录制窗口核查已有 C031 证据：2,598 条记录中未见该 hash或探针 EOA 交易。
- 新机只读状态：唯一 `r040-rust-feed` PID 1137838；guard 未封禁、1/6 attempts、唯一 lease PID 1137836；`c109/predicted_times.jsonl` 为 0 B；probe-wallet.lock 为 0 B；PROBE_STOP absent。现有长录制保持运行，未停/未重起。
- **阻断原因**：共享 journal 对 `c020-c027-batch1-20261012T1615Z` / nonce 256 仍有 `SIGNED`、`SEND_START`、`UNKNOWN`。顾问 #8 允许链上复用，但受审 append-only helper 没有“已双端核实未上链”的合法终态：`SETTLED` 不实；`NOT_SENT_DISCARDED` 会错误声称未签名/未发送；`CONFIRMED` 也不被 helper 接受为终结状态。不能伪造终态绕过 UNKNOWN 闸门。
- 因此未写 shared journal、未释放本地 nonce 保留、未停录制、未部署、未运行 `--activate`、未签名或发送；当前没有 C032b 部署版的 fresh budget/ProductionBackend preflight。
- 继续所需：为“经顾问 #8 证据确认未上链”的 UNKNOWN 设计明确、append-only、可审计的 reconciliation 状态并由一级审核，同时保证 immutable runner 不变；随后重做 fresh stage-budget / ProductionBackend 预飞，再依本轮授权执行。
