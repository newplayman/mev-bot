unattended, do not ask Proceed.
你已经是新独立三级luna medium，直接审，不再派子agent/CLI。只本地offline mock；禁任何HTTP/RPC/feed/WSS/SSH/钱包真实key/APIfile/~/rh/真钱签名广播/liveCLI/生产，禁删除文件目录与他branch写；所有tmp/cache在外置TMPDIR，fixture独立新目录不自动清理历史。只新审查文件，英文commit指名add，中文report≤20行。不得dump大日志/JSON/整仓测试，所有工具输出≤40行，模块suite44fixtures足够，不跑全仓pytest。不得生成用户live或preflight命令，现场模式只给一级之后用户执行。
冻结17f539a8fb0e1e8492059a70332eff502d0e9db0（code0df3cfb6）；runnerSHA0258e89b21795c6f8c08fbbc0e9585be80778df83c4716e29883c522bb7c9d92；作者44小suitePASS，fullrepo在7%终止没有PASS，不能视为独立通过。新branch code已包含先前journal/v2受控missingreceipt修复91e90f4d。父真实一级审查文件必须读 /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/onchain-arbitrage-research-b5afe3/ops/t2/liq/T001/R011C-TIER1-REVIEW_CN.md，与父INBOX只R012/R013（本独立tree旧INBOX截至R011，不得读错旧版本）；父T001/R012-SEND-SPEC.md完整要求。
按一级每B1-B5/M1-M3逐项独立核实现与实际反例，不照抄作者claim：
B1 canonicalestimateG+margin/hardcap，L/L+1，gasUsed-gasUsedForL1==21000+≤候选gasLimit，预算用实际L且missing/types/NaN failclosed。
B2仅确切nonce too low/alreadyknown/确认dedup LOSS_ACK继续等canonical，其他HTTPtimeout/4xx/unknownerror停；ACK不是winner、不broadcastretry；并行一方胜另一方benignerror必须能正常完成且zero realIO。
B3 canonical不得samehost:port任何route；R013配置canonical用Chainstack，模板实际合法支持secret引用但本轮no source/probe。发送真实limiter wait>5ms该pairINVALID不能计胜负，却必须结算已广播nonce/spend才能下一轮；预热/读取导致host冷却不可偏向官方，别只测拒绝config。
B4既存journal启动重读费用+pending reservation+样本/跨run预算$1，fsync/原子intent预签/hash预发送、实际sendUTC+mono/ACKwait/reuse/receiptgasindex；部分失败保留账本不release/next，flushfail须0broadcast，累计预算不能因新task-run-id重置。
B5真实readonlypreflight的codepath退出beforekeyread；route只只读chainId/metadata不足记UNKNOWN，不getCode/nonce强求send专用入口，不发送dummytx检测send方法。
M1实际持久HTTPS连接预热≥1s/发送复用，不仅写暖状态flag；断线重连作INVALID，allmethod限速、deadline包含DNS/read/ratewait路径。用inmemoryfakeHTTPConnection/socket/time证明逻辑，不连loopback或真实外网。
M2仅runtime用户keypath UTF8hex文本正则，错误不回显；agent不得真的打开keyfiles。
M3 receipt/blockhash/schema缺字段受控UNKNOWN+journal，不例外KeyError。保留v2的中途失败已确认winner/spend/hash状态，旧独立test可借读 /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-r011-send-review-v2/tests/ 新文件，只读。
交付 ops/t2/liq/T001/r012-independent-REVIEW.md≤20行首[DONE]或[BLOCKED]，每B/M PASS/FAIL+具体file:line/test、code/outputSHA/HEADclean，实际小suite44+必要新反例留外置artifact，禁止删除failed tests。最多15分钟；不足现场数据无需假PASS，代码全通过不代表liveREADY，独立PASS才父考虑合入。遇formalFAIL写最小复现并返回，不自行修生产或搞permission流程。
