# 交付报告：W1_WATCHDOG 独立外置看门狗

## 1. 任务概述与目标达成

本项目实现了与被监控进程完全解耦的外置看门狗 `tools/watchdog/file_growth_watchdog.py`，用于彻底防止研究/观测进程由于资源耗尽、连接断开或死锁而静默挂掉，避免数天无人发现的风险。

### 核心特性落实
1. **纯观察、绝不干预**：看门狗仅执行状态观测与告警输出，绝不向被监视进程发送除 `os.kill(pid, 0)` 以外的任何信号，绝不重启或杀死目标进程。
2. **纯 Python 标准库**：无第三方依赖，兼容 Linux (U26D, Python 3.14) 与 macOS 系统。
3. **极简轻量**：脚本主体代码共 **197 行**，严格控制在 **≤200 行** 限制内。
4. **旁路容错机制**：参考 `tools/ats_notify.py` 容错哲学，读写失败或外部 `--notify-cmd` 失败仅在 alert 文件中记录，绝不抛出未捕获异常或非零退出，主监控循环永不崩溃。
5. **状态驱动与节流去重**：
   - 状态转移告警：正常 → 异常触发 `ALERT`；异常 → 恢复正常触发 `RECOVERED`。
   - 持续异常按 `--remind-sec` 发送 `REMIND`，避免刷屏。
   - 异常时自动写入 `--stop-marker`（首条异常快照），恢复时**绝不删除**，交由人工处置。
   - 通过 `--state-file` 支持状态持久化与断点续跑，重启后不重复发送已发送过的 `ALERT`。

---

## 2. 交付文件清单

