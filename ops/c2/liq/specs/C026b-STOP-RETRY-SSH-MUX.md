unattended, do not ask Proceed. Execute the full task now; a plan alone is a failed delivery.

# C026b C006 Mac 侧：STOP 检查重试 + ssh 连接复用（离线实现，并入 C026，不部署）

worktree：/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-c2liq-c006fix（分支 c2liq/c006fix，已有 C026 提交 8995ec65 + c6d8ee2d，在其上继续）
只改：`ops/c2/liq/timed_autofire/supervisor.py`、`mirror_daemon.py`、`mac_event_bridge.py`、对应 `test_*.py`、`*.example.json`。

背景（一级 12:05Z）：Mac 监督器 11:49:59Z 因一次远程 STOP 检查超时（`supervisor.py:66-76`：单次 ssh，ConnectTimeout=3，subprocess timeout=4）判 UNKNOWN，fail-closed 停机。新机 sshd 日志显示停机前约 33 个 ssh 会话/分钟（停机后 1 个/分钟），来源是这三个守护：每 1–2 s 各自新开一个 ssh（`mirror_daemon.py:54`、`mac_event_bridge.py:53`、`supervisor.py:67`）。新机是实盘机，ssh 抖动本身就是风险。

改动：
1. `remote_probe_stop()`：最多 3 次尝试，每次 ConnectTimeout=3、subprocess timeout=4，两次之间 sleep 1 s，总时长 ≤15 s（用单调时钟封顶）。任一次得到明确的 STOP 或 CLEAR 就立即返回；3 次都失败或输出非法才返回 `(None, "remote STOP check UNKNOWN")`。STOP 语义不变：只要有一次返回 STOP 就是 STOP。
2. ssh 连接复用：三个守护的 ssh argv 统一加 `-o ControlMaster=auto -o ControlPersist=600 -o ControlPath=<cfg["ssh_control_path"]>`。`ssh_control_path` 是新增可选配置，缺省 `~/.ssh/cm-c006-%C`（路径要短，避免 Unix socket 104 字节上限；不要放在外置盘）。配置为 null 时关闭复用，保持旧行为（兼容现役配置）。建议抽一个共用的小函数生成 ssh 前缀参数，三处复用；不要改 BatchMode、-i、-T 等现有参数和 ConnectTimeout 语义。
3. 不改：轮询间隔、round deadline、预算或计数、STOP 路径、watcher.py（C026 已改）、任何发送逻辑。

测试（monkeypatch subprocess.run，不真的 ssh）：
- STOP 检查：失败、失败、CLEAR → CLEAR；超时×3 → UNKNOWN 且总耗时 ≤15 s（用假时钟或 sleep 打桩断言）；失败、STOP → STOP；输出 "garbage"×3 → UNKNOWN。
- argv：复用开启时，三个守护的 ssh argv 都含 ControlMaster/ControlPersist/ControlPath，且 ControlPath 来自配置；复用关闭（null）时与旧 argv 逐元素相同。
- 原有测试全过：`python3 -m pytest -q ops/c2/liq/timed_autofire/`。

约束：不连网、不 ssh、不部署、不启动任何守护进程、不读 key 或 secrets。Do NOT use run_in_background / background shells; run everything in the foreground and finish. 不要 git push。提交：`git add` 上述具体文件，message `liq: C026b STOP-check retry + ssh ControlMaster multiplexing`。

交付：`/Volumes/My Passport/Local-Migrations/codex-t2/c2liq/c026/REPORT-C026b.md`（≤20 行）：commit SHA、三个文件的新 sha256、diff 行数、pytest 尾行。
