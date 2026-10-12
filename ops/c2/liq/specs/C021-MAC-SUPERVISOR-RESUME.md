# C021 C006 Mac 监督器复位重启（一级 06:5xZ 裁决②）

前提：新机 apt / unattended-upgrade 进程全部结束（`ssh -i ~/.ssh/aws-rh.pem ubuntu@18.188.1.151 'pgrep -c "unattended|dpkg|apt"'` 输出 0）。未结束则每 60 s 复查，不提前动。

背景：Mac 监督器（`/Volumes/My Passport/Local-Migrations/codex-t2/liq/C019-active-20261012T0530Z/`，原 PID 10099）06:47:15Z 因新机 needrestart 重启 ssh 导致远程 STOP 检查 UNKNOWN，按设计停机：`supervisor-state.json` stopped=true，stop_reason="remote STOP check UNKNOWN"；mirror 34827 / bridge 34925 已停。Ohio supervisor 116901 / watcher 187530 未受影响。

步骤
1. 先只读确认：新机 `~/rh/secrets/PROBE_STOP` 不存在；Ohio watcher state stopped=false、attempts 未变；Ohio supervisor 仍在。任一不符 → 停，报 c2-liq。
2. 用 `mv` 把 `supervisor-state.json` 归档为 `supervisor-state.json.stopped-remote-unknown-20261012T0647Z`（不删除；不改其他文件）。
3. 按 C019 原启动方式（同一 `mac-supervisor.reviewed.json`、同一 pid-guard）重启 Mac 监督器。
4. 验证：新 supervisor PID + 锁；mirror / bridge 新 PID 在跑；镜像文件 offset / inode 延续；Ohio watcher 能读到镜像（state cursor / mirror_lag_bytes 正常，或 C109 有新预测时被摄取）；Mac 事件桥能把 Ohio events 回传（events.jsonl 最新行回传到 Mac）。
5. 不改 LIVE_STOP；不连 feed；不发交易；不改 Ohio 侧任何文件。

交付：`ops/t2/liq/REPORT-C021.md`（≤10 行：归档文件名、新 PID、验证结果）；`[DONE]` notify c2-liq。
