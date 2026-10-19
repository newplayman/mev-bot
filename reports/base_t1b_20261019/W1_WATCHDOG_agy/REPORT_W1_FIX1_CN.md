# 返工报告：W1_FIX1 修 `--pgrep` 自匹配缺陷（第 1 次返工）

## 1. 缺陷原因与修复方案

### 1.1 缺陷定位（一级验收发现）
在原始实现中，`tools/watchdog/file_growth_watchdog.py` 的 `check_process()` 通过 `subprocess.run(["pgrep", "-f", pgrep])` 检测进程存活。
由于看门狗自身的命令行参数中含有 `--pgrep <PATTERN>`，在 Linux 等平台上，`pgrep -f` 默认读取全命令行参数且仅过滤 pgrep 命令自身，因此会匹配到**看门狗进程本身**（其命令行中包含 `<PATTERN>`）。
这导致在被监视进程死亡后，`pgrep -f` 仍能匹配到看门狗自己的 PID 并返回 rc=0，从而误报 `OK`，违背了防止“静默挂掉”的核心设计目标。

### 1.2 修复实现
在 [`tools/watchdog/file_growth_watchdog.py`](file:///Volumes/My%20Passport/Local-Migrations/mev-bot-work-20261004/wt-base-t1b-watchdog-20261019/tools/watchdog/file_growth_watchdog.py) 的 `check_process()` 中：
1. 将 `pgrep -f` 调用改为捕获标准输出文本：`subprocess.run(["pgrep", "-f", pgrep], capture_output=True, text=True)`。
2. 解析输出的 PID 列表，严格排除自身 PID（`os.getpid()`）与父进程 PID（`os.getppid()`）。
3. 仅当排除后的 PID 列表非空时，判定为存活（`OK`），并在 `detail` 中写出匹配到的有效 PID：`f"pgrep '{pgrep}' matched pid(s): {matched}"`。
4. 若排除后列表为空，判定为死亡（`DEAD`），并在 `detail` 中明确记录 `f"pgrep '{pgrep}' matched no process (DEAD)"`。

---

## 2. 修改文件清单

| 文件路径 | 修改说明 |
| :--- | :--- |
| [`tools/watchdog/file_growth_watchdog.py`](file:///Volumes/My%20Passport/Local-Migrations/mev-bot-work-20261004/wt-base-t1b-watchdog-20261019/tools/watchdog/file_growth_watchdog.py) | 修复 `check_process()` 中 `--pgrep` 自匹配缺陷，过滤 `os.getpid()` 与 `os.getppid()`，保持总行数 ≤ 200 行 |
| [`tools/watchdog/test_file_growth_watchdog.py`](file:///Volumes/My%20Passport/Local-Migrations/mev-bot-work-20261004/wt-base-t1b-watchdog-20261019/tools/watchdog/test_file_growth_watchdog.py) | 新增 `test_8_pgrep_does_not_match_self` 单测及集成测试，覆盖子进程真实运行与被监控子进程生命周期 |
| [`reports/base_t1b_20261019/W1_WATCHDOG_agy/REPORT_W1_FIX1_CN.md`](file:///Volumes/My%20Passport/Local-Migrations/mev-bot-work-20261004/wt-base-t1b-watchdog-20261019/reports/base_t1b_20261019/W1_WATCHDOG_agy/REPORT_W1_FIX1_CN.md) | 本返工报告 |

---

## 3. 代码行数验证

执行命令：
```bash
wc -l tools/watchdog/file_growth_watchdog.py
```

终端完整输出：
```text
     198 tools/watchdog/file_growth_watchdog.py
```
> 严格符合主体 ≤ 200 行要求（当前 198 行）。

---

## 4. 单测实现与验证

在 [`tools/watchdog/test_file_growth_watchdog.py`](file:///Volumes/My%20Passport/Local-Migrations/mev-bot-work-20261004/wt-base-t1b-watchdog-20261019/tools/watchdog/test_file_growth_watchdog.py) 中新增了单测 `test_8_pgrep_does_not_match_self`：
1. **真实子进程执行（无目标进程）**：生成包含唯一随机串的 token，启动真实子进程 `python3 tools/watchdog/file_growth_watchdog.py --once --pgrep <token> --alert-file <tmp>`。断言 alert-file 中产出了包含 `DEAD` 的 `ALERT` 告警，证明看门狗自身的命令行不会将自身识别为存活的目标进程。
2. **真实子进程执行（有目标进程）**：启动含该随机串的测试专属 `sleep` 子进程，再跑一次 `--once`，断言状态正常（无告警，`state-file` 中记录状态为 `OK`）。并在 `finally` 块中对该测试专属 `sleep` 子进程执行 `terminate()` 和 `wait()` 妥善清理。
3. **单元级过滤验证**：通过 mock `pgrep` 输出同时包含自身 pid、ppid 与外部 pid，断言自身及父进程 pid 均被精确过滤。

### 4.1 Pytest 验证输出

执行命令：
```bash
python3 -m pytest -q tools/watchdog/test_file_growth_watchdog.py
```

终端完整输出：
```text
.........                                                                [100%]
9 passed in 0.84s
```

### 4.2 详细测试列表输出

执行命令：
```bash
python3 -m pytest -v tools/watchdog/test_file_growth_watchdog.py
```

终端完整输出：
```text
============================= test session starts ==============================
platform darwin -- Python 3.13.2, pytest-8.1.1, pluggy-1.6.0 -- /Library/Frameworks/Python.framework/Versions/3.13/bin/python3
cachedir: .pytest_cache
rootdir: /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-base-t1b-watchdog-20261019
plugins: respx-0.22.0, anyio-4.9.0, asyncio-0.23.7
asyncio: mode=Mode.STRICT
collecting ... collected 9 items

tools/watchdog/test_file_growth_watchdog.py::test_1_file_continuous_growth_no_alert PASSED [ 11%]
tools/watchdog/test_file_growth_watchdog.py::test_2_stall_alert_marker_remind_and_recovery PASSED [ 22%]
tools/watchdog/test_file_growth_watchdog.py::test_3_file_missing_alert PASSED [ 33%]
tools/watchdog/test_file_growth_watchdog.py::test_4_heartbeat_stale_alert PASSED [ 44%]
tools/watchdog/test_file_growth_watchdog.py::test_5_process_dead_and_signal_safety PASSED [ 55%]
tools/watchdog/test_file_growth_watchdog.py::test_6_notify_cmd_failure_handling PASSED [ 66%]
tools/watchdog/test_file_growth_watchdog.py::test_7_state_file_resumption_no_duplicate_alert PASSED [ 77%]
tools/watchdog/test_file_growth_watchdog.py::test_self_heartbeat_and_cli_once PASSED [ 88%]
tools/watchdog/test_file_growth_watchdog.py::test_8_pgrep_does_not_match_self PASSED [100%]

============================== 9 passed in 0.89s ===============================
```

---

TASK_STATUS: DONE
