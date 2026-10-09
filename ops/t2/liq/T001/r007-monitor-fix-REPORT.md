[DONE] R-007 监控修订交付（非 C2 最终 PASS）

- 基线：`d085595b84f95e9ac365026581f98a36e405b8e7`；本树分支 `liq/r007-monitor-fix`，独立 worktree。
- 校准 `t8_shadow.py:events()` 实际字段：block/ts/tx/txIndex/market/caller/borrower/repaid/seized/bad；txIndex 是 transactionIndex，不冒充 logIndex。
- 市场按完整目标 hash 等值筛选；缺真实 logIndex 时用全字段稳定指纹去重。相同内容重复行无法区分真实多条日志，输出 identity ambiguity 与缺口；同 tx 不同 borrower 分计。
- 不根据窗前事件、窗内行或 heartbeat 推导 FULL_COVERAGE。heartbeat 仅代表采集存活；任何本地日志都只报告 observed_count，全窗链上数 UNKNOWN。
- 缺失/空/损坏/不稳定源分别留状态与 gap；旧 APR/util 保留为 asof 值，过期或来源不稳定时 current=UNKNOWN，状态 STALE/UNKNOWN。时间与 SHA 绑定稳定读结果。
- CLI 修复 `--once` 默认真导致 watch 一次退出；watch 要求 `--until` UTC 或 `--max-iterations` 硬停止，输出 JSONL。真实 `--interval 1 --max-iterations 2` 产 2 个快照。
- 实测测试：`pytest -q tests/test_wsnet_traffic_monitor.py` → `13 passed in 1.07s`；stdout `/Volumes/My Passport/Local-Migrations/codex-t2/tmp/r007-monitor-fix/test-stdout.txt` SHA256 `8d34dce37c27a3c4769b56bc43d98ab45ce99d5cdba361ac49363da850458329`。
- 真实快照 UTC `2026-10-09T13:29:28Z`：observed_count=0，actual_liquidations_6h=UNKNOWN，coverage=SOURCE_MISSING；APR=49.00%、util=90.47%，asof `2026-10-09T13:29:25Z`，age=3s。
- 快照 `/Volumes/My Passport/Local-Migrations/codex-t2/tmp/r007-monitor-fix/real-snapshot.json` SHA256 `9c0c500dbd72994c023e71f181785f6430cabadd956ee89212887790019a59ea`；stdout SHA256 `93eabc1d9c60d9e0d1e411ac4e5c185d23f49aaa802c219502dcdc7ae886f161`。
- 有界 watch 输出 `/Volumes/My Passport/Local-Migrations/codex-t2/tmp/r007-monitor-fix/real-watch-final.jsonl`（2 条）SHA256 `54e24d49d3bb1f5169d81430dcf42dc8c58119b02908a2e3a28af2926e3cfd45`；stdout SHA256 `95cdc662af2814012203e99dd602253d913e5ddbc0df1f760ad10da0b114d584`。
- 健康 raw 仅引用原观察 UTC `2026-10-09T13:08:55.243251Z`；路径 `/Volumes/My Passport/Local-Migrations/codex-t2/tmp/liq-r007-health-raw-20261009T1309Z.json`，SHA256 `b5ac659995166038b23f98ca2e2945f5cf89881dee60135f9a71930f83c87109`。
- 交付文件：`bot/liq_wsnet/traffic_monitor.py`、`tests/test_wsnet_traffic_monitor.py`、本报告；提交后 `git status --short --branch` 应仅显示分支名，无改动。
- 限制：events.jsonl 当前缺失，不能声称链上过去六小时为 0；不含 RPC/SSH/feed/后台长进程。本交付不是 C2 最终 PASS，交由独立审查。
