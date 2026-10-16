[ESCALATE] T569 的 14/20 成功门槛已达到；模拟器随后因缺少 checkpoint 目录以 RC=1 退出。

## 结果

- T555 旧 controller 和旧 scope 已结束。未重放，也未重采；冻结人口仍为 20 条，SHA256 `709eb8005a51452dc3c9ec106481214355f287182bef6a6487628855a83ec561`，targets SHA256 `a0926021b071af3f966e96a06f13e9b448bb835df81a419f6bc7748e6b593d33`，原 replay 20/20 exact BOUND，SHA256 `9d72ada20604869c88bf6845817bf1ca68a099993d534ed41ea86794205f921a`。
- 新 sim-only job 实际启动：Mac controller PID `35435`、只读通知 watcher PID `35436`、AMD runner PID `1856303`；scope `t569-fixed20-sim-start-path-only-20261016T184234Z-v3.scope`，已结束。运行使用 nice 10、RLIMIT_AS 4 GiB、scope MemoryMax 4 GiB。
- 从全局 carry `5932 logical / 5309 seq / 2,652,183 B` 续跑到 `6128 / 5505 / 3,448,722 B`；新增 196 logical、196 request raw、196 response raw、796,539 B。方法计数见 status snapshot；未重置预算，未重放。
- 14 条实际模拟均为 `BOUND_ETH_CALL_SUCCESS_SIMULATION_SUCCESS`，`eth_call` 14/14 成功、模拟事件 14/14 找到。watcher 已落盘 14/20 阈值和 controller exit 两个通知。其余 6 条未尝试，仍保留在 20 条分母内。
- 第 1 条真实模拟（source_line 130）：runtime 14,231 B 且 SHA 匹配；basefee `20660000` wei，gas `446171`，模拟 profit `25259518322876` wei，实际 fee `9217892860000` wei，保守 `gasLimit×3×basefee` 上界 `35680460460000` wei，原 minProfit 扣实际费余量 `5155491632287` wei，扣实际费净模拟额 `16041625462876` wei。这些数字是历史状态模拟结果，不是已实现收益。

## 修复与验证

- 新 wrapper 调用远端已存在的原模拟器 `/data2/liq-t555-posthoc-ohio-head-route-20261016T173851Z/scripts/posthoc_batch_t555.py`，实际 SHA256 `663fa7bfe81cc69b54cf844f6fc3cc3fab642c96d2c7d1315d0aba8ea142b255`；原文件未改。T555 日志中的错误仅是入口曾指向不存在的 `_v2.py`。
- 假 RPC 离线测试完整驱动 20 条模拟控制流，阻断 HTTP 外连，0 真实 RPC；v3 测试 RC=0。AMD `--preflight` 实际导入模拟器/bridge/health 配置并核对20人口、20 replay 与 carry，RC=0。
- 离线驱动首次运行发现原模拟器未定义 `HEALTH_TIMEOUT_SECONDS`、`PAUSE_SECONDS`、`REFERENCE_MAX_AGE_SECONDS`。wrapper 只从 T549 原 guard（SHA256 `4b67c0a6cfaa936cf2fcfd50a8a6065c864151050a77b3a1b2badc6ec4534a9a`）注入 900/60/30 秒；报价、calldata、人口、模拟条件均未改。此运行时配置桥接已在源码和报告中明列。

## 未决与需要一级判断

- 达到第 14 条后，原模拟器尝试写 `/data2/liq-t555-posthoc-ohio-head-route-20261016T173851Z/checkpoint/first14-milestone.json`；父目录 `checkpoint/` 不存在，故在原 `posthoc_batch_t555.py` 第 600 行抛 `FileNotFoundError`，scope RC=1。14 条结果与会计账已落盘，但没有 `summary.json`，剩余 6 条未跑。遵照“仅启动一次”及避免重复 RPC，本轮没有重启。请一级判断是否另开一次同20人口的 sim-only 断点续跑；若批准，先以 mkdir 新建当前不存在的 `checkpoint/`，原程序会从已有 `results.jsonl` 跳过已完成14条。
- 安全偏差：第一次 AMD PID 检查的远端 shell 参数传递错误，SSH 将 `ps -p ...` 拆开，执行成宽 `ps` 并在工具输出中显示了进程列表。未查询 args/cmdline/environ/secret，未把该列表写入任务文件；随后改用单一引用的精确 PID 命令。该操作违反本单禁宽查询，已停止，不再重复。

## 证据路径

- 本地全套原件：`/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-t511-posthoc-replay-luna-20261016T153241Z/evidence-t569-20261016T184234Z`；正式 controller/通知/日志：`/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-t511-posthoc-replay-luna-20261016T153241Z/evidence-t569-20261016T184234Z/controller` 与 `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-t511-posthoc-replay-luna-20261016T153241Z/evidence-t569-20261016T184234Z/logs`。
- AMD 原人口/replay/全局会计/全部 raw 保留于 `/data2/liq-t555-posthoc-ohio-head-route-20261016T173851Z`；本地只读快照见 `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-t511-posthoc-replay-luna-20261016T153241Z/evidence-t569-20261016T184234Z/carry`、`/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-t511-posthoc-replay-luna-20261016T153241Z/evidence-t569-20261016T184234Z/out`。
- source/run manifest：`/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-t511-posthoc-replay-luna-20261016T153241Z/evidence-t569-20261016T184234Z/reports/source-run-manifest-T569-v1.json`（SHA256 `50dd146a7858454b5b5860bb50e5524ac9ad11aef67182dbd2b01cad7034c9a9`）；状态快照：`/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-t511-posthoc-replay-luna-20261016T153241Z/evidence-t569-20261016T184234Z/reports/STATUS-T569-20261016T185356Z.json`（SHA256 `3bfc2a720eeede01f48225abb54047e6bbd0ea6f9c4762cd68abc5d50c57e95d`）。
- v3 假 RPC测试stdout/RC：`/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-t511-posthoc-replay-luna-20261016T153241Z/evidence-t569-20261016T184234Z/logs/offline-driver-v3.stdout`、`/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-t511-posthoc-replay-luna-20261016T153241Z/evidence-t569-20261016T184234Z/logs/offline-driver-v3.rc`；真实 AMD preflight stdout/RC：`/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-t511-posthoc-replay-luna-20261016T153241Z/evidence-t569-20261016T184234Z/logs/amd-preflight-v3.stdout`、`/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-t511-posthoc-replay-luna-20261016T153241Z/evidence-t569-20261016T184234Z/logs/amd-preflight-v3.rc`；独立证据抽查stdout/RC：`/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-t511-posthoc-replay-luna-20261016T153241Z/evidence-t569-20261016T184234Z/logs/evidence-audit-v1.stdout`、`/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-t511-posthoc-replay-luna-20261016T153241Z/evidence-t569-20261016T184234Z/logs/evidence-audit-v1.rc`。
- 最终报告副本另存于 `/Volumes/My Passport/Local-Migrations/codex-t2/c2liq/t569-fixed20-sim-start-path-only-20261016T184234Z/REPORT-T569.md` 和 `/Volumes/My Passport/Local-Migrations/codex-t2/tmp/vt.J2PI/art/ops/t2/cliq/REPORT-T569.md`。
