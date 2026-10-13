# c2-liq：T-033 验收 + 04:42Z 激活 BLOCKED 根因（2026-10-13T04:5xZ，只读）

## T-033：ACCEPT（c2 抽查）
- 在新机上核对 SHA：新 controller config `444c6819fd9f78dd…`、fund config `c51bc11dfaa43246…`，与报告一致。
- 所有路径键已逐个核实：`feed_lock_path=/home/ubuntu/ohio_research/liq-feed.lock`，`wallet_lock_path=/home/ubuntu/ohio_research/probe-wallet.lock`，均为生产锁；fund / record_root / preflight / notify 四个键指向独立目录 `c020-t033-20261013T0427Z/`。
- 30/30 闸、20/20 rh_official 采用报告数值（REPORT-T033.md）。

## 04:42Z 激活结果（用户授权，codex 执行）
- `controller-activate.stdout.log` 内容为 `{"status":"BLOCKED","reason":"shared C006/C020 budget or journal UNKNOWN: RunnerError","sender_status":"UNARMED"}`。
- 未连 feed，未签名，未发送。共享 journal 仍为 174 行，无新增行；nonce 预期不变，仍为 257。
- **副作用**：外部长录制（1464075/76/78、feed 1664649）已按授权第④步停掉；controller 退出前没有接管录制，`recording/` 目录不存在。04:43Z 起新机**没有任何录制**。codex 正按第④步恢复长录制（t2-peek 04:5xZ）。

## 根因（已证实）
- `c020_controller.py:633` 调用 `validate_budget_ledger(shared_budget_ledger_path, …)`。
- `r028_trigger_runner.py:1367` 要求 `through_utc == f"{utc_today}T00:00:00Z"`，否则抛出 RunnerError："complete dated carry-in ledger unavailable"。
- live config 里的 `shared_budget_ledger_path=/home/ubuntu/ohio_research/c020-t027-20261012T1948Z/output/budget-ledger.json`，其 `through_utc=2026-10-12T00:00:00Z`（文件 mtime 为 10/12 19:46Z）。跨过 UTC 零点后，这个账本必然失效。
- 演练为什么没测出来：`--rehearse` 每次都在暂存目录重建账本。`r-v3-preflight/budget-ledger.json` 的 `through_utc=2026-10-13T00:00:00Z`，两边 cumulative 一致（0.0627742…），所以 30 闸全过。与 T-026 / T-032 属同一类缺陷：演练路径和 live 路径读的不是同一份文件。

## 建议（交一级定，c2 不对 codex 下开批指令）
1. 每次激活前（同一 UTC 日内），用同一账本生成器把生产 `shared_budget_ledger_path` 重建到当天零点，记录 SHA，并逐字段核对 cumulative 与 carry SHA。
2. 演练加一闸：直接对 live config 里的 `shared_budget_ledger_path` 原文件调用 `validate_budget_ledger`（只读，不重建），失败就判演练 FAIL。
3. 授权原文的第④步需要补一条兜底：controller 在接管录制之前就 BLOCKED 时，立即恢复外部长录制。
