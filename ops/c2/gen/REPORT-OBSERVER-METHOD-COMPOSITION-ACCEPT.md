[DONE] observer逐块请求构成按accepted源码与本轮真实日志只读核定；实际逐方法分布仍部分UNKNOWN，未修改生产。

实际UTC 2026-10-14T10:18:59.722189+00:00。已重读5ead5c44源码process_block1137–1271及FreeRouter447–460/transport180–198。每个成功处理块至少1逻辑eth_getLogs（publicnode首选）+1逻辑eth_call（Multicall3首项总有block timestamp，哪怕0Morpho事件也必须执行；touched/danger/full-refresh会增payload与耗时，未必增逻辑HTTP个数）。0.5块/s下基础逻辑下界1.0req/s，未含head/receipts/价格/回退重复。不能把基础逻辑请求数当物理成功次数。

|方法|调用条件|端点|本轮实际逐块次数|
|---|---|---|---|
|eth_getLogs|每块1逻辑调用；feed_logs_enabled=false时没有第二feed logs；fallback可多HTTP|公共publicnode首选，drpc/base_org轮换|UNKNOWN：gate存端点总数不存method/block映射|
|eth_call|每块至少1MC取时间戳+市场/仓位，liquidation额外价格调用条件性|仅此方法可keyed；同族暂停/异常返回None走公共fallback|keyed物理84(第二试)/36(B试)已证；逐块映射/公共eth_call物理数UNKNOWN|
|eth_getBlockReceipts|非空Morpho logs块取receipt，成功后块缓存复用|公共publicnode首选|UNKNOWN；cache失败再按tx走drpc eth_getTransactionReceipt|
|eth_blockNumber|每outer poll1逻辑调用，追块for循环不新读head|公共端点|生产实际UNKNOWN；第二试独立监视11/601s，B watch30s一次另计|

实际运行caps3.4/1.4，不是构造器默认上限3.5/1.5。get_fresh_lag头年龄>=30s返回None→normal cap，是客户端降频机制；第二试/B trial lag<150时本来就是normal，不能无证将降频断言为该轮唯一瓶颈。
共享429同族规则是重点：FreeRouter.check_family_paused在公共drpc暂停时直接返回None，故keyed即使独立namespace也可能长时间不发，eth_call退公共。B watch09:55:50→10:02:20 publicdrpc pause until10:02:33，公共drpc dispatch被冻结、keyedmetrics维持32行；不是“keyed仅事件块触发”或“所有eth_call都成功走keyed”。这能解释逻辑block数大于keyed物理数；不能由84数推总req84。
第二试21点/601.293s/11真头，lag22→16→19→34→47→59→71→76→73→67→61，physical84/4290/4080；一级后半回落裁决ACCEPT，但旧monitor先停，新令最后一次重启单独记录。B试36物理(success33/4082/4291)，429率2.7778%按用户严格>1%止；最后fresh lag29→25，cursor52591392。小分母为短试统计，不推长期准确rate，停止判据仍执行。原首次长历史试391物理/4291/4082另窗，不混分母。
付费不能保证解决：public head/getLogs/receipts仍有共享闸、同族pause可屏蔽keyed、每块同步MC需要往返，30shead老化是本地逻辑。提供商paid CU/$硬 cap+本地日/月严格先闸仍必要；用户开户/控制台证据前disabled。没有据此部署新source或采购。
执行器77671只读脚本source三SHA匹配/未改生产；提议10行method仪表仅方案，不接受为已部署、也不能把rpc_call入口逻辑counter叫physical socket counter。首次原报告错误采用默认3.5/1.5以及全run历史123/54362事件占比，不当本轮实际事件比例；root以上已纠正。
完整证observer-final-today-root目录见ACTIVE；方法actual分布缺block/method日志无法补造。后续最小仪表应分别计logical call / 每physical provider-method / error分类与block，keyed首分支也记录；现只交方案、须一级新审后部署。
