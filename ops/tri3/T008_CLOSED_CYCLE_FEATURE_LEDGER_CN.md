# T008s 闭合多池投影的协议特征（主验）

n>=5/from<=5的86个闭合元数据图=77三角/9四边以上环；只是stored pool/token sequence投影，不是86条已证三腿套利。元数据分类不认证链上来源或当前参数。

|分支|路线|交易|历史对手known captured net USD|去各路线最大4h已知小计后|未知现金|全4h段样本n<5路线|
|---|---:|---:|---:|---:|---:|---:|
|includesnonhookV4|40|241|10.0562202119469276184|1.6364928866351464690|0|28|
|allplainV3|17|108|2.6168774570371046380|0.6170734600084511953|0|12|
|includeshookV4|28|194|50.38264553017128332845|11.18847211831824374725|0|14|
|unknown|1|5|0.015775180032620434|-0.016919317608946658|0|1|

unknown分支为此四分类的其它型，不能把分类unknown等同现金unknown；该分支5笔现金都已知。去最大4h的负留存值保留不截为零。各段仍是历史对手captured，不是我方剩余收益或未来EV。17纯V3路线原已知2.6168775USD，去最大4h后0.6170735；40含无hookV4路线原10.0562202→1.6364929，不能将两个数推广为可稳定获取的钱。

主源码核实：9c rh_core/src/types.rs17实际存在normalize_token_addr(zero→0bd7...真WETH)，旧文“无别名/无包装”撤回；sourcealias不证明任何特定交易有资金包装流。3d9c36ea rh_engine/main.rs1056按编译tri3 feature与enable_tri参数构造TriContext；tri_runner.rs200调用enumerate_cycles，rh_tri/quote.rs54有quote_cycle。9c rh_plan/plan.rs及3d9c36ea同文件仍有PlanNotTwoLegLoop限制。仅当请求完整三腿路线时才存在该适配范围差；列表投影不能证明实际交易必须三腿。source bytes/SHA见primary_source_bytes.json；默认参数不是运行argv，源能力不是运行认证。未独核hook费用完整拒绝路径，旧JSON这些selfclaim不采。

主16pytest/.02s；主独算86图四类路线/交易/现金/unknown/去最大4h/全段n<5逐项同，primary_independent_cycle_features.json。脚本里冻结计数常量和source结论字符串不是未来输入认证，本DONE只覆盖现有冻结输入数值。P4研究RPC仍停，无部署，未来净USDh UNKNOWN。
