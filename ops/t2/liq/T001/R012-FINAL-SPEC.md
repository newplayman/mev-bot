unattended, do not ask Proceed.
你是直接执行的全新三级 luna high，不再委派/开CLI。资金路径R012在medium独立审正式失败两次，按PROTOCOL升级本新隔离树。只本地离线mock；禁HTTP/RPC/feed/WSS/SSH/真钥/APIfile/钱包/真钱签名广播/现场preflight/生成用户live命令/删除文件目录/他分支。所有tmp/cache外置，工具输出≤40行，不dump全日志/大JSON，不全仓测试。最多20min。
代码冻结 ae4f8ec4/code ee99e1c9；runner d5f0caabada0b384a7f4b0463f52835b691ff82355ed19c6fb4c8689ab186c14。独立52限定测试PASS但formalFAIL B4/M1，读下列最小审查与原tier1：
/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-r012-review-final/ops/t2/liq/T001/r012-independent-REVIEW.md
/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/onchain-arbitrage-research-b5afe3/ops/t2/liq/T001/R011C-TIER1-REVIEW_CN.md
以及父同目录R012-REVIEW-FINAL-SPEC.md完整B1-B5/M1-M3要求，只这几份，不遍历INBOX。
修复B4：appendfsync预签INTENT/预sendSIGNED/PENDING任何崩溃中断记录都需保守failclosed重开/保留reservation直到明确SETTLED；独立复现INTENT+SIGNED reopen ALLOWED。这不等于证明真钱预算绕过（PENDING未SETTLED确实拒绝），避免夸大；按一级保留所有未结reserved。按uniquepair每route参与计数，不重复同pair多个pending。跨run限20pairs/$1，flushfail0broadcast，保留已确认winner/spend/hash。
修复M1：http.client HTTPSConnection对象复用不等于底层socket复用，它可能隐式重连。按调用线程/真实底层connection generation或socketidentity记录；预热≥1s发送时原socket存活且复用，不符合INVALID。fakeHTTPSConnection模拟保持对象但sock换代/自动connect、跨thread两route不会串元数据。不得用真实loopback。发送无重试。
父追加重点：如发送后一条route发现重连，可能另一条已广播，INVALID不得直接raise放弃canonical收尾；仍只读等待已知hash canonical receipt并记spend/SETTLED，样本不计胜负；若完全未知才UNKNOWN保留nonce/预算。修复当前future.exception就halt导致已broadcast不能结算；新增最小mock反例。limiterwait>5ms在barrier前若两边均未广播可拒绝；发后发生同类INVALID仍按前述settle。不要为了样本公平把真钱账本弄丢。正式B3前审PASS但此边界是父代码观察需实证。
保留已有52tests全部（四指定模块 test_r011_send_prepare.py/test_r011_send_independent_review.py/test_r011_send_hardening.py/test_r012_bm_requirements.py），新反例单独module可，限定suite实际输出SHA。零真实key/signature/网络。不改scope稳定L1runtime/RPC脚本。
交付英文codecommit/中文REPORT-R012.md≤20每B/M测试名对应commit，HEADclean/sourceSHA/实际限定tests stdoutSHA/明确现场UNKNOWN；完成后父新独立luna再复审，你不能自行宣称liveREADY。不要浪费额外全仓pytest或多余论文研究。
