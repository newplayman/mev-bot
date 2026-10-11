# Sui 借贷清算收口（一级12:35Z裁决）
结论：Suilend / NAVI 放弃，保留每日自动重评触发器，至2026-11-10。
Suilend全体去top3 bonus−gas约99.17USD/天，5–10%份额4.96–9.92，低于50目标；其它成本未齐只收已知情景。
Suilend gas倍数中位73.52×RGP，>=5×75.31%，一级认为优先费竞争加大进入难度。
NAVI 10/08已知余额现金流mark49180.49USD；完整实现净额UNKNOWN，不再追加投入或把mark当利润。
NAVI10/08 gas中位138.88×，>=5×54.05%；其他日期1.01×/9.18%，爆发日出价分布明显升高。
我方没有Move/PTB实现或已证出价优势；不进入7天影子，不发交易。
触发条件：任一协议单日清算事件笔数>200，或估算执行者bonus>2000USD，notify一级重新评估；同时列unique tx数。
观察前一完整UTC日；未知奖励/缺页不填0，已见事件下界>200可报警并说明coverage。
每日一次07:00Z，计划首读10/12、末读11/10；API脚本在U26D，Mac有限scheduler负责SSH/回存/notify。
计数触发器T112已部署并启动：Mac scheduler53542/watch53543，U26D公共API；bonus>2000换算尚未实现，恒UNKNOWN，完整OR条件未就绪。
不用系统cron，有限scheduler等价每日一次，不派模型持续监控；不自行重启研究。
[NG1与NG2口径](NG_SUI_LIQ_ECON_CN.md)、[NG3余额核验](NG3_NAVI_REALIZED_CN.md)、[gas倍数](NG_GAS_PRICE_CN.md)。
原始NG1/NG2/NG3/Gas交付冻结于各任务ACCEPTED目录；NG2参数情景非实际利润，候选标签已撤。
未证协议收款排除/币值/库存归因/flashfee/失败竞争等缺口归UNKNOWN，不追加经济模型。
现有N-H/Gate步骤收尾只归档，不以缺口再派Sui研究；触发器两档编码结束，二级必要小修后只启动计数观察。
余力回N-C/N-D/N-I：NC迁U26D准备继续，ND轻量脚本继续，Thala high有界补查U26D公共源，Echelon两轮已封存。
