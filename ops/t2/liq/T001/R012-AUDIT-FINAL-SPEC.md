unattended, do not ask Proceed.
你已经是新独立三级luna medium，直接审，不再派子agent/CLI。只本地offline mock；禁任何HTTP/RPC/feed/WSS/SSH/钱包真实key/APIfile/~/rh/真钱签名广播/liveCLI/生产，禁删除文件目录与他branch写；所有tmp/cache在外置TMPDIR，fixture独立新目录不自动清理历史。只新审查文件，英文commit指名add，中文report≤20行。不得dump大日志/JSON/整仓测试，所有工具输出≤40行，模块suite44fixtures足够，不跑全仓pytest。不得生成用户live或preflight命令，现场模式只给一级之后用户执行。
冻结ae4f8ec4（code ee99e1c9829b3e3faf0f3c20c5acee29554d7b6d）；runnerSHAd5f0caabada0b384a7f4b0463f52835b691ff82355ed19c6fb4c8689ab186c14。作者报告38项3模块PASS，上一版44项4模块；必须核对所有旧测试保留并运行限定四模块+新增，不准少跑后宣称无回归。父真实一级审查文件必须读 /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/onchain-arbitrage-research-b5afe3/ops/t2/liq/T001/R011C-TIER1-REVIEW_CN.md，与父INBOX只R012/R013（本独立tree旧INBOX截至R011，不得读错旧版本）；父T001/R012-SEND-SPEC.md完整要求。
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

父实证：旧版PENDING→CANONICAL_WINNER未SETTLED重开确实拒绝，预算绕过说法不成立，不重复误报。真正旧缺陷为已settled pair败方route参与计数0，须新反例跨run每route≤20（非winner count）。新版必须证实B3 >5ms若已有广播则结算后标INVALID，不直接遗留已广播nonce；M1线程重建复用同route连接但metadata按调用线程；fakeHTTPS意外重连反例。最新R015已冻结L1，不做C2/远程。只审R012，15min，中文报告，直接三级勿再委派。

覆盖旧冻结字段：本轮最新冻结3745763a（code65941316fd54a4c555c52e21de6af0dec4a5f0ec），runnerSHA24427ec1a4892ef4d9b8a33fea50a7abb00206f898d1d40a570e8a08ed77a15a；作者五限定模块56PASS，stdoutSHA2a10c0591b4cef9fe1e67d4743313f6c1edfb55586e34f7be5ac339de0ea9656。你是修复者之后全新独立审者。上版第二独立报告父T001/r012-second-independent-REVIEW.md。最高重点核实际INTENT/SIGNED未结重开拒绝与reservation、每route跨run参与数，fakeHTTPS同对象但sock隐式换代检测；发后一方INVALID/exception另一方已broadcast必须canonical settle actualfee且不计竞速胜负，receipt不能确定时UNKNOWN保留nonce。代码把任意senderror降为INVALID后继续是否违B2也须反例核；窄LOSS_ACK仍只承認nonce dedup。不自行改production、不给用户live命令、不真实HTTP/socket/SSH/钥文件，fake/temp ephemeral签名不等于真钥。
限定suite四原模块加test_r012_recovery_invariants.py，保留旧52并核新56。只必要最小新反例，不全仓pytest、不dump大stdout。输出中文ops/t2/liq/T001/r012-third-independent-REVIEW.md≤20line每B/M实际PASS/FAIL/最小复现+runner/测试stdoutSHA；独立英文reportcommit clean。15min硬预算。
