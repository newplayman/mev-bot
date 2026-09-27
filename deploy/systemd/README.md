# ATS / BSC Systemd User Unit 部署手册

本目录下的单元文件用于在宿主机上以 `systemd --user` 模式常驻/定时运行 RH 链与 BSC 链的采集、面板与运维脚本。**完整的分步操作命令（T0 盘点、O1 止血、O2 Ohio 部署、每一步的回滚）见 `deploy/R18_RUNBOOK_CN.md`**；本文件只汇总"哪个单元跑在哪台机器上"和单元本身的特性，不重复罗列每条命令。

> [!CAUTION]
> **执行禁令**：根据 R13-B 通用规则与硬边界，**执行者（编码 agent）禁止执行任何 `systemctl enable/start` 命令**。本目录下的单元文件仅作为交付物，由 U26D/Ohio 上的主审或运维人员（agy-cpa / Remote Control 会话）依据 `deploy/R18_RUNBOOK_CN.md` 独立审核与启动。

## 1. 单元 ↔ 主机对照表（R18-O1）

所有单元均为 `WorkingDirectory=%h/mev-bot`、`EnvironmentFile=-%h/.config/ats/runtime.env`（前缀 `-` 表示文件不存在不阻断启动）。`%h` 由 systemd 展开为该 Linux 账号的家目录（U26D 上是 `u00` 的家目录）。

| 单元文件 | 类型 | 主机 | 用途 |
|---|---|---|---|
| `ats-capture.service` | resident (simple) | U26D | RH 链（chain 4663）采集常驻监督进程，包装 `tools/capture_supervisor.py` |
| `ats-panel.service` | resident (simple) | U26D | RH 只读面板静态 Web 服务（`tools/serve_panel.py`，127.0.0.1:8788） |
| `ats-panel-refresh.service` + `.timer` | oneshot + 5min timer | U26D | 面板数据周期性刷新 |
| `rh-radar-hourly.service` + `.timer` | oneshot + hourly timer | U26D | RH 双池/跨池套利雷达，逐小时增量运行 |
| `stock-arb-radar.service` + `.timer` | oneshot + hourly timer | U26D | RH 股票代币套利雷达，逐小时增量运行 |
| `bsc-capture.service` | resident (simple) | U26D | BSC 前向采集常驻进程，包装 `tools/bsc_forward_capture.py --run`（R18-O1 新增） |
| `bsc-watchdog.service` + `.timer` | oneshot + 5min timer | U26D | BSC 采集外部只读健康检查（`tools/bsc_capture_watchdog.py`，R18-O1 新增） |
| `bsc-retention-sweep.service` + `.timer` | oneshot + daily timer | U26D | BSC 原始段保留期清扫（`tools/retention_sweep.py --apply`，只移动不删除，R18-O1 新增） |
| `ats-notify@.service` | oneshot template | U26D | 被其余单元的 `OnFailure=ats-notify@%n.service` 触发，写 `~/r14_artifacts/alerts.log`（R18-O1 新增） |
| `../../systemd/ats-radar.service` | resident (simple) | **不安装** | **已弃用**（见文件内头部注释：`radar_scheduler.run_cycle()` 无输入，产出空报告）；仅作历史记录保留，R18 runbook 不安装它 |

Ohio（ARM64 VPS）上跑的是 RH shadow runner（`tools/shadow/...`，由其他工程师在 PR #59 `r18/shadow-core` 及在其上 stacked 的 PR #60 `r18/shadow-c45` 上改动，本 PR 不涉及其代码，且部署只能在这两个 PR 都合并后进行——见 `deploy/R18_RUNBOOK_CN.md` §3.0 合并顺序），**以会话模式（每交易日 13:25–20:05 UTC）用前台/nohup 方式手动启停，不通过 systemd 常驻**——原因和确切启动参数见 `deploy/R18_RUNBOOK_CN.md` O2 一节；Ohio 上没有 solc，shadow runner 用 `--bytecode-dir`。

## 2. 关键单元特性

### ats-capture.service（RH 采集，U26D）

- **启动程序**：`/usr/bin/python3 -u tools/capture_supervisor.py`
- **自动拉起机制**：`Restart=on-failure`，`RestartSec=30`，`RestartPreventExitStatus=3`。
  - 主动停机中的**游标丢失**（`HALTED_CURSOR_LOST`）与**连续 5 次失败**（`HALTED_CONSECUTIVE_FAILURES`）仍然按设计以 **exit 0** 退出——`Restart=on-failure` 本来就不会在 exit 0 上重启，这两种情况需要人工介入，不需要额外配置。
  - **磁盘低于 20GB 水位**（`DISK_WATERMARK_EXCEEDED`）**从 R18-O1 起改为非 0 退出码**（`EXIT_DISK_WATERMARK_EXCEEDED = 3`，见 `tools/capture_supervisor.py`）。**光改退出码不够**：`RestartSec=30` 比 systemd 默认的 `StartLimitIntervalSec=10s` 长，每次重启都落在一个新的 10 秒计数窗口里，默认的 `StartLimitBurst=5` 永远数不到 5 次，服务会每 30 秒退出码 3、被拉起、再退出码 3，无限循环，**永远不会进入 `failed` 状态**，`OnFailure=ats-notify@%n.service` 也就永远不会触发——这是 Q1 审查发现的阻断项。修复：显式加 `RestartPreventExitStatus=3`，让 exit 3 直接跳过重启、单元立刻进入 `failed`，`OnFailure` 立刻触发一次，而不是安静地在磁盘水位上空转到没人发现。
