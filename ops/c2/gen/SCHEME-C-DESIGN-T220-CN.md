# Base方案C：观察端未核验，发送端按候选核验（T220修订设计）

本包只供用户批准设计/实现范围，0 RPC、未改业务码或生产、未开启LIVE。用户14:47已选择按需核对；本页不是新的发送或付费试跑授权。设计非作者high完成后报一级；实现版本的B类代码复核与真机真实public全路径演练仍须完成，不能由设计审替代。

## 1. 基线、角色与数据边界

observer基线为五模块bundle，其中gen source1bee0c55。S1源码基线ff7810b5/source caebbbf1，已用git show导出并重算完整SHA；主工作树旧sender不是本设计依据。完整输入在DATA/scheme-c-design-input-nheexsbv。合约/白名单/F-R1/F-R2/资金/GPO/签名/广播/nonce/信封参数不在本设计改动范围。

B=触发清算候选所用的observer证据块；H=sender已有健康状态锚块；C=observer已处理游标；N=最终原子读取的当前执行块。四者不默认相等。候选不是“已有Liquidate事件”；可来自借款、抵押/市场活动或HF发现。初版设计仅接受有真实日志块hash来源的候选，不能造一条Liquidate日志。若oracle-only/无日志块、旧schema或当前S0输出未携带B/hash/来源，证据UNKNOWN并拒签；覆盖率和适配链路未实测，列为实现前必须核实的缺口，不能自动放宽或伪造hash。此处可能降低可用性，尚无数据量化。

observer输出候选证据需有B、blockHash(B)、txHash/logIndex、market_id/borrower、source_family、acquired_at和schema_version；market/borrower必须与待清算对象绑定，不接受其它日志借壳。source来自成功paid路由的实际配置/返回记录，不能用历史active_endpoint=publicnode推断。标canonical=UNVERIFIED；这是有来源的观察数据，不是独立canonical保证。

## 2. 观察端变化

在gen_c112_base_shadow.py::_prefetch_paid_morpho_logs取消:1679起的逐块public eth_getBlockByNumber及对应逐块header比较；保留2–20范围、6主题、log格式/排序/唯一性/同块hash冲突、block/tx hash格式与范围校验、缓存填充。不得用提前return候选列表替换原有缓存流程。

在每唯一日志块的轻量循环保留已准三行checkpoint：poll_head(min_interval_s=4.0)、write_heartbeat()、stop_requested则拒并退出。它们使用原付费head节奏，不新增public查询；外层逐块HB仍保留。去掉耗时公共验证循环后是否真实达到HB≤30/头≤6仍需实测，不能称已修复通过。

cursor按实际成功处理进度推进；gap照实保留、未知不清除。UNVERIFIED不堵研究游标，也不将历史记录全局升级VERIFIED。data_fresh仍只表示原有进度/时效语义，不等于canonical已核；sender对每个候选另建证据。其余四个冻结模块（transport/daily_close/paid_min/pending store）预计字节不改。

## 3. 发送端一次独立候选核对

步骤均在candidate被接受为S1发送候选之后、任何签名之前，在dry与send共用路径执行：

1. 必需字段严格解码：B为非bool正整数、B/hash/log来源/schema齐全，hash为非零32字节；输入对象与市场/borrower绑定。任一UNKNOWN走既有fail-closed/UNKNOWN熔断语义，不设可绕过的“candidate header不存在则跳过”分支。
2. 取得独立header(B)。冻结s1_verify_current_gpo_fee已有health_header(H)读取；只有B==H且该缓存的实际provider family与observer paid source不同、number/hash/parentHash/时间与来源全可核时才复用，新增HTTP=0。不能仅凭B==H复用。否则从已钉独立公共provider（拟publicnode，显式UA Mozilla/5.0）恰读一次header(B)，新增HTTP=1。禁止回退到observer drpc同族或付费key。header.number须==B，记录取回wall/mono；来源不明/503/403/429/暂停/超额不重试绕闸，沿原拒绝/熔断政策。
3. 这一请求放在已有费用/准备阶段，且在final atomic读取前。先赋值/校验health_header，再选择复用，禁止引用赋值前的health_header。冻结sender中已有健康header，故这里“一次独立核对”不等于必定多发一次HTTP。
4. 最终s1_recheck_observer_freshness的原子5项读（N、timestamp、baseFee、blockhash(H)、exact-envelope GPO）保留，另加候选祖先项。B==H复用原slot3，仅在末尾加blockhash(B−1)，总6项；B!=H追加blockhash(B)与blockhash(B−1)，总7项。原5槽索引不变。仍1次外层eth_call，原getCode及runtime keccak钉值不变；ABI严格解码/规范重编码/成功位/32字节长度与expected_count=6或7全部保留，不接受5/错误额外项/失败子调用。
5. 同次MC3@N建立三方等式：independent header(B).hash == observer.logHash(B) == blockhash(B)；并header(B).parentHash == blockhash(B−1)。这利用EVM当前块N的祖先语义核这一候选B及其父连续，不把两个未经核验的logs hash相等当连续证明，也不证明全历史日志。
6. 保留0<N−H≤3、observer 0≤N−C≤3；候选也要求0<N−B≤3（N==B不可用blockhash，拒而不豁免）。B与H不同不能混用hash。N、state/header年龄≤6s、HB≤30s各自独立；不得误把HB改成6s，也不得把6s放成30s。当前N timestamp、wall/mono RTT、未来/回拨、取得header(B)后的耗时、现有evidence deadline都须满足原闸，最后sign前再核STOP与deadline。
7. 任一hash不符/重组/空hash/来源不独立/字段缺失/老schema/陈旧/费用不足/未知，均不得签发；沿原UNKNOWN/熔断范围，不擅自降级为软跳过。只建立此candidate的签前VERIFIED证据，不能回填observer历史为VERIFIED。

