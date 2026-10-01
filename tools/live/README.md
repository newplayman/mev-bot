# tools/live -- R20 micro-live 代码

入口文档：`RUNBOOK_MICROLIVE_CN.md`（现场操作）、`LIVE_CORE_NOTES.md`（plan / Governor / 账本的设计与变异清单）、
`LIVE_SIGN_API_CHANGES.md`（签名模块 API 变化）、`GOVERNOR_NOTES.md`。

## 风险提示：本机时钟 vs 链上时间

`deadline` 和条件交易的 `timestampMax` 由**本机时钟**算出，却由**链上时间**判定（合约里 `block.timestamp <= plan.deadline`）。
本机时钟偏**慢**会让 deadline 在链上提前到期（签完就过期，白付 gas）；偏**快**会让 deadline 实际比计划长（窗口被拉大，风险较小）。
当前 deadline 余量只有 3 s（`slack_seconds`），发送前还要求至少剩 1.5 s，所以本机偏慢一两秒就足以让一批单全部失效。

- runner 启动时读最新块时间戳（`eth_getBlockByNumber("latest", false)`，已在只读白名单里）与本机时钟比较，
  做不对称判定：本机比链上**慢**超过 1.0 s（`--max-clock-behind-s`）拒绝，本机比链上**快**超过 5.0 s（`--max-clock-ahead-s`）拒绝
  （退出码 3，`clock_skew`）。dry_sign / refuse / live 都检查；simulate 不签名，不检查。
- **运行中不会再检查**时钟漂移。Ohio 机器请保持 NTP / chrony 同步，长时间运行前后各看一次 `chronyc tracking`。
- L2 块时间戳本身有秒级粒度，所以 阈值不是精确对时，只是挡住明显跑偏的时钟。

## 状态与报告分离

live 的所有计数器和重放保护都在 `--state-dir`（canary 和窗口共用，绝对路径、必填），`--out-dir` 只放每次运行的报告；
细节和 `--first-run` 规则见 RUNBOOK §4。
