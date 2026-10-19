# RH Morpho Shadow Observer v3 用户操作与运维指南

本文档提供由用户执行的 **一条常驻启动命令**、运行状态监控命令、健康检查命令及安全停止命令。
所有命令均使用远端绝对路径，避免环境依赖与路径歧义。

---

## 1. 一条命令常驻启动（用户执行）

> **注意**：按照审计安全硬线约束，AI 助手已严格禁止自行以 daemon 模式启动常驻进程。请用户在远端 `amd-mi50` 主机终端执行以下单条命令：

```bash
setsid nohup nice -n 10 python3 /data2/rh_morpho_shadow_v3_20261019/rh_shadow_observer_v3.py --daemon >> /data2/rh_morpho_shadow_v3_20261019/daemon_stdout.log 2>&1 < /dev/null &
```

### 命令参数说明
- `setsid`：创建新的会话脱离终端控制，防止 SSH 断开导致进程退出。
- `nohup`：忽略 SIGHUP 信号。
- `nice -n 10`：降低 CPU 调度优先级，确保不抢占系统关键节点资源。
- `--daemon`：开启长期常驻观测模式。
- `>> /data2/.../daemon_stdout.log 2>&1 < /dev/null &`：重定向标准输入输出并置于后台运行。

---

## 2. 状态查看命令

### 2.1 检查进程存活状态
```bash
ps -eo pid,ni,rss,args | grep rh_shadow_observer_v3.py | grep -v grep
```

### 2.2 查看实时运行日志
```bash
tail -f /data2/rh_morpho_shadow_v3_20261019/observer.log
```

### 2.3 查看检查点与核心指标
```bash
jq '{last_scanned_block, cycles_completed, total_rpc_calls, active_predictions_count, dust_filtered_count, head_timing_stats}' /data2/rh_morpho_shadow_v3_20261019/checkpoint.json
```

### 2.4 查看最新首块到达延迟统计 (HeadTiming)
```bash
tail -n 10 /data2/rh_morpho_shadow_v3_20261019/head_timing.jsonl
```

### 2.5 查看前向清算捕获与快车道记录
```bash
# 查看前向捕获的真实清算事件
tail -n 10 /data2/rh_morpho_shadow_v3_20261019/forward_events.jsonl

# 查看快车道 (HR < 1.005) 状态跃迁
tail -n 10 /data2/rh_morpho_shadow_v3_20261019/fastlane.jsonl

# 查看捕获落盘的边界窗口压缩包
ls -lh /data2/rh_morpho_shadow_v3_20261019/forward_windows/
```

### 2.6 查看警报与异常
```bash
test -f /data2/rh_morpho_shadow_v3_20261019/alerts.jsonl && cat /data2/rh_morpho_shadow_v3_20261019/alerts.jsonl || echo "无警报记录"
```

---

## 3. 安全停止命令

程序内置了信号捕获器，收到 `SIGTERM` 或 `SIGINT` 时会自动退出所有循环并原子生成 `STOP` 文件：

```bash
pkill -TERM -f "rh_shadow_observer_v3.py"
```

停止后可确认 STOP 标记文件：
```bash
cat /data2/rh_morpho_shadow_v3_20261019/STOP
```
