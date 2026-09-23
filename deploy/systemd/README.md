# ATS Capture Systemd User Unit 部署手册

本单元文件（`ats-capture.service`）用于在宿主机上由主审或运维人员以 `systemd --user` 模式常驻运行采集守护进程。

> [!CAUTION]
> **执行禁令**：根据 R13-B 通用规则与硬边界，**执行者禁止执行任何 `systemctl enable/start` 命令**。本文件仅作为交付物由外部主审独立审核与启动。

## 1. 单元特性

- **工作目录**：`/home/u00/Documents/ChatGPT/work/RH_ATOMIC_TURNOVER_SHADOW_v1.1`
- **启动程序**：`/usr/bin/python3 tools/capture_supervisor.py`
- **自动拉起机制**：`Restart=on-failure`，`RestartSec=30`。主动停机（磁盘低于 20GB 水位、连续 5 次失败、游标丢失）一律以 exit 0 退出，服务停下后不会被 systemd 重新拉起；仅在进程异常崩溃（非 0 退出码）时才由 systemd 在 30 秒后重启恢复。
- **速率约束**：内置校验官方 RPC 最小间隔 $\ge 5.0$ 秒（$\le 0.20$ req/s），配合 `monitor_head_lag.py`（$0.033$ req/s）确保出口 $\le 0.233$ req/s $\le 0.25$ req/s 硬限；轮次间强制等待 $\ge \max(\text{min\_interval\_ms}/1000, 10)$ 秒，失败指数退避（60s..900s）。
- **环境文件**：`EnvironmentFile=-%h/.config/ats/secrets.env`（前缀 `-` 表示文件不存在不阻断启动，官方公链 RPC 无需 API Key）。

## 2. 安装与启动命令（仅供主审审核后执行）

```bash
# 1. 创建 systemd user 配置目录
mkdir -p ~/.config/systemd/user

# 2. 复制单元文件到用户 systemd 目录
cp deploy/systemd/ats-capture.service ~/.config/systemd/user/

# 3. 重载 systemd 用户守护进程配置
systemctl --user daemon-reload

# 4. 启用开机/登录自启
systemctl --user enable ats-capture.service

# 5. 启动采集守护进程
systemctl --user start ats-capture.service

# 6. 查看运行状态与实时日志
systemctl --user status ats-capture.service
journalctl --user -u ats-capture.service -f
```

## 3. 停止与卸载命令

```bash
systemctl --user stop ats-capture.service
systemctl --user disable ats-capture.service
rm -f ~/.config/systemd/user/ats-capture.service
systemctl --user daemon-reload
```