这里“独立”指实际配置、可审计的不同provider family与请求来源；域名/IP不同本身不能证明物理后端独立。未来真机验证需记录安全alias与无同源回退事实；物理后台共享程度仍UNKNOWN，不冒称DNS验真可证明。

## 4. 成本与时序

- observer稳态public RPC为0/h，前提：3种主方法严格drpc_paid且无公共fallback、feed logs关闭、receipt durable queue开启且无公共drainer、无新增主动公共监控。GraphQL属于外部数据API，不能把0 RPC说成0 HTTP。controller一次试跑public head总≤22，watch名义30s节奏≈120/h；120/h是节奏归一化，边界/启动按真实计数，不单独宣称它是已证滚动硬帽。正常长期监控若增查询须再预算；observer/monitor目标≤200/h。
- 付费基线H21600+G21600+MC3 43249=86449外层×20=1728980CU/日，$0.518694，距日帽尚171020CU/$0.051306。G贴头可能2块/4s，不以20块批次虚降成本。正常4s付费head日方法帽21600无强制重启余量，启动/故障/追平另消耗既有余量，预算不足照停；该基线不是所有失败/重试成本硬上界。
- 月$10保持。基线30/31日需$15.56082/$16.079514，满负荷约19.279日到月帽；按T217最后本地估算余额$9.996430与余额底线$2约15.416日先停，提供商实时余额UNKNOWN，不能声称整月24h运行。50/80告警、发出即记/永不减、所有方法桶不变。
- 每候选独立header总一次（含合格复用）；相对冻结路径新增免费逻辑RPC δ=0或1，新增付费RPC/CU/$=0。MC3增加1或2个内部子调用，外层eth_call数量不变；响应长度/CPU/模拟gas/RPC限额可能变化，必须以真实dry验证，不能宣称无时延影响。
- λ候选/h的新增公共量≤λ；整机约束为S0实际+S1既有+δλ+controller≤2400/h，候选请求仍过S1共享≤1rps、暂停与请求账。200/h目标是observer/monitor，不偷换为所有sender请求预算；S0/S1流量与λ均UNKNOWN，整机无槽就拒不抢额度、不涨cap。为每候选最坏δ=1预留既有预算，真正发出才按原账计数，不能reset R5或使用observer付费key。
- 当前full_submit全路径请求总上界仍UNKNOWN；已有两轮fixture失败不能算真实预飞通过。追加header在final atomic之前，final atomic仍尽量最后，末端RPC请求数是否能留在3块/6秒内只有实现后真实路径能证明。拒绝“≤100ms”无依据新标准或调大原期限。

## 5. 改动范围（估算，非代码承诺）

|文件/组件|函数与内容|行数量级|执行角色|
|---|---|---:|---|
|冻结gen_c112_base_shadow.py|_prefetch_paid_morpho_logs、候选证据输出，删public核验、保完整缓存与3行checkpoint、标UNVERIFIED/来源|约15–40增删行|agy high observer/研究码，后冻结新SHA|
|其余4冻结observer模块|不改费用/transport/profile/pending语义|0|保持字节一致|
|tools/base_liq/sender/sender.py（以ff/caeb为基线）|s1_verify_current_gpo_fee、s1_recheck_observer_freshness、_submit_fast共用边界：候选绑定/来源、header复用/一次请求、6/7严格解码与hash/parent比较|约50–110增删行|仅后续t2-c112 codex，须用户在t2原话；当前未派|
|tools/base_liq/sender/observer_fresh_gate.py|如确需复用candidate schema/类型校验，可加纯验证；不改已有阈值|0–25行，优先无需改|同发送码权限|
|controller/manifest/run_id|新module hash/新run_id、试跑前核新schema；不改试跑费帽/stop/PID身份|约5–15元数据行|部署码须后续合法作者/新审阅包|
|指定测试模块|旧B资金不变量回归、6/7 ABI、hash/来源/时钟/STOP/dry-send反例|约100–200行估算|离线指定测试，禁discovery|

生产S0/U26D/钱包/合约/四个fee模块不改。候选字段若在现S0传递链丢失，先只读定位再列额外adapter scope供批准，不擅改S0；没证据就拒，不造空态或自补假字段。源码、schema、manifest有变化均需新SHA，不继承已用尽0953批准。

## 6. 复核与后续验收

本轮：设计/成本/改动范围，非作者agy high复核，C类数值抽≥3真原件，最多2轮。设计审不等于实现版B资格。

后续用户批准实现后：observer/分析agy high，签前sender仅t2-c112 codex且须本人授权；实现版一次非作者high（合约原不变量审已做的前提需引用原证，不能因本设计假定全通过）；新机真实public header read+从preflight到最终sign边界的全路径演练，付费与签/发均stub，不读key/不签发/不动S0。逐请求输出含number/hash/parent/alias/计数/时耗/余量，任何3/6/30临界拒绝照报。演练RPC额度/阶段与新包由一级再确认，本轮0RPC不执行真实读。

反例至少：三方错hash；错parent；B/H不同被混用；同源/假缓存来源；缺hash或oracle-only无日志块；N−B=0/1/3/4；N−H及N−C边界；wall/mono未来/回拨/6秒±ε；HB30秒±ε；取得header后STOP及deadline过期；6/7条数/错ABI/false子调用；dry与send均必经闸。未执行这些测试，不预写PASS。过实现版闸后出新审阅包交一级报用户批，生产observer继续停、旧试跑不重跑。

DATA=/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112
