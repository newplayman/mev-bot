[DONE] T497 冒烟后只读复核已实际派；CLI成功仍rc2语义已先报一级

UTC 2026-10-16T14:47:24.269075+00:00。T1J14:44 gate5 ACCEPT ART8b6d205b6；本线不向t2下指令。

- agy2 gemini-3.8-flash effort high档1第1次实际12745，守护12737非模型PID；spec `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/onchain-arbitrage-research-b5afe3/ops/c2/liq/specs/T497-SMOKE-POST-READONLY-RECONCILE-20261016T144658Z.md` SHAdeb5597fb7b5936f29610250def18ec247b1b5fcc0239344e54c16cb7b8b68d9；OUT `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-t497-post-smoke-readonly-20261016T144658Z/evidence-t497-20261016T144658Z`，controller `/Volumes/My Passport/Local-Migrations/codex-t2/c2liq/t497-smoke-post-readonly-reconcile-20261016T144658Z`。20min+退出守护齐。
- 仅收固定live-out公开txhash/回执/15确认/fee和RTT，再核生产账本reserve→settle、旧9行前缀不变、nonce320、余额差=gasUsed×effectiveGasPrice、累计/日费与合约不变量；gasUsedForL1已含gasUsed，缺字段单列UNKNOWN。自家8547<=20只读RPC自限、<=2rps，健康护栏；不得官方feed/RPC。
- 必须区分实际退出码与链上状态：冻结main()对status EXPECTED_REVERT_SETTLED也返回2（只对READY_FOR_REVIEW返回0）。已按代码事实先ESCALATE一级，不改码；不可据rc2断言未发送或重试。实际rc无原命令证则UNKNOWN。预期早退receipt status0、BAD_LEG_COUNT是验证成功，不是套利利润。
- 未见提交/确认未足/账本UNKNOWN时分别WAIT_SUBMIT/WAIT_CONFIRM/UNKNOWN，绝不自行settle/补账/重发。0生产锁/写账/key内容/签发/服务改动；key stat已有gate5，本单不重复。
