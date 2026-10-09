[DONE] R017 进度检查点，2026-10-09T00:53Z（第二版仍进行中）
Base30天毛奖励按历史小时价格估值已交：<$100中位$2.00，$100–1k中位$38.66；分别1040/623个有效事件，274/0 unknown。
四桶各20、80distinct tx的receipt已齐，小额延迟子集30tx（20个<$100、10个100–1k）与成本样本全部对齐。
<$100桶93个liquidator，top1/3为11.2%/29.1%；$100–1k桶44个，22.5%/48.3%，有专吃小单地址。
Base官方V3历史quote已实测WETH→USDC，其他长尾有无池/revert；30仓跨线读数与费后净利仍在推进，尚未判影子。

根spec见SPEC-R017_CN.md；所有新访问统一RpcPool公共优先/Alchemy末兜底，原80manifest冻结SHA bd8beebadb6ae176cf63aecc12425f82dad326a176919e7a47b98dfebd7c3a0a，主窗口仍R01630天2384event/1249tx，不把事件当tx。

历史价格源60/60资产、43072个hourly点，1,564,023字节raw，source SHA217b41d6d693b1d229bbd5ca64daca8f10a0bdd2049a59f388868ef01bcdcbe3。Nearest-prior禁止未来，gross完整2108/2384；两侧均≤1h有效2088。毛奖励不是成交块可执行兑换/净利；未知资产主要AFAKE collateral267events，未填0。

REWARDS/COMPETITION原提交4786a38d已审读合入f16ec531，二级实际复跑price-causality/bucket两项测试2passed in0.02s。COSTS80成功receipt新raw1,514,517bytes，费用各tx测L2+L1；额外失败/健康访问最终按canonical拆分，不能把80目标当总请求。DELAY首仓N−1不健康，后续历史一致性失败已加header.number/market.lastUpdate守卫，换源继续，不填零rate/延迟；原始checkpoint仍保留。

目前只读研究，未部署/签名/广播/发交易、未启动正式shadow、无OP/PT重采。最终R017报告06:00Z前交；尚未完成的80报价/净利与30延迟不能据已完成毛奖励推断通过。
