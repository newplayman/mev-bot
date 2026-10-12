# C033 journal 新终态 RECONCILED_NOT_ONCHAIN + 只读核对 CLI（执行器 codex t2-liq；只写代码+测试）

规格原文 = ART `ops/c2/liq/INBOX.md` 末节「C033 新任务（一级 2026-10-12T17:28Z）」第 1–5 条，逐条照做。以下为 c2 补充的验收要点：

- CLI 必须是只读的：只调用 eth_getTransactionByHash / eth_getTransactionReceipt / eth_getTransactionCount(pending|latest) / eth_blockNumber，不加载 key，不签名、不发送；Alchemy 认证只按文件路径引用，不打印。
- 写入只走受审的 append-only journal helper（与现有写法同一锁、fsync），不得原位改历史行；同一 (task_run_id, nonce) 已有 RECONCILED_NOT_ONCHAIN 时，再写要拒绝或做到幂等，二选一并写明。
- 证据字段（行内）：两端各自的 tx 与 receipt 查询结果（null）、查询 UTC 时间、当时块高、pending/latest、SEND_START 时间与间隔秒数、录制证据（文件路径 + sha256 + 搜索窗口 + 命中数 0，或现查结果）。
- 读取方一致性：r028_funds_path（ALLOWED 与终态判定）、c020_controller（unresolved 释放）、r046_runpack（预算 reducer）都要把新终态当作"未花费、nonce 已释放"，花费计 $0；并有测试证明预算账本不会把它当 UNKNOWN 卡住。
- 测试只用 fake RPC / 临时 journal；不写新机 shared journal，不 ssh。
- 交付时贴 4 组尾行：新增测试、tests/test_r011_send_prepare.py、tests/test_r028_trigger_runner.py、ops/c2/liq/tests/ -k 'not real_cadence'。
