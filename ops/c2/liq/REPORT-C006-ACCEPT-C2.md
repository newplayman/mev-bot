# REPORT-C006-ACCEPT-C2（c2-liq 验收 codex C006，2026-10-11T20:2xZ）

结论：**部分接受（代码 + 被动部署 PASS）；真实空跑 / 启动值守未做，被两个外部闸门挡住，需一级 / 用户决定**。
- 代码（分支 liq/c006-timed-autofire，f8e7f943 + 报告 d83e0301；`wt-liq-c006-timed-autofire/ops/c2/liq/timed_autofire/`）：c2 本地复跑 `test_watcher.py` **23 passed**。核对关键约束（watcher.py 行号）：CANCELLED 不触发、仅 NEW/UPDATED（171–176）；>25 min 不触发、lead<3 s 跳过（181–184）；单次 timeout = min(1800, ts_target−now+180)（203）；每次 max_triggers=1（249）；PROBE_STOP 在生成配置前 / 派发前 / spawn 前三处检查（213/271/398）；日 ≤20 次（274）；flock 互斥（394/422）；UNKNOWN / 非零退出 / 无结果即停并 [BLOCKED]（306–333）；镜像 inode 变化即停（80–89、353）；日 $1 / 10-16 前累计 $3 预算（149–164）。命令以 argv 列表调用、无 shell、参数不含密钥；全部交付文件 key3/Bearer 命中 0。
- 接线：make_config_argv = c2 已两次预飞 PASS 的 `probe-timed-06151d32-20261011T1900Z/make_timed_config.py`（canonical = key3 bearer_file）；runner = 同目录 06151d32，accepted SHA 99f9b550…；ledger / target-pool 证据与 C005 一致。
- 新机部署：`~/ohio_research/c006-timed-autofire/`，watcher / mirror_daemon / mac_event_bridge SHA 与本地一致（0486be17 / e4de025b / 2aeb1b74）；**无 watcher 进程**，无锁文件、无 events（未启动，符合"先验收再启动"）。
- 未完成（不是 codex 缺陷，是外部闸门）：
  1. `~/rh/secrets/PROBE_STOP` 存在（0 字节，**2026-10-05 05:34** 创建，随实例迁移带来；同目录还有 LIVE_STOP 10-05 12:04）。runner 06151d32 自身不读该文件；它很可能属于 RH 实盘 engine / 其他探针系统。C006 按"存在即不发"连配置生成与预飞都没跑。**移走与否须一级 / 用户决定**（c2 不动）。
  2. 时刻表源：Mac `onchain-research-data/gen/c108/predicted_times.jsonl` 尚不存在（C109 无预测，HF 1.06）；新机 → AMD 100.107.67.17 只读 SSH 认证失败（codex 未私加 key，正确）。需决定：给新机发一个 AMD 只读 key（限 rsync 该文件），或沿用 codex 的 Mac event bridge（Mac→新机推送）。
- 已有替代证据：c2 C005 已用同一 make_timed_config + runner 跑出两次只读 PREFLIGHT_PASS（run-preflight-1/2），但那不是经 watcher 的端到端空跑。
- 建议：一级决定 ①② 后，由 codex 用 2 行 `dryrun-` FAKE 时刻表跑 watcher 到预飞 PASS（不加 --live）再启动值守；c2 复验 PID / 锁 / 首个事件。

## 补充（一级 20:3xZ 裁决后，c2 待命部署核查）
- 一级裁决：PROBE_STOP 待用户本人确认，保持原样、watcher 不启动；时刻表源 = Mac 事件桥推送（不给新机发 AMD key）；镜像器与桥先部署待命。
- 待命状态：镜像器 / 事件桥文件已在 Mac 工作树（py_compile PASS），**未启动**——两者 max_runtime 2700 s，源文件尚不存在，现在启动只会 45 min 后空退；按 RUNBOOK 模板在用户确认后与 watcher 一起启动。
- **发现缺陷（启动前必修，交 codex）**：`mirror.example.json` / `bridge.example.json` 的 ssh 目标 `ubuntu@18.188.1.151` 未带 `-i ~/.ssh/aws-rh.pem`，Mac `~/.ssh/config` 也无该主机条目；实测 `ssh -o BatchMode=yes ubuntu@18.188.1.151` → `Permission denied (publickey)`。需在两个守护的 ssh 调用中加 `-i /Users/bendu/.ssh/aws-rh.pem`（或配置项 ssh_args），并补一条测试；c2 不改用户 ssh 配置。
