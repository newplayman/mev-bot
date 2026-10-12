# C033 journal 新终态 RECONCILED_NOT_ONCHAIN + 只读核对 CLI（执行器 codex t2-liq；只写代码+测试）

规格原文 = ART `ops/c2/liq/INBOX.md` 末节「C033 新任务（一级 2026-10-12T17:28Z）」第 1–5 条，逐条照做。以下为 c2 补充的验收要点：

- CLI 必须是只读的：只调用 eth_getTransactionByHash / eth_getTransactionReceipt / eth_getTransactionCount(pending|latest) / eth_blockNumber，不加载 key，不签名、不发送；Alchemy 认证只按文件路径引用，不打印。
- 写入只走受审的 append-only journal helper（与现有写法同一锁、fsync），不得原位改历史行；同一 (task_run_id, nonce) 已有 RECONCILED_NOT_ONCHAIN 时，再写要拒绝或做到幂等，二选一并写明。
- 证据字段（行内）：两端各自的 tx 与 receipt 查询结果（null）、查询 UTC 时间、当时块高、pending/latest、SEND_START 时间与间隔秒数、录制证据（文件路径 + sha256 + 搜索窗口 + 命中数 0，或现查结果）。
- 读取方一致性：r028_funds_path（ALLOWED 与终态判定）、c020_controller（unresolved 释放）、r046_runpack（预算 reducer）都要把新终态当作"未花费、nonce 已释放"，花费计 $0；并有测试证明预算账本不会把它当 UNKNOWN 卡住。
- 测试只用 fake RPC / 临时 journal；不写新机 shared journal，不 ssh。
- 交付时贴 4 组尾行：新增测试、tests/test_r011_send_prepare.py、tests/test_r028_trigger_runner.py、ops/c2/liq/tests/ -k 'not real_cadence'。

## C033b（一级 17:50Z 退回，审核 ops/c2/liq/C033-TIER1-REVIEW.md）—— 必修两项
1. **PRE_ARM_DRAIN 不在真实 journal 的 ALLOWED（阻断级）**：
   - 加入 `scripts/liq_wsnet/r028_funds_path.py:206` 的 ALLOWED；
   - 新增**真实 journal 集成测试**：runner + `AsyncAppendOnlyJournal(AppendOnlyJournal)` + 带 `arm_sequence` 的触发源，断言 ARM 成功且 PRE_ARM_DRAIN 行落盘；
   - 新增**静态守卫测试**：runner / controller 里每个写入 R028 journal 的 status 字面量都 ∈ `AppendOnlyJournal.ALLOWED`；
   - 确认 r011 的 INVALID / LOSS_ACK / ROUND_INVALID_SETTLED 只写 r011 `SafetyJournal`，不进 R028 journal（确认即可，不改）。
2. **录制证据覆盖校验**（`reconcile_not_onchain.py:53-86`）：
   - 接受多个 `--recording`；
   - 证据行列出每个文件和合并后的覆盖：首 / 末 `recv_wall_ns`、行数、窗口内相邻记录最大间隔；
   - **c2 定值：N = 20 s，G = 2.0 s**——必须连续覆盖 `[SEND_START − 5 s, SEND_START + 20 s]`，且窗口内相邻记录最大间隔 ≤ 2.0 s，否则 fail-closed（不写、退出非零）。
   - 依据：C031 批次录制 `feed-20261012T16-0000.jsonl.gz`（2,598 行）覆盖 SEND_START −7.4 s ~ +29.9 s，窗口内最大间隔 0.296 s、p99 0.125 s；sequencer 收下的交易 1–2 s 内会出现在 feed，20 s 留足余量；G 取实测最大间隔约 7 倍。
   - 测试：正例用这份真实录制（应 PASS）；反例包括窗口前缺口、窗口后缺口、窗口中人为挖掉 >2 s、只给不相干的文件——都必须 fail-closed。
3. 回归与交付同前：贴尾行（新测试、r011、r028、ops/c2/liq/tests -k 'not real_cadence'）；报告追加到 `ops/c2/liq/REPORT-C033.md` 的 C033b 节，写明新 SHA 和 N / G。只改代码与测试。
