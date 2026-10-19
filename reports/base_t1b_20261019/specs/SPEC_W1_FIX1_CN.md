# SPEC W1_FIX1：修 `--pgrep` 自匹配缺陷（一级验收退回，第 1 次返工）

你是执行器。**直接修改并验证，不要只输出计划、不要等待审阅、不要启动后台任务。** 报告用简体中文。

## 缺陷（一级验收发现）
`tools/watchdog/file_growth_watchdog.py` 的 `check_process()` 用 `subprocess.run(["pgrep", "-f", pgrep])`。看门狗自己的命令行里含有 `--pgrep <PATTERN>`，所以 `pgrep -f` 会匹配到**看门狗进程自身**：被监视进程已经死了，仍返回 rc=0 → 报 OK。这正是"静默死"要防的情况。

## 要求
1. `check_process()` 的 pgrep 分支改为读取 `pgrep -f` 输出的 PID 列表，排除 `os.getpid()` 与 `os.getppid()`（以及该看门狗进程的子进程 pgrep 本身——pgrep 默认已排除自身），剩余非空才算存活；在 detail 里写出匹配到的 PID。
2. 新增单测 `test_8_pgrep_does_not_match_self`：用一个只出现在看门狗自身 argv 里的唯一随机串作 `--pgrep`，在**子进程里真实运行** `python3 tools/watchdog/file_growth_watchdog.py --once --pgrep <串> --alert-file <tmp>`，断言 alert-file 里有 `DEAD` 告警；再起一个命令行含该串的 `sleep` 子进程（如 `python3 -c "import time; time.sleep(30)" <串>`），再跑一次 `--once`，断言为存活（可用新的 state-file），测试结束时让 sleep 子进程自然结束或在测试内对**它**发 terminate（只允许对测试自己启动的子进程）。
3. 主体仍 ≤200 行（`wc -l` 贴报告）。

## CONSTRAINTS
- 只改 `tools/watchdog/file_growth_watchdog.py`、`tools/watchdog/test_file_growth_watchdog.py`，报告追加到 `reports/base_t1b_20261019/W1_WATCHDOG_agy/REPORT_W1_FIX1_CN.md`（新文件）。
- **禁止 `rm -rf` 与任何删除操作**；不联网、不 ssh、不读密钥；不要 `git commit` / `git push`。

## VALIDATION
- `python3 -m pytest -q tools/watchdog/test_file_growth_watchdog.py` 全部通过（含新测试），完整输出贴报告。
- 报告末尾 `TASK_STATUS: DONE` 或 `TASK_STATUS: PARTIAL（原因）`。
