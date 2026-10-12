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
