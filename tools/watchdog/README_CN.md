# 独立外置文件增长与存活看门狗 (File Growth Watchdog)

## 1. 概述与设计理念

`file_growth_watchdog.py` 是一个与被监视程序**完全解耦**的外置监控工具。它专为长期无人值守的研究/观察任务设计，用于防止"进程静默死掉或死锁假死数天未被察觉"的情况。

### 核心设计原则
1. **纯观察、不干预**：只监控与告警，**绝不停止、重启或向被监视进程发送信号**（仅使用系统安全的 `kill(pid, 0)` 探测进程存活）。
2. **轻量与零外部依赖**：仅依赖 Python 标准库（兼容 Linux / U26D、Python 3.14 及 macOS），主体代码严格控制在 200 行以内。
3. **旁路告警容错**：借鉴 `tools/ats_notify.py` 容错哲学，文件读写失败或外部通知通道故障绝不导致看门狗崩溃退出，异常均安全记录在告警日志中。
4. **状态化去重与提醒**：
   - 状态变化时触发：正常 → 异常触发 `ALERT`；异常 → 恢复正常触发 `RECOVERED`。
   - 持续处于异常时按 `--remind-sec` 节流发送 `REMIND`，避免刷屏。
   - 支持通过 `--state-file` 保存检查位点与状态，看门狗重启后自动续跑且不重复触发 ALERT。
   - 异常触发时写入 `--stop-marker`（记录首条异常信息），全部恢复时**不删除**该 marker，交由运维人员确认排查。

---

## 2. 命令行参数

| 参数 | 类型 | 默认值 | 说明 |
| :--- | :--- | :--- | :--- |
| `--name` | 字符串 | `watchdog` | 被监控线路/任务标识，注入每条告警日志中 |
| `--pid` | 整数 | `None` | 被监视进程 PID，使用 `os.kill(pid, 0)` 探测存活 |
| `--pgrep` | 字符串 | `None` | 被监视进程的命令行模式串，使用 `pgrep -f` 探测存活 |
| `--watch-file` | 字符串 | `[]` | 监视数据文件增长，格式 `PATH:MAX_STALL_SEC`，可多次指定。停滞超限判定为 `STALL`，文件不存在判定为 `MISSING` |
| `--heartbeat` | 字符串 | `[]` | 监视心跳文件 mtime，格式 `PATH:MAX_AGE_SEC`，可多次指定。超时判定为 `STALE` |
| `--alert-file` | 路径 | `None` | 告警追加写入路径，一行一条 JSON 记录 |
| `--stop-marker` | 路径 | `None` | 任一检查首次进入异常时写入的文件路径（记录首条异常）；恢复时不自动删除 |
| `--state-file` | 路径 | `None` | 状态快照文件，保存各目标大小、增长时间与告警状态，支持看门狗重启续跑 |
| `--notify-cmd` | 命令字符串 | `None` | 告警行经 stdin 传入的外部通知命令。命令执行失败仅记入 alert-file，不中断主循环 |
| `--interval` | 浮点数 | `60.0` | 持续监控循环的轮询检查间隔（秒） |
| `--remind-sec` | 浮点数 | `1800.0` | 持续异常时的提醒间隔（秒），避免短时间内重复刷屏 |
| `--once` | 标志 | `False` | 仅执行单次检查后退出，便于配合 `cron` 定时任务使用 |
| `--self-heartbeat`| 路径 | `None` | 看门狗自身心跳文件路径，看门狗每次循环均会更新该文件 mtime 与时间戳 |

---

## 3. 告警格式规范

告警追加输出到 `--alert-file`（以及标准输出），每一行均为独立的 JSON 对象：

```json
{"ts_utc": "2026-10-19T15:40:00.123456+00:00", "name": "base_observer", "level": "ALERT", "check": "watch_file", "target": "/data/positions_liq.jsonl", "detail": "stalled for 920s > 900s (size 1024B)"}
```

### 字段说明
- `ts_utc`: ISO 8601 UTC 时间戳字符串。
- `name`: 由 `--name` 指定的线路/任务名称。
- `level`: 告警级别：
  - `ALERT`: 正常状态首次转为异常。
  - `REMIND`: 持续处于异常状态且超过 `--remind-sec` 后的定期提醒。
  - `RECOVERED`: 异常状态恢复为正常。
- `check`: 检查项类别：
  - `watch_file`: 数据文件大小/mtime 停滞或文件缺失。
  - `heartbeat`: 心跳文件超时或缺失。
  - `process`: 进程死亡（PID 不存在或 pgrep 未匹配到）。
  - `notify`: 外部通知命令执行失败记录。
- `target`: 检查目标（文件路径、`pid:12345`、`pgrep:pattern` 或通知命令）。
- `detail`: 详细状态描述（如停滞时长、当前大小、进程状态等）。

---

## 4. 在 U26D / Linux 上运行示例

### 场景：监控 Base Observer 进程与输入数据文件

假设被监视目标包括：
1. 进程命令行包含 `base_observer_runner.py`；
2. 数据文件 `/data/positions_liq.jsonl`（15分钟 = 900秒未增长即告警）；
3. 数据文件 `/data/morpho_events.jsonl`（15分钟 = 900秒未增长即告警）；
4. 心跳文件 `/data/observer_heartbeat.json`（5分钟 = 300秒未更新即告警）。

### 方式一：后台常驻进程（`nohup`）

在无 tmux 的 U26D 环境下，通过 `nohup` 启动后台守护循环：

```bash
nohup python3 tools/watchdog/file_growth_watchdog.py \
  --name base_observer \
  --pgrep "base_observer_runner.py" \
  --watch-file "/data/positions_liq.jsonl:900" \
  --watch-file "/data/morpho_events.jsonl:900" \
  --heartbeat "/data/observer_heartbeat.json:300" \
  --alert-file "/data/watchdog_alerts.log" \
  --stop-marker "/data/WATCHDOG_ANOMALY.marker" \
  --state-file "/data/watchdog_state.json" \
  --self-heartbeat "/data/watchdog_self_heartbeat.txt" \
  --notify-cmd "mail -s 'Watchdog Alert: base_observer' ops@example.com" \
  --interval 60 \
  --remind-sec 1800 \
  > /dev/null 2>&1 &
```

### 方式二：使用 `crontab` 定时调用（`--once`）

若不希望后台有常驻循环进程，可利用系统的 `crontab` 每分钟运行一次（带 `--once`），状态通过 `--state-file` 持久化，自动完成状态记忆与去重：

编辑 crontab (`crontab -e`)：
```cron
* * * * * python3 /path/to/tools/watchdog/file_growth_watchdog.py --once --name base_observer --pgrep "base_observer_runner.py" --watch-file "/data/positions_liq.jsonl:900" --watch-file "/data/morpho_events.jsonl:900" --heartbeat "/data/observer_heartbeat.json:300" --alert-file "/data/watchdog_alerts.log" --stop-marker "/data/WATCHDOG_ANOMALY.marker" --state-file "/data/watchdog_state.json" --self-heartbeat "/data/watchdog_self_heartbeat.txt" --notify-cmd "python3 /path/to/tools/ats_notify.py --unit watchdog_alert" >> /data/watchdog_cron.log 2>&1
```

---

## 5. 本地验证

运行测试套件（覆盖 7 大验证场景及 E2E CLI 运行）：

```bash
# 使用 pytest
python3 -m pytest -q tools/watchdog/test_file_growth_watchdog.py

# 或纯标准库运行
python3 tools/watchdog/test_file_growth_watchdog.py
```
