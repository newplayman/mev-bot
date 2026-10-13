# PROBE-LITE：一级17:40/17:55最高优先级；codex luna high资金路径例外
你是t2-liq协调下的三级编码执行器，新自有worktree，模型gpt-6-luna high。仅写代码+单测+新机只读dry-run；不是发送指令/资金授权。本单不加载私钥、不签名、不sendRawTransaction/任何交易字节、不获取或释放生产wallet/feed锁、不改C006/控制器/录制/节点服务，不读secrets内容、不改AGENTS、不删除或reset。按用户原授权已恢复录制不受本任务影响。
取消旧C039→v6：已在跑luna收尾现有diff/原测试即可，旧演练/65min/manifest路线不继续、不拟v6，不清理他人脏改。独立lite源码≤150物理行（wc -l统计含注释/空行，不能压缩成难审的一行）；tests/report不计上限。禁止import controller/feed/预算账本模块，不把旧重框架藏在helper里。
风险信封：chain4663、唯一探针EOA 0xb9848821eEFfeec00f0Ca06ec3155F6f2B9FA91A→自身、value0/data0x；明确route参数choices rh_official / blockrazor_us，仅本笔选一条，未知route拒绝，不隐式默认/回退；全信封≤100笔/总gas≤$1/起批72h。代码改动在同信封不要求重新授权（这里只交代码与静态证据，用户本人实际批准信封及t2真实执行仍另依协议）。RH数据须10/16前出、10/17判节点，不能以代码未绑定旧SHA/旧65min耽误测量；S1真资金旧SHA+65min规则不放宽。
功能：
1 --dry-run：只读nonce pending（同时latest比较，有未决则fail-closed）、chainId、NTP状态、余额、同实际tx形状estimateGas并构造，不import/load signer，不取wallet lock、不连接feed；route rh_official与BR各1次estimate。--send N --interval 30仅实现future接口，不运行；N正整数≤100，间隔≥30，非并发，初次信封起点固定不因重启/改码重置72h/100笔/$1，错误立即终止。
2 每笔签前发送端同形状estimateGas，ceil(estimate*13/10)≤60000，非法/失败/未知拒；maxFeePerGas≤50000000wei(0.05gwei)、priority≤1000000wei(0.001gwei)，真实gas要涵盖L1成本。余额及剩余USD预算覆盖本笔worst gas保留。24042→31255；cap超限不强裁成60000，不用21000替代失败估算。
3 ≤$1严格机械闸：金额不能靠未知/过期价格填0，提供明确保守ETHUSD上界与 fresh≤300s区间校验或等价有证设计；累计已付+UNKNOWN保留+本笔最坏gas≤$1，不只每笔≤$1。发生UNKNOWN后不得重新启动绕过未决，100笔/总gas/72h同信封永久小state跨进程/跨route/跨码复用且单进程锁。不要import大账本；可直接标准库读取/原子更新小独立state。若150行内无法同时实现严谨边界，交真实缺口ESCALATE，不假合规。
4 单进程锁future使用统一probe-wallet.lock与C006互斥，不自建另一个不互斥的锁。dry-run只读检查，不锁生产。nonce来自pending且latest相同；按选定单路由提交仅1次，错误/超时/JSON-RPCerror/receipt UNKNOWN即stop，无任何其他route调用/skip日志、无重试/跳nonce，无自动UNKNOWN清零或新发送。
5 记录本机经NTP校时的UTC发送时刻/monotonic时间、selected route、请求参数和原RPC响应、tx hash及receipt blockNumber/transactionIndex/gasUsed/effectiveGasPrice/L1fee字段。HTTP认证值/密钥/签名raw字节不入日志：请求提交只记方法/txhash/nonce及payload摘要；响应若可能回显payload/凭据需脱敏；不伪造L1费，缺则UNKNOWN。只允许有限只读receipt polling，无发送retry；任何4xx/403/429立即stop，不换IP/节点/route。
6 凭据仅环境变量或路径引用，编码可支持future signer路径/BR bearer env；本dry-run不读私钥/secrets。rh_official public无鉴权，BR需要auth时只用已有安全环境引用不输出；若BR不支持estimateGas或凭据不够，记录原HTTP/JSON-RPC错误且UNKNOWN，不换官方estimate假称BR通过，不越权获取secret。
测试必含：estimate24042→31255与ceil边界/hard60000/失效RPC；官方拒/429/超时只能1submit无其他route；笔数/累计worst gas/72h跨重启不重置；nonce/锁busy fail-closed；dry-run证明signer/key/sendRawTransaction/wallet flock全0calls；请求日志不含key/auth/raw signed payload；mock receipt缺L1字段UNKNOWN。可以用mock signer，禁止生成真实私钥/真实签名。
新机18.188.1.151只部署独立候选与dry-run脚本，优先沿用既有venv依赖，不更改prod服务/feeds；两route各1 estimate实际原输出/源码SHA/行数/测试命令exitcode/NTPSynchronized、实际dryrun key/sign/broadcastfalse写证据。不claim“演练通过”：PROTOCOL新条要求至少1笔真实最小交易上链才可用该词，本单只能“静态检查/只读dry-run”，真实发送留信封审批后。
今天内交ops/t2/liq/REPORT-PROBE-LITE.md，首[ESCALATE]≤40行：源码/测试具体路径、完整SHA、wc≤150、实际tests/两route dryrun、未决项/风险边界、预计测量N与30s间隔时长；二级验收后ESCALATE一级审→信封式授权原文。不得自行给用户贴授权/启动send。及时派≤20min代码单，不让model陪跑后台/计时；需要修复单时返回具体失败而不是整体全PASS。

