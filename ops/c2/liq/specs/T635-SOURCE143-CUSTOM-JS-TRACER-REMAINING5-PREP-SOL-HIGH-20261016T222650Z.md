# T635 仅离线准备 source143 custom JS tracer + 同T600余5 reader

执行器必须gpt-6.1-sol / high（用户明确指定复杂VM语义），不得另派模型。无人值守直接落实文件/运行离线测试，不只给计划。作者不是独自在仓库；所有产物只在新OUT，不回退/覆盖他人变更，不改主仓/旧T595/T633/T634/collector a319，禁止commit。
ROOT/OUT: /Volumes/My Passport/Local-Migrations/codex-t2/c2liq/t635-source143-custom-js-tracer-five-reader-sol-high-20261016T222650Z/evidence
TMPDIR: /Volumes/My Passport/Local-Migrations/codex-t2/c2liq/t635-source143-custom-js-tracer-five-reader-sol-high-20261016T222650Z/tmp

**当前权限：0RPC/0SSH/0远程写/0生产操作/0资金key签发。余5未批准支出。不创建approved=true，不运行reader --run。** 禁curl节点/网络探测、启动服务、改代理/节点配置。文档研究仅限官方HTTPS文档/源代码，可读下列链接，不读节点/账户/密钥。代码与测试最多3文件：`token_storage_tracer.js`、`remaining5_reader.py`、`test_remaining5.py`；测试JS harness以内嵌字符串运行，数据/请求/日志/报告/manifest不算代码。不得再添模块/脚本。只本地外置盘离线运行，不下载/安装依赖，不在实盘机/节点编译。

## 1. 官方API与精确5请求方案（必须出可审说明/原JSON/SHA）
用户指定文档 https://geth.ethereum.org/docs/developers/evm-tracing/custom-tracer
相关官方 https://geth.ethereum.org/docs/interacting-with-geth/rpc/ns-debug
官方实现 https://github.com/ethereum/go-ethereum/blob/master/eth/tracers/api.go
RPC参数类型 https://github.com/ethereum/go-ethereum/blob/master/rpc/types.go

Root已读：JS tracer要求result/fault；step/enter/exit可用，enter/exit成对；log对象复用必须复制原始值；error时其它log字段不能用；getState/getAddress/getCaller/getInput/getDepth与frame enter/exit API以文档为准；Geth大整数不能转JS浮点丢精度。
**不能把RPC BlockNumberOrHash的RequireCanonical字段存在等同于debug.TraceCall实际检查其语义。官方master TraceCall当前hash分支直接api.blockByHash；请核解析与执行两层，再给选择/理由。节点实际支持未知，不准探测或猜测。** 官方说明与实现的状态锚也须写清，不把eth_simulateV1的parent语义误套此处。不得擅自用txIndex/state/blockOverride。

拟顺序严格5条、id6310..6314：eth_chainId；eth_getBlockByNumber latest false；eth_syncing；一次source143 custom debug_traceCall；eth_getBlockByNumber 原N false。给每个role/order/ID/精确原body/sha/bodybytes/index。trace参数2是否采用同N blockHash+requireCanonical对象，须依据官方实现提交清楚选择（若该方法不保证requireCanonical，不能虚称保证；可提出精确hash+最终N头比对的方案，但先仅提案待T1审）。失败停止，不改块号/不用latest作trace/不fallback新探测。

