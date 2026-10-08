# T008m 低观察地址路线的元数据图拓扑（主验更正）

冻结basis12403唯一交易，按stored pool/token sequence投影5463组。n>=5与观察from<=1/2/5三嵌套队列为13/24/178组；三队列不能相加。此处图为元数据无向图，不是已证实际执行顺序、资金控制方或全网竞争强度。

|from上限|图分类|路线|交易|历史对手known captured net USD|未知现金笔数|
|---|---|---:|---:|---:|---:|
|1|exact3asset_closed_triangle|8|60|20.4292669717443090687|0|
|1|simple_cycle_4plus|1|7|0.709084699906399932|0|
|1|parallel2assetvenues|4|25|0.1726873992071831513|0|
|2|parallel2assetvenues|9|94|0.2526287939863310453|46|
|2|exact3asset_closed_triangle|11|83|20.5578788719643255557|0|
|2|simple_cycle_4plus|3|19|1.018642015104134052|0|
|2|missing_metadata_unknown|1|7|0.01721639982841295963|0|
|5|parallel2assetvenues|90|684|23.77067842193298095963|56|
|5|exact3asset_closed_triangle|77|477|59.08107096711009923285|0|
|5|simple_cycle_4plus|9|71|3.9904474120778367860|0|
|5|missing_metadata_unknown|2|12|0.04575996381536069193|0|

<=5队列88个3+池投影：77三资产闭合三角、9四资产以上简单环、2元数据不足；没有3+池同代币对并联图。不能由多池投影推断每个池都是必须经过的实际腿，也不能将原组现金赋给任意双池子集。

源码9c order_adapter.rs实际48870bytes/SHA bbc50809ac9dea95eed184f13c8a4dc1d11bb9a5179a2d70459075626fed0a41；真实WETH0x0bd7d308f8e1639fab988df18a8011f41eacad73，USDG0x5fc5360d0400a0fd4f2af552add042d716f1d168。三个队列都没有原生零地址和真实WETH同时出现的图。零地址归一化只是假定场景；未证明全引擎不存在包装路径。原始图SOURCE_PROVEN_PATH等自标签不采，metadata presence不认证实际链上身份。

主独核所有分类路线数/交易数/known现金/unknown counts；旧文档逐类去最大4h段小数与JSON不符，相关表已撤，本次不认证这部分细分留存。源码双腿限制仅在请求完整三腿路线时构成范围内能力差，storedpoolset不是实际三腿执行证明。所有未来规模、剩余现金和净USDh仍UNKNOWN。16项主复跑测试通过，冻结输入分类DONE；通用future parser认证排除。无RPC、无引擎参数改动、无部署。
