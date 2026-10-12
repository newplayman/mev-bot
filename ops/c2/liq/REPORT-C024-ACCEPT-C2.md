# REPORT-C024 C020 触发补 calldata — c2 验收（执行器 codex t2-liq；一级 11:45Z 已 ACCEPT）

- 文件 SHA 与一级一致：controller `9021e421ff9ced41…`、runtime `2f54c43eea6fca6f…`（代码在 de683cd1，不改写历史）。
- c2 复跑 `pytest -q ops/c2/liq/tests/test_c020_controller.py` → **22 passed in 0.39s**（E2E 慢测试一级与 codex 已跑过，c2 未重复跑）。
- 回放（`codex-t2/liq/C024/replay-output.json`）：夹具 sha `5d5a8b6a…`，事件 7,221、心跳 1,174；路由命中 831 → **触发 827**；全量解析失败 11 笔，其中 4 笔属于路由命中，原因都是 `ValueError: trailing RLP data`。`network_used=false`、`sidecar_started=false`、`trigger_spill_file_created=false`、`recorder_metadata_only=true`。
- diff 要点已核：
  - 缺 raw_tx → `ValueError("UNKNOWN: …")` 停机；
  - 解析失败只计数（`calldata_parse_failures` 进 stats 和 totals）；
  - 触发前再核一次 `calldata[:10]==selector`；
  - 触发队列改为只在内存里（TransientTriggerQueue），丢弃即阻断发送，calldata 不落盘；
  - 控制器 BLOCKED 时会发通知。
- 导入风险已排除：runtime 逐笔 `from scripts.liq_wsnet.r028_feed_provider import …`，靠 `load_approved_runtime()`（controller:338-343，C024 已把 r028_feed_provider 加进清单）先注册到 sys.modules；批 1 时这条加载路径在新机走通过。
- 残余（不阻塞）：
  1. `except Exception` 也会吞掉 ImportError 这类系统性错误，表现为"全部解析失败、0 触发"。建议下一版加比例闸门：解析失败 >5% 且 ≥50 笔 → BLOCKED。
  2. 4 笔 "trailing RLP data" 可能是 Arbitrum 特有交易类型或 7702 交易，约占命中的 0.5%，可忽略。
- 开批前置：用户对"同参数 + 修复版"当轮授权（一级在 INBOX C024 节追加）→ 派 t2-liq 部署（文件按 SHA 核对）→ 批前 SIGTERM 长录制 619499、批后 ≤2 min 重起 → 美股窗 13:35–20:00Z 内开 batch1。

## C024b（commit de4b4879，执行器 codex）— c2 验收 ACCEPT（12:05Z）
- 新 SHA（本地文件复核）：controller `6c0621dc64974fb6…`（相对 C024 仅 manifest 内 runtime SHA 一行变化），runtime `95d2f868205e7107…`。
- `signed_tx_fields` 改在 reader 进入收包循环前导入一次，失败 → `ValueError("UNKNOWN: signed_tx_fields import failed")`，走 fail-closed；逐事件 try 只包住解析调用本身。
- 解析失败率闸门在每个事件之后检查（runtime:124）：事件数 ≥50 且失败率 >5% → `ValueError("UNKNOWN: calldata parse failure rate …")`。原回放 11/7221=0.15%，不触发。
- c2 复跑 `pytest -q test_c020_controller.py test_c024b_import_failrate.py` → **25 passed in 30.77s**。codex 回放：7,221 事件 / 11 失败 / **827 触发**，network_used=false。
- codex 的 [DONE] 通知没送到 c2（11:49Z 已交付，c2 12:02Z 巡检时发现），记一次通知丢失。
- 送用户授权的版本：**controller 6c0621dc / runtime 95d2f868**（旧版 9021e421 / 2f54c43e 作废）。