## 2. tracer：只原始observables，必须正确VM执行前后/回滚语义
限定三个token的storage context（代理DELEGATECALL保持代理storage身份，不当新token转账）；token列表从原calldata及既有同N原件确定：RH WETH0x0bd7d308f8e1639fab988df18a8011f41eacad73、0x5fc5360d0400a0fd4f2af552add042d716f1d168、0xaa07a0e9209e16ac99708c3ec70159c6ef3128a3。不凭代币名称、标准slot0/代码外观猜零税。捕获相关SLOAD/SSTORE执行前值、**实际完成后**值、64B KECCAK preimage/执行结果、frame/caller/calldata/depth/code与storage上下文，供未来与真实balanceOf语义绑定。
SSTORE step是执行前：栈上拟写值只能叫proposed，不能叫已写；必须到确实执行完成后观察实际db状态。OOG/fault/未完成/缺上下文一律UNKNOWN；不能在fault读不可靠stack/memory。退出/revert/祖先revert要标注状态，回滚帧不得当持久改动；result(db)的最终状态与步骤曾见状态分开。SLOAD/KECCAK结果同样不能预填，64B内存越界/扩展/错误key/preimage/未知slot保持原始诊断而非“已证balance slot”。零化/存储/slot关系不可虚构。
只产可核原始observables和UNKNOWN/截断/错误标志，禁止PROVEN/eligible/zero-tax资格标签。硬界事件数/帧数/内存/累计输出字节，最终RPC响应含envelope<=128KiB；不得先攒无界数组再截断。ASCII hex/UTF8长度要实测，长calldata/错误文本亦限长且标UNKNOWN。tracer timeout5s，无额外RPC。全部观察只覆盖历史精确点，不外推生产范围。

## 3. 五条reader最小定向改动与已审边界复用
冻结只读基线：/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/onchain-arbitrage-research-b5afe3/ops/c2/liq/t621-collector-eof-only-native-review-intake-20261016T213631Z/originals/scripts/collector_t618.py
SHA a319ffb04fa48fd67db838d7efbd8d0414625b29e0dc6b4885de7af21bef6c32。原27集：/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/onchain-arbitrage-research-b5afe3/ops/c2/liq/t632-t600-approved-frozen27-once-20261016T220346Z；req/resp+carry均已ARTd2d752ce180a929a9148f66f63c0bb9dcf385119。
reader仅为本五条最小适配，不改a319文件/不新建通用采集框架。可复用其HTTPTransport（已修Content-Length EOF）、response_valid、read_carry/hashchain/append/O_EXCL等；若因新role/index/时钟要求复制相关逻辑，必须出逐行最小diff，边界无关部分机械一致，解释任何必要差异，不重写新transport绕原硬帽。
 endpoint固定http://192.168.3.111:8547、target /；无redirect/retry/fallback、HTTP错误/JSONRPC error/未知/健康失败即停；5rps；15s原HTTPtimeout不得放宽，trace5s；原16MiB/总256MiB/总logical25000不变，本custom trace响应另更严128KiB。partial原样保留、失败attempt照计数，包含已有Content-Length62/实际45真实HTTPResponse负例回归。不得read cap+1、先写后判累计或把短EOF冒complete。
当前research carry必须接续：logical6309/raw5686/payload3854582；diag已27且DIAGNOSTIC_ID仍原T600_SOURCE143_EXACT_TRACE_DIAGNOSTIC，不能换ID/genesis/重置累计。文件55行SHA aa312fc2745e9bf351207cda1d74fee0f8ea8fd86470537ef5171f003de0ff6f、尾row783ab2076d65728dd902881b5827f321a7117dfdc5bcf2ddb583605bea982ec4。
 本地快照/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/onchain-arbitrage-research-b5afe3/ops/c2/liq/t632-t600-approved-frozen27-once-20261016T220346Z/originals/shared/carry.jsonl仅离线测试；未来run须现取research同flock、鲜核已27/counter/tail/原SHA，计划5封顶32，逐attempt守cap，不重跑旧27/失败旧attempt，不允许因不同diag_id重置。失败部分保留不能复位重跑。复用研究目录/carry，不碰生产钱包锁/账本；实际新output路径先仅草案，未经T1不stage/初始化任何远程目录。
