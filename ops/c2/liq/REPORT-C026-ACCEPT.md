# REPORT-C026 C006 watcher 缺字段报警停机 + 输入静默报警 — c2 验收（执行器 agy flash-medium + c2 小修）

- 分支 `c2liq/c006fix`（worktree wt-c2liq-c006fix）：agy `8995ec65` + c2 小修 `c6d8ee2d`。基线是新机现役 watcher.py sha256 `5940848c…`（与 C019 部署件相同）；新版 sha256 `5d1b643e…`。
- watcher.py 相对基线改动：+21 / −4 行。只改 `eligible()` 的错误码，以及 `process()` 的入口校验和静默报警；发送、签名、预算、计数、STOP 闸门、supervisor、mirror、bridge 均未改。
- 行为：
  - `ts_target` / `lead_s` 缺失或非法 → `stop("schedule row missing/invalid required timing fields: <pred>")`；
  - 缺 `pred_id` → stop；
  - 缺 `status` → stop（c2 补）；
  - `dryrun-` 行、CANCELLED、">25min"、"lead<3s" 保持原业务语义（不停机）；
  - 可选配置 `max_input_silence_s`（缺省 None，与现役配置兼容）：mirror mtime 超时或文件不存在 → 发一条 `[ALERT]`，不停机，输入恢复后才会再报。
- 测试：c2 复跑 `pytest -q test_watcher.py test_supervisor.py test_ssh_wiring.py` → **45 passed in 7.77s**。正例用 golden fixture `fixtures/c108_real_crossing_row.json`（由真实跨越 block 85816199 夹具经 shadow_monitor 函数生成，提前量 1 s 为推断值）；8 个反例为手写。
- 注意：
  - 一行坏数据就会让整个 C006 守候停机（按规则 fail-closed），需要人工复位；
  - 文件缺失在更早的 `read_complete_rows` 处已经 stop，所以静默报警里"文件不存在"这个分支属于冗余保护。
- 部署：交一级审 diff（`git -C wt-c2liq-c006fix diff 12d82d5c -- ops/c2/liq/timed_autofire/`），一级请用户授权后，由 codex 部署到新机（替换 watcher.py，配置是否加 `max_input_silence_s` 由一级定）。**目前未部署。**

## C026b 并入（STOP 检查重试 + ssh 复用；执行器 agy flash-medium，commit a78e074d）— c2 验收 ACCEPT
- `remote_probe_stop()`：最多 3 次、单次 ≤4 s、间隔 1 s、单调时钟总封顶 15 s；任一次 STOP 立即返回 STOP，CLEAR 立即返回 CLEAR；全部失败或输出非法 → UNKNOWN。三个守护共用 `ssh_mux_args()`：ControlMaster=auto / ControlPersist=600 / ControlPath=`~/.ssh/cm-c006-%C`（缺省开启；配 null 恢复旧 argv）。
- c2 复跑 `pytest -q ops/c2/liq/timed_autofire/` → **50 passed in 9.76s**。
- c2 实测（Mac OpenSSH 10.3p1 → 新机，只读 `echo`）：首连 2.25 s，复用后 0.49 / 0.51 s；`subprocess.run(capture_output=True)` 没有被后台 master 挂住；测试 master 已 `-O exit` 关掉。注意：冷连接 2.25 s 离旧版 ConnectTimeout 3 s 只差 0.75 s，这就是单次检查脆弱的根因。复用后新机 ssh 会话预计从约 33 次/分钟降到 ≤1 次/10 分钟（只在 master 过期后重建）。
- 合并版审核范围：`git -C wt-c2liq-c006fix diff 12d82d5c -- ops/c2/liq/timed_autofire/`（C026 + c2 小修 + C026b）。新 sha256：watcher `5d1b643e…`、supervisor `e23043b4…`、mirror_daemon `78e46094…`、mac_event_bridge `22df0784…`。
- 部署仍按一级 12:05Z：等 c2-gen 提前量结果定 C006 去留，之后一并交用户授权。
