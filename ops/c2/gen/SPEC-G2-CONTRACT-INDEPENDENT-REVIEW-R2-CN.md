unattended, do not ask Proceed. Execute the full task now; a plan alone is a failed delivery.
Do NOT use run_in_background / background shells; run everything in the foreground and finish.
独立G2第二质量轮agy gemini-3.8-flash-high，首medium54845交了报告但二级核具体反例不支持声称“消耗原有中间资产”，质量失败一次升high；不是合约作者，纯只读，不派下级。目标2026-10-13T21:20Z，总截止10/15 06Z。
WT=/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-gen-g2-contract-review-20261014@43c7568b，合约53123de8e511dd43a8e2feab66eb75e84876699738a415651c8f47f2ea02aaa4。
ART=/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/onchain-arbitrage-research-b5afe3
DATA=/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/g2-contract-review-20261014/r2
必读ART/ops/c2/gen/SPEC-G2-CONTRACT-INDEPENDENT-REVIEW-CN.md、DATA父/REPORT_CN.md/CHECKLIST.md/commands.stdout+exit。首真实只跑issuer6test，不得称合约单元测试实测全部安全；其余静态test源码引用。
同八项规范逐PASS/FAIL/UNKNOWN+file:line，特别区分“现有资产被消耗”与“新增中间币残留/未计利润”。首反例原TokenB100，首hop新赚50→150，第二只消耗40→110，原100未被消耗，不能当本金补贴已证。MorphoLiquidator.sol:170开始仅new collateral；:221/:228输出balance delta、:242/:244 owed<=activeInputAmount，下一hop amount来自前hop output delta；Aero类似delta。请完整归纳/证伪标准ERC20与可信pool下中间资产原始余额不减少，以及任意恶意中间币/route重复资产/partial-fill是否真能消耗旧余额。存在残留确是另外问题，分开写收益对账与资金安全，不把缺少显式全资产快照当已证明盗用。
剩余项同步实际源码：loan/coll初始保护、还款前公式、approval只Morpho清零、owner/activeSession/回调hash、真实pool验证仅senderpolicy、原生ETH是否真会被调用消耗；token policy保护coll vs intermediate分开，假设token可信不可伪PASS。用户发行方白名单代理许可优先，不能偷排cbBTC/weETH/新增参数。源码不改，不修合约/不部署/不升级。
需最低可核验的反例/归纳说明或纯离线math driver，让真实资产流一行一行对上；有实际漏洞列可重现调用次序/消耗量。不得虚构并称已运行EVM。可跑不联网/不签发的纯mock或现6issuerregression；本任务不构建/安装/联网、禁止RPC/SSH/钱包/私钥/key2/签发/生产/删除/提交，fixtures持久外置RSS<300MB。合约源和pins不漂移。
报告<=40行详细CHECKLIST/manifest SHA/blob/git status前后/实际commands.stdout+exit；证明不充分UNKNOWN，trueFAIL不得为推进而抹去。二级用于LIVE工程资格，当前R5仅已有用户安排的healthy early-revert,value0,empty route签前准备，不能自动放行资金。两轮后部分接受不第三。

二级验收更正：R5冻结calldata含原1-hop路由（不是empty route），健康NotLiquidatable在swap前；二级最终条件表见REPORT-G2-CONTRACT-INDEPENDENT-REVIEW-ACCEPT.md。worker误写本地04:48为Z时间不能沿用。
