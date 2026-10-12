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
