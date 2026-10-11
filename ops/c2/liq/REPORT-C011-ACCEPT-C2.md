# REPORT-C011-ACCEPT-C2（c2-liq 验收 feed 闸门 mock 沙盒，顾问条件②③，2026-10-11T22:3xZ）

结论：**接受**（agy defd746c，分支 c2liq/feedguard-mock，基于 tier1/feed-guard 6ea9f29a；未合入 ART，供一级采纳到 feed-guard 分支）。
- 复跑：`cargo test`（rust_liq_feed）17 passed；`pytest tests/test_feed_guard_mock.py tests/test_feed_conn_guard.py` 58 passed（16 s）。
- 只连本机：mock `bind(("127.0.0.1", 0))`（tests/test_feed_guard_mock.py:85），测试文件无真实 feed 地址。
- 场景 × 结果（每场景 Rust 子进程均 1 次连接，无内部重连）：(a) 101 后断开 → failures+1、退避、不 ban；(b) 101 后 RST → 同；(c) 429 → `record_ban`、此后 0 次（比原规格"按 Retry-After 退避"更严，符合"4xx 永久停"）；(d) 403 → ban；(e) Cloudflare 挑战页 → ban；(f) 正常推流后关闭 → 正常消费不 ban；(g) kill switch（以 `record_ban("EMERGENCY_KILL_SWITCH_STOP")` 实现）→ 0 次新连接。并发 ≤1（第二个报 concurrent）、每小时第 7 次报 rate_cap。
- 条件③：ws.rs 握手加 `User-Agent`，默认 `rh-feed/1.0`，可由参数或 `FEED_USER_AGENT` 覆盖，单测覆盖（**最终字符串请一级定**）。
- 与"≤1 次 / 5 min"的差异：闸门默认 `BACKOFF_BASE_SECONDS=30`（30/60/120/240 s，连续失败 3.5 min 内可达 4 次）。改动只加了环境变量 `FEED_GUARD_BACKOFF_BASE_SECONDS`（设 300 → 300/600/600 s），**默认值未改**——部署时必须设 300，或由一级把默认值改为 300（建议后者，免漏设）。
- 未提交：`rust_liq_feed/target/`、`out/r046/`（构建产物，留在工作树不入库）。
