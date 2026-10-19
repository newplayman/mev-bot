# 一级验收：W1 独立外置看门狗（2026-10-19T16:31Z）

**验收结论：PASS（第 2 轮）。** 执行器 agy gemini-3.8-flash high，两轮：首轮功能齐全但有 1 处实质缺陷，退回后修复。

## 首轮发现的缺陷（已修）
`--pgrep` 用 `pgrep -f <串>`，而看门狗自己的命令行含 `--pgrep <串>` → 匹配到自身 → 被监视进程死了仍报 OK，正是"静默死"要防的情形（一级当晚的进度监控也踩了同一个坑）。修法：取 pgrep 输出 PID 列表，排除 `os.getpid()` 与 `os.getppid()`。

## 一级复核证据
- `wc -l tools/watchdog/file_growth_watchdog.py` = 198（上限 200）。
- `python3 -m pytest -q tools/watchdog/test_file_growth_watchdog.py` → `9 passed in 0.87s`（一级亲跑）。
- 真实自匹配探针（一级亲跑）：用只出现在看门狗自身 argv 的随机串跑 `--once --pgrep`，告警文件得到 `"level": "ALERT", "check": "process", "detail": "... matched no process (DEAD)"`。
- 信号与删除扫描：主文件唯一信号调用为 `os.kill(pid, 0)`（存活探测）；无 `remove/unlink/rmtree`；stop-marker 恢复后不删除。
- 改动范围：仅 `tools/watchdog/` 与本目录（`git status` 只有这两处未跟踪）。

## 使用注意（写入交接）
- 选 `--pgrep` 匹配串时，避免它出现在**祖父级**启动命令里（如 `ssh host 'bash -c "... --pgrep X"'` 的外层）；只排除了自身与父进程。优先用 `--pid`。
- 它只观察、只告警，不停止也不重启被监视进程；重启是另一个决定（顾问 Q3）。
- 现在没有可监视的 Base 常驻进程；B1 结论出来、决定建什么之后再挂。
