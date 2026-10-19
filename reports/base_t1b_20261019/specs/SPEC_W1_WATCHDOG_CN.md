# SPEC W1_WATCHDOG：独立外置"死即告警 + 输入不增长即告警"看门狗

你是执行器。**直接执行到交付，不要只输出计划、不要等待审阅、不要启动后台任务、不要询问是否继续。** 报告用简体中文，代码与注释用英文。

## GOAL
写一个与被监视程序完全解耦的小看门狗，用来防止"研究进程静默死掉、几天没人发现"（上一次 Base observer 因连接预算自停后只写了心跳，3 天无人发现）。它只观察、只告警，**绝不停止、重启或向被监视进程发信号**。

## CONTEXT
- 运行环境：Linux（U26D，Python 3.14，无 tmux）与 macOS 都要能跑；只用 Python 标准库。
- 可参考的现有风格：`tools/ats_notify.py`（告警通道坏了也不能变成第二起事故：通知失败只记录，不抛异常、不非零退出）。
- 被监视对象举例（仅示例，不要写死）：某进程 PID 或命令行匹配串；数据文件 `positions_liq.jsonl`、`morpho_events.jsonl`（阈值 15 分钟不增长即告警）；心跳 JSON 文件（mtime 超过阈值即告警）。

## TARGET
- 新建 `tools/watchdog/file_growth_watchdog.py`（主体 **≤200 行**，不含测试）
- 新建 `tools/watchdog/test_file_growth_watchdog.py`
- 新建 `tools/watchdog/README_CN.md`（用法、参数、告警行格式、在 U26D 上用 cron 或 nohup 运行的示例命令）
- 交付报告 `reports/base_t1b_20261019/W1_WATCHDOG_agy/REPORT_W1_CN.md`

## 功能（全部参数化，无任何硬编码路径/主机/进程名）
1. 参数：
   - `--name`：被监视线路名，写进每条告警
   - `--pid N` 或 `--pgrep PATTERN`：二选一或都不给；用 `os.kill(pid, 0)` 或读 `/proc`/`ps` 判断存活，**只读不发信号**（`kill(pid,0)` 是允许的存活探测）
   - `--watch-file PATH:MAX_STALL_SEC`：可多次；文件大小（或 mtime）在 MAX_STALL_SEC 内没有增长即 STALL；文件不存在算 MISSING
   - `--heartbeat PATH:MAX_AGE_SEC`：可多次；mtime 过旧即 STALE
   - `--alert-file PATH`：告警追加写入（一行一条 JSON：`ts_utc, name, level(ALERT|RECOVERED|REMIND), check, target, detail`）
   - `--stop-marker PATH`：任一检查进入异常时写入（内容为首条异常的 JSON）；全部恢复时**不删除**它，只追加一条 RECOVERED 告警（删除由人决定）
   - `--state-file PATH`：保存各文件上次大小/增长时间与告警状态，重启看门狗后可续
   - `--notify-cmd CMD`：可选，告警行经 stdin 传给该命令；命令失败只记入 alert-file，不影响主循环
   - `--interval SEC`（默认 60）、`--remind-sec SEC`（默认 1800：持续异常时每隔多久再发一条 REMIND）、`--once`（只检查一次后退出，便于 cron）
2. 只在状态变化时告警（正常→异常发 ALERT，异常→正常发 RECOVERED），持续异常按 `--remind-sec` 发 REMIND，避免刷屏。
3. 看门狗自己也写一个心跳文件（`--self-heartbeat PATH`，可选），以便再上一层能看它是否活着。
4. 任何内部异常（读文件失败、notify 失败）都写入 alert-file 并继续，不崩溃。

## CONSTRAINTS
- **禁止 `rm -rf` 与任何删除操作；只新建文件。测试用临时目录也不要主动删除（交给系统 tmp 清理即可）。**
- 不联网、不 ssh 任何主机、不读任何密钥文件、不碰 `18.188.1.151`。
- 不要修改 `tools/watchdog/` 与 `reports/base_t1b_20261019/W1_WATCHDOG_agy/` 以外的任何文件。
- 不要 `git commit`、不要 `git push`。

## VALIDATION（必须自己运行并把完整输出贴进报告）
- `python3 -m pytest -q tools/watchdog/test_file_growth_watchdog.py`（无 pytest 则 `python3 tools/watchdog/test_file_growth_watchdog.py`）全部通过；测试至少覆盖：
  1. 文件持续增长 → 无告警；
  2. 文件停止增长超过阈值 → 一条 ALERT + 写 stop-marker；继续停滞超过 remind → 一条 REMIND；恢复增长 → 一条 RECOVERED 且 stop-marker 仍在；
  3. 文件不存在 → MISSING 告警；
  4. 心跳过旧 → STALE 告警；
  5. 被监视进程退出（测试里起一个 `sleep` 子进程再让它自然结束）→ DEAD 告警；并断言看门狗从未向它发过除 0 以外的信号；
  6. `--notify-cmd` 指向一个必失败的命令 → 主循环不中断、alert-file 里有失败记录；
  7. `--state-file` 续跑：重启后不重复发已发过的 ALERT。
- `wc -l tools/watchdog/file_growth_watchdog.py` 输出贴进报告（主体 ≤200 行）。
- 报告末尾写 `TASK_STATUS: DONE` 或 `TASK_STATUS: PARTIAL（原因）`。
