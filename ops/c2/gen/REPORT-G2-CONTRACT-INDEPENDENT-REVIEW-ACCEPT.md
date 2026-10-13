[ESCALATE] G2两质量轮部分接受并收口；静态约束已核，不能给全面安全PASS或自动LIVE资格。

2026-10-13T21:05:50Z二级核验。首medium54845、次high63841均已退出；独立WT基准43c7568b/clean、非合约作者、无源码变更。目标MorphoLiquidator.sol SHA53123de8e511dd43a8e2feab66eb75e84876699738a415651c8f47f2ea02aaa4；artifact df62ebaf…、runtime f27ad9ff…保持冻结。manifest所列8文件二级全部逐SHA匹配，issuer6test独立复跑0.001s/exit0；原worker数学driver和6test输出保留。没有运行合约EVM测试，静态测试引用不能冒称实跑。

| 项 | 二级接受范围 | 原证据 |
|---|---|---|
| 1 回调session | 静态PASS：固定Morpho/活跃会话/单次消费/hash绑定；Uni callback限activePool、币种/数量 | sol163–165、234–245 |
| 2 recipient/spender/pool | recipient和spender静态PASS；pool真实性依赖上游，sender独立硬校验PARTIAL | sol190–191、225/262；route_quote_producer.py:278–308官方factory发现池，但sender.py:1064–1076直接编码route，s1_gates.py:51–82未独立验证factory；不能照抄worker声称sender硬验 |
| 3 旧余额不补贴 | 标准ERC20/可信pool假设下静态归纳PASS；恶意币/假余额语义未证明 | sol170、221/228、242/244、260/263；下述反例纠正 |
| 4 可信利润token | 链上按loan资产单位实际余额查profit，可信token依赖sender地址许可，条件PASS | sol187–189、s1_gates.py:56–60 |
| 5 中间资产/protected | 同标准token条件旧余额不减；新中间资产可能残留未计利润，需收尾逐资产核 | sol170、183–189、221–244、259–264 |
| 6 还款时序 | 当前使用唯一还款前initial+repaid+minProfit公式PASS；无独立还款后断言，不混称两种实现 | sol187–191/155–157；在可信Morpho准确转出repaid假设下推得after>=initial+minProfit |
| 7 owner/approval | 静态PASS：immutable owner/morpho、会话中禁withdraw、仅Morpho有限approval并清0 | sol82–83、123–126、155–157、204–208 |
| 8 token排除/代理 | 用户发行方代理许可保持；collateral过滤6testPASS，任意中间币同等过滤未证，PARTIAL | collateral_policy.py:8–76、s1_gates.py:61–70；顾问全排代理字面不满足，但用户规则优先 |

首轮“已有中间币被消耗”反例不成立：100旧B+50新增−40转出=110，原100未减；新增10留存是收益对账，不是已证明盗用。标准币下每hop只能消费前hop新产出delta，Uni owed<=activeInputAmount且逐次扣配额/Aero转出amount，故旧余额不减。此归纳不覆盖恶意balanceOf、rebasing/hooks、未知中间币或发行方未来升级行为；不能声称“升级异常最多亏gas、无本金风险”。合约没有中间币全快照/全链上factory白名单，当前信任边界必须明确。

worker manifest timestamp 2026-10-14T04:48Z误把UTC+8本地时间写Z，本报告以date -u真实核验时间为准。worker称R5 empty route亦不正确：冻结calldata为原1-hop，健康NotLiquidatable早退在swap前。上述更正不改源码/manifest，不扩大或撤销用户代理许可；R5自身仍按已审健康早退信封，G2不授予新交易/LIVE。

两质量轮后已证部分接受，不开同spec第三轮。池来源/中间币动态边界和发行方治理风险作为未来LIVE残余提交一级；不为了交付把UNKNOWN改PASS。DATA=/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/g2-contract-review-20261014/r2：CHECKLIST.md、commands.stdout+exit、manifest.json、parent-review/{audit.json,issuer-tests.stdout,issuer-tests.exit}。