## 一级18:40Z更正（优先于18:10的库存/名义/收尾换币条款）
- 旧库存≤200/单笔≤100/收盘换币/钱包降15USD停机全部作废。套利依用户10/7：零本金flash loan+链上minProfit，不设置名义金额上限，只控gas；本零值probe仍≤100笔/总gas1USD/72h信封，不能把“单笔100USD”误解成probe笔数100。
- 本机NTP UTC send_time、长录制first_recv_time+seq/frame、receipt block/index必须按每笔txhash可join。独立发送器不接feed、不启动录制：另用离线只读join现有recording得到首次接收，缺失/缺口/未校时UNKNOWN，不能用receipt时间代first recv。
- 统计分组输出rh_official/eira_az3/blockrazor_us三类（历史eira样本可列）；本信封route集合仍仅rh_official/BR，不能为了三类统计新增EIRA发送。若希望实发EIRA，属于信封参数变化需用户批准，不本单扩大。
- 新raw输出要让离线join保留sendUTC/mono、txhash/nonce/route、receipt index/L1fee、source，私钥/auth/raw签名内容不落日志。c2普通准备任务另做对手2/3/4腿反应分布与我方全栈ms差；发送器只提供已证时间字段，不假装自己已有全栈检测/报价阶段。

## 一级16:28Z v2意见（取代前文两route各1estimate/BR需支持估算要求）
- 所有先前17:40–18:45标注均为一级估算错误，内容有效但实际约16:00–16:25；执行证据用真实UTC。
- 删除作废的库存200USD/单笔100USD声明层（原位改，不删任何文件）。保留零值selftransfer/动态gas/只控gas预算/100笔/72h/停止哨兵/LIVE默认关。
- dry-run estimateGas统一官方公共RPC rpc.mainnet.chain.robinhood.com无鉴权，只1次真正只读estimate，不签名。这是用户明确要求的HTTP只读，不是新feed连接或实盘启动；禁止新官方feed连接不能误解成禁止这次只读HTTP。
- rh_official/eira_az3/blockrazor_us URL及auth引用从现有C020 fund config运行时读取；codex仅处理引用/公共字段，不打开secrets或输出credential。估算来源official，不冒充验证BR/EIRA提交鉴权；future单笔submit仍显式chosen route、不fallback/重试。
- NTP send_ns/txhash、现24h录制firstrecv_ns/seq/frame、receipt block/index，三route分组p50/p90；对手2/3/4腿基于可核trigger→arb对，无法因果/未同钟UNKNOWN。输出我方各route send→feed和对手reaction及我方P4/int6实际feed→decision→send相加的ms差表，缺全栈数据UNKNOWN。
- 最终三route授权集合由用户在新信封原文定，本代码支持三路公共引用，但没有任何发送授权在本单发生。保留已存在文件只原位修，曾违规删除自己新风险配置的偏差记录留报告，并核原路径恢复，不再删。
