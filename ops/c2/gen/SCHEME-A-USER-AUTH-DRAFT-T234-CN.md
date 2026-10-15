# T234：(a) 总范围用户批准原文草案（一级终审前不使用）

此稿由用户本人决定是否贴给一级；不是现有授权。t2-c112写码仍需用户本人在该窗口贴第二份独立原文。本文不恢复SUPERSEDED的T226 A。

> 我本人批准T234的(a)设计与实现范围，以`ops/c2/gen/SCHEME-A-SCOPE-T234-CN.md`及`SCHEME-A-COST-MODEL-T234.json`为界：observer联合采集Morpho与已核依赖聚合器AnswerUpdated；逐市场核oracle、四feed、proxy/aggregator及vault/sample/scale，vault或配置缺证的市场UNKNOWN、不进LIVE执行准入；以≤B−1真实仓位快照及完整变更链和B新价重算HF<1，在真实H=B或B+1报价，不再钉历史B0；Morpho动仓日志保留第二类。B/H/快照S分开记录，未知/缺口/旧时间/DUMMY输入拒绝，0<N−B≤3、0<N−H≤3、0≤N−C≤3及原6秒/30秒、STOP/deadline/所有资金和费用闸不放宽。
>
> 本线可派agy gemini-3.8-flash-high实现范围表中的gen和非签名S0文件；sender及S0 closed_state签名资格适配仅由t2-c112在我本人贴出其写码授权后写。其目的是让已封块候选保留真实S0签名引用与真实后续观察帧，不免除引用闸、不伪造同帧排位；签名函数、真实key/账户/nonce/资金参数不改。业务改动估算600–1000行（本线440–720、t2 160–280），测试另计，超出文件职责或需改四冻结paid模块等范围先报我。本次不改watchlist/pricer_a算术/S0旧研究输出与历史账。
>
> 减负按原帽执行：不逐块public header、不取普通事件或整块receipts；仅真实清算tx异步去重取receipt，公共receipt队列所有物理HTTP≤80/h（含验证、回退、失败），与controller独立头≤120/h合计observer≤200/h，仍在全机1rps/2400h和共享429暂停内。免费Flashblocks head优先复用已批准既有连接的本地fanout；不擅新连官方feed，不假设公共HTTP RPC支持WS。WS未获用时只保留原已计预算的paid head路径，不能扩预算或改新鲜度以求通过。现paid方法/次数帽不变（eth_call51790、head21600、getLogs21610/UTC日），新增读取/失败/重试均记入；日1.9M CU且$0.57、月$10、余额<$2停、50%/80%告警不变，不充值、不用key2。
>
> 我批准本次代码/离线测试及实现后一次**新机无key只读验证窗口**：用新唯一stage/新独立验证账本，最多200次免费公共RPC及2次Morpho API，全部计数且物理串行≥1.05s、服从现有共享小时闸和暂停；HTTP 429/200内429即停该端点、403同method/端点不重试，不转paid。用于当前registry/vault补证和真实只读预飞；paid请求与生产observer子进程在离线全路径演练中stub，不得冒称真实paid运行验证。窗口自冻结stage开始最长30分钟，预算或时间先到即止，不自动第二窗口；缺必需数据仍UNKNOWN，不以mock/空态/SKIP称PASS。此200+2新预算不抬高/重置/复用R5旧账，不修改生产运行参数。
>
> 实现后按既定B/C分级：合约不变量既有复核前提保留；钱码一次非作者agy high+一次真实只读预飞，数字至少3条非作者raw抽核；每scope最多2质量轮，第三轮交一级裁，不加回65分钟或3条自然机会前置。保留文件/原账/offset/cache/gaps与STOP，临时目录只mkdtemp不自动清理，产物新路径。这个批准**不准生产S0/observer/sender启动或重启、不准付费试跑、不准读取生产key或真实签发、不准新feed连接或部署合约**；运行/付费试跑仍提交具体新SHA/run包另批，LIVE只按我在t2已贴信封及版本规则由t2核，二级不能代开批。T233条件日志覆盖100%不是可发送或盈利证明，完整vault口径UNKNOWN保留。

以上“200+2/30分钟”是供用户一并批准的具体只读验证预算，**当前尚未获准、不得提前使用**。若一级终审选择仅批写码，应删去整段验证授权并明确验证预算另给，不保留半段歧义。