| 文件路径 | 说明 |
| :--- | :--- |
| [`tools/watchdog/file_growth_watchdog.py`](file:///Volumes/My%20Passport/Local-Migrations/mev-bot-work-20261004/wt-base-t1b-watchdog-20261019/tools/watchdog/file_growth_watchdog.py) | 看门狗主体实现（197 行） |
| [`tools/watchdog/test_file_growth_watchdog.py`](file:///Volumes/My%20Passport/Local-Migrations/mev-bot-work-20261004/wt-base-t1b-watchdog-20261019/tools/watchdog/test_file_growth_watchdog.py) | 单元与集成测试套件（覆盖全部 7 大场景及 CLI E2E） |
| [`tools/watchdog/README_CN.md`](file:///Volumes/My%20Passport/Local-Migrations/mev-bot-work-20261004/wt-base-t1b-watchdog-20261019/tools/watchdog/README_CN.md) | 详细技术文档与在 U26D 上使用 nohup / cron 运行示例 |
| [`reports/base_t1b_20261019/W1_WATCHDOG_agy/REPORT_W1_CN.md`](file:///Volumes/My%20Passport/Local-Migrations/mev-bot-work-20261004/wt-base-t1b-watchdog-20261019/reports/base_t1b_20261019/W1_WATCHDOG_agy/REPORT_W1_CN.md) | 交付验证报告 |

---

## 3. 代码行数验证

执行命令：
```bash
wc -l tools/watchdog/file_growth_watchdog.py
```

终端完整输出：
```text
     197 tools/watchdog/file_growth_watchdog.py
```
> 符合主体 ≤200 行要求。

---

## 4. 测试与验证执行

测试套件 [`tools/watchdog/test_file_growth_watchdog.py`](file:///Volumes/My%20Passport/Local-Migrations/mev-bot-work-20261004/wt-base-t1b-watchdog-20261019/tools/watchdog/test_file_growth_watchdog.py) 覆盖了以下场景：
1. **测试 1 (`test_1_file_continuous_growth_no_alert`)**：文件持续增长 → 无任何告警生成。
2. **测试 2 (`test_2_stall_alert_marker_remind_and_recovery`)**：文件停止增长超过阈值 → 触发一条 `ALERT` 并写入 `stop-marker`；继续停滞超过 remind 窗口 → 触发一条 `REMIND`；文件恢复增长 → 触发一条 `RECOVERED`，并断言 `stop-marker` 依然完整留存未被删除。
3. **测试 3 (`test_3_file_missing_alert`)**：被监控文件不存在 → 触发 `MISSING` 级别 `ALERT` 告警。
4. **测试 4 (`test_4_heartbeat_stale_alert`)**：心跳文件 mtime 过旧 → 触发 `STALE` 级别 `ALERT` 告警；更新心跳后触发 `RECOVERED`。
5. **测试 5 (`test_5_process_dead_and_signal_safety`)**：创建后台子进程，存活时无告警；子进程自然退出后 → 触发 `DEAD` 级别 `ALERT` 告警；并拦截跟踪系统调用，严格断言**从未向该进程发送过除 0 以外的任何信号**。
6. **测试 6 (`test_6_notify_cmd_failure_handling`)**：`--notify-cmd` 指定必定失败的命令（exit 42） → 看门狗主循环不中断、`alert-file` 中成功记录 notify 执行失败。
7. **测试 7 (`test_7_state_file_resumption_no_duplicate_alert`)**：`--state-file` 断点续跑测试 → 看门狗停止并重启后，加载上次状态，不会对已告警且未恢复的目标重复触发 `ALERT`。
8. **补充测试 (`test_self_heartbeat_and_cli_once`)**：CLI 命令行端到端运行，测试 `--once` 模式与 `--self-heartbeat` 更新机制。

### 4.1 Pytest 执行输出

执行命令：
```bash
python3 -m pytest -q tools/watchdog/test_file_growth_watchdog.py
```

终端完整输出：
```text
........                                                                 [100%]
8 passed in 0.48s
```

### 4.2 独立脚本执行输出

执行命令：
```bash
python3 tools/watchdog/test_file_growth_watchdog.py
```

终端完整输出：
```text
============================= test session starts ==============================
platform darwin -- Python 3.13.2, pytest-8.1.1, pluggy-1.6.0 -- /Library/Frameworks/Python.framework/Versions/3.13/bin/python3
cachedir: .pytest_cache
rootdir: /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-base-t1b-watchdog-20261019
plugins: respx-0.22.0, anyio-4.9.0, asyncio-0.23.7
asyncio: mode=Mode.STRICT
collecting ... collected 8 items                                                              

tools/watchdog/test_file_growth_watchdog.py::test_1_file_continuous_growth_no_alert PASSED [ 12%]
tools/watchdog/test_file_growth_watchdog.py::test_2_stall_alert_marker_remind_and_recovery PASSED [ 25%]
tools/watchdog/test_file_growth_watchdog.py::test_3_file_missing_alert PASSED [ 37%]
tools/watchdog/test_file_growth_watchdog.py::test_4_heartbeat_stale_alert PASSED [ 50%]
tools/watchdog/test_file_growth_watchdog.py::test_5_process_dead_and_signal_safety PASSED [ 62%]
tools/watchdog/test_file_growth_watchdog.py::test_6_notify_cmd_failure_handling PASSED [ 75%]
tools/watchdog/test_file_growth_watchdog.py::test_7_state_file_resumption_no_duplicate_alert PASSED [ 87%]
tools/watchdog/test_file_growth_watchdog.py::test_self_heartbeat_and_cli_once PASSED [100%]

============================== 8 passed in 0.46s ===============================
```

---

## 5. 约束遵从核查

- [x] **无删除操作**：严格遵循安全约束，代码及测试中未使用任何 `rm -rf`、`os.remove`、`shutil.rmtree`，测试临时目录由系统 tmp 自动管理。
- [x] **无网络与密钥操作**：不联网、不调用 ssh、不触碰任何敏感主机（如 18.188.1.151）或凭据文件。
- [x] **修改范围限制**：修改仅限于 `tools/watchdog/` 与 `reports/base_t1b_20261019/W1_WATCHDOG_agy/` 目录。
- [x] **无 git commit / push 操作**：工作区未做任何 commit 与 push。

---

TASK_STATUS: DONE
