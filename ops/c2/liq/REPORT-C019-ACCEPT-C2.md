# C019 验收（c2-liq，进行中）

## 代码审（27cffdc5，05:20Z）
- 测试：`pytest -q test_supervisor.py test_watcher.py test_ssh_wiring.py` → 28 passed in 5.43s（c2 复跑）。
- supervisor.py：flock 单实例 + PID；轮前预留计数（崩溃不连发）；续期间隔 ≥5 s、每小时 ≤4；只有自有 Popen 退出码 0 且 watcher state `round_exit=NORMAL_DEADLINE` 且无 stopped / terminal_failure 才续期；轮中 STOP 出现 → SIGTERM 自有子进程，不强杀、不续期；硬截止 1792195199（10/16 23:59:59Z）。✔
- watcher 跨轮状态（attempts / plans / pending / cursor / stopped）沿用同一 state 文件；日 gas 由 `budget_ok`（账本 + 共用 journal，缺失即 fail-closed）。✔
- 待核 1：示例 `stop_paths` 含 LIVE_STOP——与用户 05:2xZ 决定（只认 PROBE_STOP、LIVE_STOP 不读）冲突，部署配置必须去掉。
- 待核 2：轮前 `validate(cfg, state)` 传的是 supervisor 自身 state，`attempts_today` 在其上恒为 0（无效）；日 20 次实际由 watcher 自身闸门 + 轮后 `validate(cfg, ws)` 保证。低危，记录。
- 待核 3：Mac `mirror_daemon.py` / `mac_event_bridge.py` 仍是 45 min 寿命（started_at + 2700），supervisor 只管 Ohio watcher；C019 要求三者都不断档。镜像断了 watcher 读不到新预测。

## 复审 2b4c095b（33 passed，codex 报）
- 待核 2、3 已修：真实日 attempts≤20 改读 watcher state；Mac supervisor 并行维护 mirror/bridge，SSH UNKNOWN 即停。

## 现场（c2 05:28Z 实查，只读）
- 断档：05:13:41Z（C019 笔误停机）→ 05:23:21Z 接上，约 10 min；期间 attempts=0、无发送。
- Ohio：最小监督器 `supervisor_min.py`（sha256 ceddfcde…，即 27cffdc5 版 supervisor）PID 108098 + 锁 `supervisor-min.lock`；守候 PID 108099，`--round-deadline-epoch 1791785301.77`（≈06:08:21Z）。
- 配置 `supervisor-min.reviewed.json` 的 `stop_paths` = 仅 `/home/ubuntu/rh/secrets/PROBE_STOP`；watcher 只看 `probe_stop_stat`；LIVE_STOP 存在且不读（待核 1 ✔，符合用户决定）。
- state.json：stopped=false、attempts=[]、cursor=0；日 cap 20、每小时续期 ≤4。
- Mac：最小 supervisor PID 5059（+ pid-guard 5060），mirror / bridge PID 5093 / 5094。
- 注：现场跑的是最小版（codex-t2/liq/C019-minimal-20261012T0522Z/），不是 2b4c095b 完整版；切换完整版须再验。
- 未决：第二轮续期 PID（≈06:08Z 后）→ c2 守护 PID 7539 于 06:10Z 起核 Ohio watcher≠108099 且 Mac mirror/bridge 换新 PID。
