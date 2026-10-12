unattended, do not ask Proceed. Execute the full task now; a plan alone is a failed delivery.

# C031 C020 batch1 实跑（2026-10-12 16:16Z 约 40 s）离线诊断：57 TRIGGER_STALE + 1 UNKNOWN（只读，20 分钟内交付）

DATA = /Volumes/My Passport/Local-Migrations/codex-t2/c2liq/c031/data（已从新机拷来，密钥路径已脱敏）
- `timed-journal.jsonl`：共享 journal（158 行；本批是第 92 行之后、task_run_id 含 c020 / 16:1x 的行）；
- `controller.log`（Traceback：runner `_recover` → "canonical outcome UNKNOWN; nonce remains reserved"）；`notify-spool.jsonl`；`production-preflight.json`；
- `feed-20261012T16-0000.jsonl.gz`（本次批次自己录到的 feed 元数据：seq / recv_wall_ns / recv_monotonic_ns / tx_hash / to / selector）；`r046-sidecar.log`；`r046-segment-0001.json`；
- `configs-redacted.json`（controller 与 fund 配置）；
- `src/`：新机上的不可变 runner 源码（`r028_trigger_runner.py`、`r011_send_prepare.py` 等）。

问题：
1. **57 个 TRIGGER_STALE**：在 `src/r028_trigger_runner.py` 中找到 `stale_reason()`（约 254–274 行）及其调用点，写出阈值（age_ns、seqdiff 等）和判据（file:line）。从 journal 中每个 STALE 行取 stale_reason / age_ns / seqdiff / event_seq / latest_seen_seq / trigger_recv_mono_ns，给出分布（min / p50 / max）和时间线：第一个事件到达距 feed 连接建立（录制首条记录）多少 ms；STALE 是否集中在连接后最初几秒。判断这是"连接时的历史积压"（seq 远小于 head，或 recv 时间扎堆），还是"判定用错了时钟"（例如 wall 与 monotonic 混用），抑或两者都有。用录制文件里的 seq 与 recv 时间佐证。
2. **那 1 笔 UNKNOWN**：从 journal 取该 nonce（256）的全部行（TRIGGER / SIGNED / SEND_START / 之后各行），列出 send_errors、route、result、tx_hash、raw_hash、timestamps 原文。在 `src/` 中找到 route_send 的实现（发送 HTTP、解析响应、超时处理）和 `_recover()`（约 965 行），写清楚：什么情况下记为 UNKNOWN；journal 里能否看出 rh_official 的 HTTP 响应（返回 hash / 错误体 / 超时）；若 journal 没记，明确写"未记录"，并指出代码哪一行丢掉了响应体。
3. **在本批录制里搜这笔 tx 的 hash**（全量 gz 文件，tx_hash 字段，大小写不敏感）：找到 / 未找到。
4. **修复方案**（只写方案，不改代码）：陈旧判定改用"feed 序号 / 块号相对当前 head 的差"代替时间戳，给出建议阈值和改动位置（file:line，≤15 行描述）；以及 route_send 应记录哪些字段（HTTP 状态、响应体前 512 字节、耗时、异常类）。

约束：不连网、不 ssh、不读任何 key；只在 OUT 写；不改仓库。Do NOT use run_in_background / background shells; run everything in the foreground and finish. 数字必须来自数据或代码，不知道写 UNKNOWN。
OUT = /Volumes/My Passport/Local-Migrations/codex-t2/c2liq/c031/out/
交付：`c031_analyze.py`（可复跑）、`REPORT-C031.md`（≤40 行，含 file:line 证据）。
