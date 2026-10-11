# MIGRATE_T106 交付

状态：`PREPARED_NOT_STARTED`。本轮修复了 Z 僵尸误判，并交付可由二级一次前台启动的边界交接、最终快照校验、U26D bounded guard 和有限 Mac watcher。未对真实 PID 发信号，未写最终快照，未启动远端 collector。

二级按 `README.md` 的 fresh-PID 命令操作。默认 dry-run；`--execute` 要求显式 `--reviewed-by-t2`，并提供二级在更大权限范围内只读核对的 `--reviewed-other-nevm-data-bytes`。本 worker 仅获准访问 T106 远端目录，因此没有读取兄弟目录的用量。handover 逐个捕获 PID、PPID、macOS start time、state、完整 command；仅 STOP launcher，等待当前 pinned child 精确呈现 Z，然后对 launcher 排队 TERM+CONT，等 runner/launcher 自然退出。child never TERM/KILL。异常、INT/TERM、PID 变化、多/无 child 和超时均进入 fail-safe 恢复 launcher。

在发信号前，controller 先核对 U26D hostname、2 GiB 可用内存、8 GiB 最大采集空间加 2 GiB余量及二级提供的 10 GiB nevm 数据基线；边界后再次核对实际数据空间。它检查源 manifest/ledger 两次 SHA 相同，原位生成全 raw SHA 清单，复制至新 `snapshot_final`，保留 `manifest.original.json` 与 `request_ledger.original.json` 原字节，再验收 mapped manifest、原始 ledger、raw SHA 与远端代码/config/plan SHA。远端 guard 限制原 deadline、300000 请求、8 GiB 任务数据、以二级提供的其它目录用量为基准计算 10 GiB nevm 合计数据、任务 RSS 3 GiB、nevm 研究总 RSS 6 GiB，`nice 10`，每 10 秒监控本任务与资源。其它目录基准当前 UNKNOWN，需二级在启动前核实；同机其它任务后续写入也在本 worker 可见范围之外，需纳入二级资源复核。完成后 Mac watcher 每 30 秒有限轮询，校验回传数据 SHA，将远端结果先存唯一 external return 目录，再只把未存在路径补到原目录；不同内容保留在 return 目录。

测试命令：`PYTHONDONTWRITEBYTECODE=1 python3 -B -m pytest -q -p no:cacheprovider ops/t2/nevm/MIGRATE_T106/test_t106_handover.py ops/t2/nevm/MIGRATE_T106/test_t106_map.py`，输出 `10 passed in 0.14s`。覆盖真实测试子进程 Z 状态、PID identity reuse、no/multiple child、timeout resume、TERM+CONT 顺序、剩余 deadline、远端 8 GiB 空间保留/10 GiB 数据门槛、manifest 路径映射和 ledger 原字节/计数保留。Shell 语法命令 `bash -n tools/onchain_research/nevm_migrate_t106_handover.sh tools/onchain_research/nevm_migrate_t106_remote_guard.sh tools/onchain_research/nevm_migrate_t106_start_remote.sh tools/onchain_research/nevm_migrate_t106_watch.sh` 返回 0。

原 request ledger 仍仅有聚合 `requests_used`；每请求 URL/query/status/error/bytes/SHA/time 为 UNKNOWN/缺失。控制器不造记录、不重置累计值，沿用 collector 原统计口径。原 `snapshot_pre_sync` 不作为 continuation 数据。历史三条真实 Gnosis raw 交易样本与远端 SHA 证据仍保留在 `RESULT.json`；本轮没有新增 RPC/API 请求或 raw 采集。

结论为负是可接受、甚至预期的结果；不得粉饰。Sui 后续 adapter 路线见 `REMOTE_PLAN.json`。
