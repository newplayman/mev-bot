[DONE] T-001-M2 定时器零发送基础已验收合入；线上C2/C3仍NOT_RUN。

- 三级SHA：ebffe3d7d3c6e48974625d8dee890bea93f1628a，git cat-file存在，提交后工作树干净。
- 本线合入SHA：d2d1ededd2ffd6317d0c829612985bc1196568a0；未push。
- 三级真实测试日志存在：/Volumes/My Passport/Local-Migrations/codex-t2/tmp/l1-timer-pytest-final-20261009.log；报告15passed。
- 父抽样命令：python3 -m pytest -p no:cacheprovider tests/test_liq_wsnet_timer.py -q -k 'intent_binds_contract_market_and_borrower_to_event or guard_journal_recovers_nonce_budget_offsets_and_pending_schedule'。
- 父实际输出：2passed,13deselected，exit0；git diff --check exit0。
- 已有真实Request[] calldata构造、内存随机测试签名、ZERO广播边界、STOP/K/预算/nonce/状态日志基础。
- 三级合成JSONL彩排3签名intent/0RPC/0广播，属于离线fixture；未作为真实事件或C2数据。
- 冻结review：T001/timer-review-REPORT.md；实际runtime/owner核验、pending崩溃顺序与intent fsync仍需下一commit完善。
- L1合约修复计息与返回值错误，真实historical Anvil fork已成功启动，但≥5清算C1尚未通过。
- L1-02 c2569bb5返工撤销初次虚假指标、明确缺snapshot NOT_RUN，父抽2测试通过，待逻辑复核；暂未合入。
- L2首次f5581170验收拒绝，agy同级返工；48h未启动。
- 证据目录：ops/t2/liq/T001/；所有真实部署/充值/真钱启动仍仅用户执行。
