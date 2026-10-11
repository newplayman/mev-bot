unattended, do not ask Proceed
N016 APTOS 原执行器同档小返修一次，仍gpt-6-luna medium；仅原预算剩余时间，硬截止2026-10-11T04:55:52.156902+00:00，不新增45min/不升级/不派子代理。CWD /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-nevm-n016-aptos-economic，自有nevm/n016-aptos-economic；原medium HEAD9839c46a干净，原已退出。
只修几行判据传播和缺交付：原aptos_adapter unresolved_fields没有传入closure的可判定性；真实069dd7bf...有17FA owner未解析，closure strict=True/net_A_final=-182163，这不证明全资产闭环。8423fb6e...同样有未解析FA，不能称“strict2下界”。保留已知毛流/gas费用真实数字，给patterns/potential而非strict；任何与owner库存相关而未能排除的未知FA导致完整闭环UNKNOWN（或strict=False并有unproven原因），net_A_final=None。不能以未知事件未计入当其为0、不能保证正严格数下界。
不用修其他链共享模块；用Aptos专用wrapper/guard把未知资产/owner传播到终判、报告和结构化结果即可。不能为通过而假装unresolved总不相关，若已证其他owner可单独标注而非强行闭环。
原已知57交易/51success6fail，成功费3848880/失败费1619280octas已经二级实核，保留。部分APT已识别gross net2337516减已知fee5468160=-3130644只是已解析子账本算术，不称完整亏损/盈利，不日化。二级3raw owner/gross/fee证据见/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/onchain-arbitrage-research-b5afe3/ops/t2/nevm/N016/APTOS_ECONOMIC/T2-AUDIT-T079.json。
必须创建ops/t2/nevm/N016/APTOS/DELIVERY_CN.md（原ENDED delivery=false），报告/RESULT/PROPOSED_ROW一致；至少包含实际raw_SHA/sourcecommit/gitstatus、实跑测试与原始三样本。旧SOURCE归档不可碰。
更新selftest：真实两patterns都有owner缺项故expect strict unproven/final None；positive connected Swap pattern可作为模式检查，但不当已证完整raw cycle；只在完整可证明输入/明确合成positive control时检判据翻转，标scope。再验证重复外部fill/失败状态/未知FA会阻断净额。不得删原始字段/伪造闭环/回执。
source_scope sample版本窗7560854944..7561326546，实际跨度独立相减，旧“47602versions”疑不符，必须核manifest与实际范围不照旧文案。15*20=300只是manifest列表是否真实文件可读要明确，不当已采100个raw覆盖。单actor定向cache不能得全链套利人数/top1或日化。
全离线，仅读外置N015/APTOS缓存，可写自身tools/onchain_research/n016_aptos*、docs/onchain-research/nevm/N016_APTOS_CN.md、ops/t2/nevm/N016/APTOS/。不得HTTP/RPC/新增采集/安装/key/账号/钱包/付费。未知价格/设施UNKNOWN，不stable1USD，不借用外窗快照。
反造假三条沿用原SPEC：
1. **脚本里禁止预先写死任何结论性句子。** 所有结论句必须由判据变量拼装、能随数据翻转。
   明确告知「结论为负是可接受、甚至预期的结果，不要粉饰」。
2. **禁止用形容词替代计算。** 任何「一致 / 印证 / 接近 / 优于 / 充裕 / 稳健」必须紧跟数值与差值；
   做不出换算就写「无法折算，原因是 X」。
3. **判据退化要自己发现并报告。** 分母接近 0、某档 n 过小时显式标 DEGENERATE 并排除出总判，
   不得混入总裁决。