新增逐RPC真实client transport发起/完成的monotonic_ns+UTC原证，明确每个timestamp的调用位置与含义（发送尝试、request完成、headers/body完成/错误），不拿落盘mtime或外层假时刻冒wire精确时刻。失败也记时间/attempt，UTC回拨与mono缺失不得伪绿。这些仅家庭诊断客户端时延，不冒Ohio sender300ms。
 reader默认仅preflight；--run必须新的未获准批准记录/指纹、非fixture正式路径/边界才能进入。**本任务只写代码与数据，不生成批准=true、不用真实HTTPTransport跑测试、不取共享远程锁。** 原legacy531942dc永久不改。

## 4. 已有source143身份与原字节不可改
原主请求：/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/onchain-arbitrage-research-b5afe3/ops/c2/liq/t632-t600-approved-frozen27-once-20261016T220346Z/originals/raw/requests/5685-6308-debug_traceCall.json
SHA f3ea217a989fd68f44e845c8381a01d88cc98a4c3adcf5aaa0289dd3dfb29434。
原final calldata1220B/SHA670c96f49982736b74797aa36bb71f7f9a1781713a9b9c7f0b146a66d2b94fb9，minProfit36598387595494；from0xb9848821eeffeec00f0ca06ec3155f6f2b9fa91a、to0xfa63e26dcd9524fe7b55ff69b9bf13934f919abe、value0；N90211074/hash1e72fa084f8b131116dff7cdaf05f7cc539f90d4a1c74bf1590c6f3bec99e895。inner tx字典/字节完全原样，禁止新增gas/fee或降minProfit，只换外层tracer配置与据官方给出的同N锚方案。无state/block overrides。
实际原trace：/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/onchain-arbitrage-research-b5afe3/ops/c2/liq/t632-t600-approved-frozen27-once-20261016T220346Z/originals/raw/responses/5685-6308-debug_traceCall.json SHA914329a6014b4de0d064b28cb9aa930917fdfa23e40d780f5f15a5b8b30d6631。
矩阵/指针：/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/onchain-arbitrage-research-b5afe3/ops/c2/liq/t634-t633-offline-trace-matrix-intake-20261016T221948Z/originals/BALANCE-MATRIX.json（c9a37e47）。正文两处抄录勘误：腿2recipient before为/result/calls/2/calls/1/calls/5，腿3before为.../calls/10；JSON矩阵本身正确，旧正文不改。Morpho名称由冻结Sol:12 MORPHO_BLUE=9D53…与trace同，已获Root确认。现有余额可见矩阵不能补齐pool输出扣减/EXEC付款后/贷款方净额；新tracer也只提供原观测，不承诺生产税资格。

## 5. 离线测试/交付/审查前止步
至少测：代理DELEGATECALL同storage不双算；SSTORE执行前vs实际完成后；OOG未完成SSTORE；子帧/祖先revert回滚；错key/preimage；未知slot/缺上下文；64B KECCAK边界/结果实际捕获；事件/帧/字节cap；已有27+5==32、再+1拒、旧attempt不可重跑、carry不reset；HTTP EOF/累计硬帽负例；role/header/hash/ID错与失败停无fallback；逐RPC时间字段真实取样、异常路径也保留。
 可用已安装node执行JS tracer本体加文档API shim（harness放第三个测试文件），不能仅Python复写一个伪tracer测试。若无真实Geth本地环境，明确“API shim离线测试≠RH真实支持”；不得凭fixture声称已在Geth执行。所有网络socket在测试进程内拦截，远程0SSH/0RPC；不做依赖下载。
交付：3代码文件/源码SHA、最小diff(a319→reader或复用清单)、官方API与block锚决策说明（支持与未知分列）、固定5请求精确body/SHA/index、完整离线command/stdout/stderr/rc/失败旧件、输入与输出manifest、REPORT-T635.md、后续独审所需清单。打印工具输出每次<=200行/12KB，仅相关路径，不全仓git status。作者完成后停，**先非作者独审再交T1，当前不执行余5**。任何无法正确实现的VM语义如实UNKNOWN/缺口，不以猜测补绿。
