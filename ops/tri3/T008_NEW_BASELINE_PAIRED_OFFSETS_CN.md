# T008u 新基线52计划的q1→q2配对（主验）

这份数据为被P4截断的新基线，有效1434.6721148439974秒，不是60min完整窗口。52同计划104calls，配对以seq/orderid/calldataUTF8SHA/from/to/gas/value；q1/q2针对相邻固定末态，不是J同一末态不同计划的备选关系。

|q1→q2|计划数|
|---|---:|
|E→E|31|
|E→S|9|
|S→E|0|
|S→S|12|

q1 E40/52，q2 E31/52；q1已E中的31/40在q2仍E，描述性77.5%，不能当未来成功概率。S→E空分类n0退化；0只说本样本没有这类，不证明普遍无新机会。

rawExecuted nativeprofit按各订单公开ETH价格与USDG声明1USD换算：q1毛利598.3199180669836493780745140703625USD，q2毛利73.1540430576299352777313192971250USD。9个E1→S2计划q1毛利526.7967262249693064031542562449250USD。剩余31EE的前后差使总差为-525.1658750093537141003431947732375USD。全部是独立固定态模拟的条件账，未经有状态逐笔执行，不是现金、净收益或hourforecast。

主原生币种核对：WETH q1=0.230310750130163207/q2=0.027179775343812910；USDG q1=4.507641/q2=3.076184。币種原生量不相加。工具固定价格表并不是一般来源解析器；主重算使用每单public eth_price_usd_used，3个不同ETH报价对应SS计划，当前毛利总额无影响；USDG1USD为shadow报价声明而非独立marketpeg认证。未来金额认证拒绝固定表/猜精度fallback。

主逐个9个E1→S2 rawSkipped事件的guard index/observed，从相同calldata的实际guard数组读取lo/hi，全部observed在范围外；见primary_independent_offset_gross_and_guards.json。例seq2/q2block82970171 guard1 observed6470111500234087404647586171487 < lo6474213276918103282116774402202。只认证守卫范围事件，不认证是谁、税、触发因果或放宽guard会获利。

主10pytest/.05s；matrix和native/USD账、9cases均独核。费用/L1/joint execution未知，未来净USDh UNKNOWN，无RPC/部署。worker_delivery.json缺失，实际log交付输出/commit与测试由主核实，primary_delivery_reconstruction.json记录；不冒充worker或批准。代码genericfuture认证未纳入DONE。
