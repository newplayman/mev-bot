[DONE] N016 Aptos部分原生账本已核，小返修保留原截止（T079）

原medium ENDED04:26:23Z rc0，HEAD9839c46a，自有git status干净；RESULT有，DELIVERY缺。
独立raw SHA b84308d16b971b56be99282fadbc2d0eeea3f70170f91467adff94e5cd46c629，1373184bytes/100缓存tx。
原raw实际版本窗actor57笔/51成功6失败；gas_used×gas_unit_price成功3848880/失败1619280octas全量实核。
三raw ObjectCore.owner链/metadata/FA DepositWithdraw毛流与费用独立重算一致。
原selftest函数实际8checks通过；这只证明部分字段/模式，不接受strict2实证。
真实069dd7bf...有17条FA owner未解，closure仍strict=True/net_final=-182163，违反全资产闭环证据完整性。
8423fb6e...亦有未知FA；未解析资产可能含库存变化，不接受“strict2是下界”。
保留已解析APT gross净2337516octas，扣已知57样本费5468160得-3130644，只是子账本算术，不是完整亏损/日净。
119未解FA总数是已知缺证，套利人数/top1/完整原生净/日化USD/设施覆盖比UNKNOWN。
视为少量判据传播与缺交付小返修，按v2原执行器同档修一次，不升级、不另加45min。
APTOS REPAIR_T079 luna medium实际STARTED2026-10-11T04:30:05.700136+00:00 executor33749。
runner33746/watcher33747，仍原截止2026-10-11T04:55:52.156902+00:00；一次ps核实际1并发<=2。
只让Aptos wrapper传播未知库存到strict/final净额，改模式标签、补DELIVERY、核版本跨度，勿动前三链封存函数。
原版本窗口相减与旧47602文案疑不符需核；定向cache/manifest不能充概率覆盖或全链普查。
审计/原SOURCE/返修控制器/任务板已存，完成再做最后验收，不持续模型监督。