- **速率约束**：内置校验官方 RPC 最小间隔 ≥ 5.0 秒（≤ 0.20 req/s），配合 `monitor_head_lag.py`（0.033 req/s）确保出口 ≤ 0.233 req/s ≤ 0.25 req/s 硬限；轮次间强制等待 ≥ max(min_interval_ms/1000, 10) 秒，失败指数退避（60s..900s）。
- **环境文件**：`EnvironmentFile=-%h/.config/ats/secrets.env`（官方公链 RPC 无需 API Key的历史文件，继续保留）叠加 `EnvironmentFile=-%h/.config/ats/runtime.env`（R18-O1 新增，统一的运行期配置：`SOLC_BIN`、`ATS_NOTIFY_CMD` 等）。

### ats-panel.service（RH 只读面板，U26D）

- **启动程序**：`tools/serve_panel.py --host 127.0.0.1 --port 8788`。
- **自动拉起机制**：`Restart=always`，`RestartSec=3`，`RestartPreventExitStatus=1`（R18-O1 Q1 审查补充）。`serve_panel.py` 只在"拒绝绑定非回环地址"这一静态配置错误上 `sys.exit(1)`——只要这条 `ExecStart` 不被改动就不会触发，但一旦触发，不加 `RestartPreventExitStatus=1` 的话每 3 秒都会用同样的参数再失败一次，永远到不了 `failed` 状态。加上之后 exit 1 直接进入 `failed`，`OnFailure` 立刻触发；exit 0（正常的 SIGINT/SIGTERM 优雅停机）不受影响，`Restart=always` 照常拉起。

### bsc-capture.service（BSC 采集，U26D，R18-O1 新增）

- **启动程序**：`--run --max-backfill-blocks 200 --min-free-gb 20.0 --http-address-batch 8`（`8` 已同时是代码默认值，见 `tools/bsc_forward_capture.py` 的 `DEFAULT_HTTP_ADDRESS_BATCH` —— PublicNode 的 `eth_getLogs` 地址数组 ≥10 必 403，见 `config/bsc_http_whitelist.toml`）。
- **`Restart=always`**（不是 `on-failure`）：采集本身没有"正常退出"这一说，任何退出都应该重启。
- **`KillSignal=SIGTERM` + `TimeoutStopSec=60s`**：SIGTERM 触发 `tools/bsc_forward_capture.py` 的优雅停机路径（关闭 gzip 流、fsync、原子 rename 封段），必须给够时间让它跑完，否则会被 SIGKILL 打断，制造截断的 `.sealed` 段（R18-O1 修复的根因）。
- **`OnFailure=ats-notify@%n.service`**。

### ats-notify@.service（R18-O1 新增）

- 由其余单元的 `OnFailure=ats-notify@%n.service` 实例化（`%n` 展开成失败单元的完整名字）。
- 追加一条记录（时间戳 + 单元名 + `systemctl --user status` 尾部）到 `~/r14_artifacts/alerts.log`；若 `runtime.env` 中设置了 `ATS_NOTIFY_CMD`，额外执行该命令（环境变量 `ATS_NOTIFY_UNIT`/`ATS_NOTIFY_ALERTS_LOG` 会传入）。
- 本身不带 `OnFailure=`，避免自我触发形成回路；`tools/ats_notify.py` 设计为永不抛异常、永远 exit 0。

## 3. 安装与启动命令（仅供主审审核后执行，完整版见 `deploy/R18_RUNBOOK_CN.md`）

```bash
# 1. 创建 systemd user 配置目录
mkdir -p ~/.config/systemd/user

# 2. 复制本目录下需要的单元文件（按第 1 节的对照表选择；不要复制
#    ../../systemd/ats-radar.service，它已弃用）
cp deploy/systemd/*.service deploy/systemd/*.timer ~/.config/systemd/user/
# 单独确认没有误拷贝已弃用的 ats-radar.service：
rm -f ~/.config/systemd/user/ats-radar.service

# 3. 重载 systemd 用户守护进程配置
systemctl --user daemon-reload

# 4. 校验单元文件语法（本容器内不可用时，至少人工核对一遍改动的字段）
systemd-analyze --user verify ~/.config/systemd/user/*.service ~/.config/systemd/user/*.timer

# 5. 启用并启动常驻服务、启用定时器（示例：ats-capture；其余单元同理，
#    完整清单和顺序见 R18_RUNBOOK_CN.md）
systemctl --user enable --now ats-capture.service
systemctl --user enable --now bsc-capture.service
systemctl --user enable --now bsc-watchdog.timer
systemctl --user enable --now bsc-retention-sweep.timer

# 6. 查看运行状态与实时日志
systemctl --user status ats-capture.service
journalctl --user -u ats-capture.service -f
systemctl --user --failed   # 应为空
```

## 4. 停止与卸载命令

```bash
systemctl --user stop <unit>
systemctl --user disable <unit>
rm -f ~/.config/systemd/user/<unit>
systemctl --user daemon-reload
```

回滚到某个具体改动之前的状态（例如某个单元的路径/OnFailure 修改）：见 `deploy/R18_RUNBOOK_CN.md` 每一步对应的"回滚"小节，不要凭记忆手工回退。
