[ESCALATE] T326 4条would-send原块前缀真实模拟 已派，结果待验

实际执行器 agy2 gemini-3.8-flash effort high，第一档第1次，PID 73089；实际已知PID安全字段核进程为agy，非仅排队。spec SHA 25f948ec8ba1d9ff544cefa28994dafa1e29a144c17b0ea48273f70b6edd35a5。
任务根 `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-four-would-real-simulation-20261016T014008Z/evidence-20261016T014008Z`；控制/dispatch原件 `/Volumes/My Passport/Local-Migrations/codex-t2/c2liq/four-would-posthoc-20261016T014008Z/T326`；完整spec `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/onchain-arbitrage-research-b5afe3/ops/c2/liq/specs/T326-four-would-real-simulation-20261016T014008Z.md`。

一级T324新裁：逐条复验N89679511/518/519/522四条would-send。它们原采用固定100000 gas，实际执行/费用仍UNKNOWN，不进收益。只读自家节点按N−1+准确原块前缀+N头字段eth_simulateV1，绑定真实部署/自己身份/原calldataSHA；若影子报价发生在整块末而非触发后，双口径分别列证。L1费用未证不混作执行gas。

影子已按三连DIFF停机且保持停止，未签名/发送/部署，旧run不改。派完结束本轮，守护在执行器退出后通知再验。

2026-10-16T02:04:01.054869+00:00 T326交付根验收完成、一级结论已登记REPORT-T334：4/4回滚、旧would-send全部作废、后续部署须真实合约事后验证PASS。18pin/23rawSHA全同，作者写死毛利0/100%误差不采；真实毛利未知。第4post-trigger为MIN_OUT，full-prefix空回滚；无重发/新RPC/生产操作。
