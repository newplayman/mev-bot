# N-003 六链研究状态（N011代理及报价估法；N010取消绝对闸门继续有效）

取消100美元/天自动关闭。N008普通正向收入全部作废；N009金额只作研究参考，不代表我方可达净利。以下“未验收/候选包络”不作为已证循环上界。历史原表见 ops/t2/nevm/N010/N003_BEFORE_N010_CN.md。

| 链 | N009参考USD/天 | 我方可达净利USD/天 | 必需执行设施USD/月 | 免费数据 / 抢到收益 | 同期净覆盖比 | 90天DEX量代理峰值/中位、p90/中位 | 三档分类 | 当前状态 |
|---|---|---|---|---|---|---|---|---|
| SOL | 未验收：执行器67,212.92；加回fee+tip候选91,058.76 | UNKNOWN | UNKNOWN | 只读实测可用 / UNKNOWN | UNKNOWN | UNKNOWN | —（证据待齐） | 修订中：路径证明、tip、dust |
| XRPL | 检测器0.00；总体上界未证 | UNKNOWN | UNKNOWN | 只读实测可用 / UNKNOWN | UNKNOWN | UNKNOWN | —（证据待齐） | 限定登记：1200/22358账本；不再复审 |
| SEI | 签名者0.6220；总体上界未证 | UNKNOWN | UNKNOWN | 只读实测可用 / UNKNOWN | UNKNOWN | UNKNOWN | —（证据待齐） | 限定登记：ERC20缓存范围；native/归属未知 |
| XLM | 候选包络8.227469；已证3笔子集0.032826 | UNKNOWN | UNKNOWN | 只读实测可用 / UNKNOWN | UNKNOWN | UNKNOWN | —（证据待齐） | 限定登记：24/17281账本，54笔effects缺失 |
| SUI | 未验收：执行器8,399.22 | UNKNOWN | UNKNOWN | 只读实测可用 / UNKNOWN | UNKNOWN | UNKNOWN | —（证据待齐） | 修订中：还款误计swap、闭环待证 |
| STRK | 未验收：执行器518.46 | UNKNOWN | UNKNOWN | 只读实测可用 / UNKNOWN | UNKNOWN | UNKNOWN | —（证据待齐） | 修订中：收款总额非A净额、flash路径待证 |

最终分类仅推进、低成本待命、放弃；证据待齐是处理状态。不能以在位者利润、免费读RPC或高候选上界直接判推进；不能以低绝对金额直接放弃。六链保留研究，不发布缺证三档终裁。

覆盖比按可达日净利×30/月执行设施费；本次执行成本为UNKNOWN，不能拿数据API边际费0作分母，也不能声称无穷大。若以后证实总执行成本0，再标明数学退化。N011允许以DefiLlama近90完整UTC日DEX成交量估爆发期权，报告峰值/中位及p90/中位；这是成交量代理，不是实测套利收益倍率。

## 本轮限定验收

- SOL三样本原始SHA/签名者/净变动复跑exit0；600/327330 slots、710063交易，唯一v1请求数据集，legacy475996/v0 114541/v1 119526。执行器聚合未有逐笔A出入证明，且67212.92未加回tips，不接受“推进”。
- XRPL三排除例金额复跑exit0；1200 PSU金额和0已对账。零仅是检测器输出：DeletedOffer/AMM成交证明、正A小于dust的过滤及A真实支出/收回仍有限制；不再追加复审，不据此判关或自动待命。
- SEI三样本脚本exit0，但其一排除仅打印，不能提升为完整认证。0.839637只为旧48候选联合子集；执行器summary全候选联合4739.392882为另一范围、合约归属未证。signer缓存正额0.155502635757/6h折算0.622039。psuledger仅27条，不能声称47476零PSU完整账本；原始stock采集窗口不等于完整循环归因，native trace未知。
- XLM三笔实际effects重建exit0：gross692/619/1062 stroops，实际多次成交；3成功+同账户3失败后的已知子集净1173stroops。57包络中54缺effects，42赞助/15签名者，不能把8.227469称已证循环净利。24 PSU权重金额已对账；3已证gross子集日化0.032826不是总体上界。
- SUI三样本脚本exit0只验证有限字段；调用识别按名字含swap，把还款辅助调用计入；2500/377772 checkpoint，候选聚合8399.22未验收。
- STRK三原始receipt样本SHA/Transfer/费用/已知Ekubo事件复跑exit0；600/47011块，缺89receipt+4布局，51候选518.46未验收，收款总额与净额/闪借闭环仍待修。

SOL/SUI/STRK各一次agy flash-high修订，原截止20:35:44Z不变，无新增采集、无模型监督；届时有限runner通知。XRPL不再独立复审；SEI/XLM仅限定登记，完整性缺口交一级裁决，不额外开模型精修。

证据：ops/t2/nevm/N009/T2-SOURCE-REGISTER.json、T2-REFERENCE-RECONCILE.log、六链T2样本日志；N010/T2_ACCEPTED_RESULT.json、T2-PROBE-VERIFY.log。全线只读。

## N011 接续（20:27Z）

一个agy flash-medium六链公开资料任务已启动，30min有限runner。收集DefiLlama90天日DEX量、免费RPC/WS限额与付费起步报价，按明确工作负载估免费档长尾可行性。覆盖比、代理双倍率、三档分类三列待交付后逐项验收填写；可达净利未知时不把候选上界替作可达利润。此前“成交量不可作为爆发代理”的约束由N011取代。
