unattended, do not ask Proceed. Execute the full task now; a plan alone is a failed delivery.

# C026 C006 watcher：入口字段缺失改为报警停机 + 输入活性超时报警（离线实现，不部署）

CWD/worktree：/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-c2liq-c006fix（分支 c2liq/c006fix）
只改：`ops/c2/liq/timed_autofire/watcher.py`、`ops/c2/liq/timed_autofire/test_watcher.py`，以及新增 `ops/c2/liq/timed_autofire/fixtures/`。
背景：REPORT-C025-C006-FIELD-AUDIT.md（同仓库 ops/c2/liq/）。规则（一级 11:00Z）：入口必需字段缺失必须报警停机，不得静默；会触发真实发送的路径，正例测试只能用真实数据 fixture，手写行只能作反例。

改动（watcher.py 净改动 ≤30 行）：
1. `eligible()`（约 175–179 行）：status 为 NEW 或 UPDATED、但 `ts_target` 或 `lead_s` 缺失、类型错误或无法转成 float 时，不再返回 `(False,"invalid timing fields")`，改为让调用方调用 `stop(cfg, state, "schedule row missing/invalid required timing fields: <pred_id>")`。实现方式可以是抛专用异常，也可以返回第三种状态；保持 CANCELLED、">25min"、"lead<3s" 的原语义不变（它们是业务过滤，不是字段缺失）。
2. 约 381 行：读到的行没有 `pred_id`（空或缺失）时 → `stop(cfg, state, "schedule row missing pred_id")`。`dryrun-` 前缀的行保持原来的忽略逻辑。
3. 输入活性：新增可选配置 `max_input_silence_s`（缺省 None = 关闭，以保持对现有已审配置的兼容）。设置后，若 mirror 文件的 mtime 和 size 超过该时长都没变化，写一条 `[ALERT] C006 schedule input silent >Ns` 事件，走现有通知或事件通道（不 stop，因为没有预测本身是合法状态），每轮最多报一次。
4. 不改：发送、签名、预算、计数、STOP 闸门、supervisor、mirror、bridge 的任何逻辑。

测试（test_watcher.py 新增；原 24 个测试必须全过）：
- 正例 golden fixture：在 `fixtures/c108_real_crossing_row.json` 放一行由真实链上夹具生成的预测行，内容如下（来自 c2 验收过的 C025 脚本，在 AMD c108 真实跨越 block 85816199 上用 shadow_monitor 函数生成）：
  `{"pred_id":"c108_5634b07c_1791719975_85816198","market":<见下>,"borrower":<见下>,"block_target":null,"ts_target":1791719975,"lead_s":1,"status":"NEW",...}`
  完整行请运行 `python3 -I "/Volumes/My Passport/Local-Migrations/codex-t2/c2liq/c025/out/c025_chain_check.py"`，从其 L1 输出中原样复制（或读 `/Volumes/My Passport/Local-Migrations/codex-t2/c2liq/c025/out/field_contract.json` 里的记录），在 fixture 中注明来源和 sha256。
  断言：原样（lead_s=1）→ 业务跳过 "lead<3s"，**不** stop；把 ts_target 平移到 now+60 并设 lead_s=60 → eligible。
- 反例（允许手写）：缺 ts_target → stop；lead_s="abc" → stop；缺 pred_id → stop；dryrun- 行 → 忽略、不 stop；CANCELLED → 跳过、不 stop；配置了静默阈值并模拟 mtime 超时 → 恰好 1 条 ALERT、不 stop；静默阈值为 None → 无 ALERT。

约束：不连网、不 ssh、不部署、不启动任何守候进程、不读任何 key 或 secrets。Do NOT use run_in_background / background shells; run everything in the foreground and finish. 不要 git push。完成后在 worktree 内提交：`git add ops/c2/liq/timed_autofire/watcher.py ops/c2/liq/timed_autofire/test_watcher.py ops/c2/liq/timed_autofire/fixtures/ && git commit -m "liq: C026 watcher fail-closed on missing fields + input silence alert"`。

交付：commit SHA；`python3 -m pytest -q ops/c2/liq/timed_autofire/test_watcher.py ops/c2/liq/timed_autofire/test_supervisor.py` 的输出尾行；watcher.py 的 diff 行数；新旧 watcher.py 的 sha256。写入 `/Volumes/My Passport/Local-Migrations/codex-t2/c2liq/c026/REPORT-C026.md`（≤25 行）。
