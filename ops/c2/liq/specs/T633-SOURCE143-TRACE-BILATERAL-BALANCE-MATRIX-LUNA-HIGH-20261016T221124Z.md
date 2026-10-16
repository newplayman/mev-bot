# T633 已授权离线历史callTracer逐腿双边余额归因 — gpt-6-luna high

你是三级执行器。无人值守直接执行到交付，不只出计划；不另派代理。仅本OUT新建分析脚本/报告/离线测试，不修改任何生产/候选代码、输入、旧原件或git。作者不是独自在仓库，不回退任何他人修改。报告用简体中文。

ROOT/OUT: /Volumes/My Passport/Local-Migrations/codex-t2/c2liq/t633-source143-trace-bilateral-matrix-luna-high-20261016T221124Z/evidence
WORKTREE: /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/onchain-arbitrage-research-b5afe3
输入仅已有本地文件，不新RPC、不SSH、不curl/web/网络、不取key/签名/发送、不生产启停/锁/账本写，不stage远程。临时目录仅/Volumes/My Passport/Local-Migrations/codex-t2/c2liq/t633-source143-trace-bilateral-matrix-luna-high-20261016T221124Z/tmp。所有代码和重活在本地外置盘完成，禁止在实盘/节点机运行。不要使用Gemini或其它模型。

## 任务1 源与状态绑定（只读，原件不得改）
已完整归档T632: /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/onchain-arbitrage-research-b5afe3/ops/c2/liq/t632-t600-approved-frozen27-once-20261016T220346Z
- originals/raw/requests/5685-6308-debug_traceCall.json SHA f3ea217a989fd68f44e845c8381a01d88cc98a4c3adcf5aaa0289dd3dfb29434
- originals/raw/responses/5685-6308-debug_traceCall.json SHA 914329a6014b4de0d064b28cb9aa930917fdfa23e40d780f5f15a5b8b30d6631（30592B）
- originals/READBACK-MANIFEST.json提供27请求/响应和carry/proof/approval原字节索引，ROOT-RAW-CHECKS/ROOT-SUMMARY辅助记录。27对完整原件保留；请求N90211074(0x5608302)无override、from真实owner、to真实EXEC、原final完整bytes、原minProfit36598387595494未改。真实runtime14231B/adc63869382c378d3d5447e3dd17919e9b4d4e6406a8a23baad47d6ceb96e8d4，前后Nhash1e72fa084f8b131116dff7cdaf05f7cc539f90d4a1c74bf1590c6f3bec99e895。
- trace是真实历史只读模拟，不是上链收益；gasUsed0x79612不能冒含L1。
- research carry已从6282/5659/3571161到6309/5686/3854582；文件/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/onchain-arbitrage-research-b5afe3/ops/c2/liq/t632-t600-approved-frozen27-once-20261016T220346Z/originals/shared/carry.jsonl，SHA aa312fc2745e9bf351207cda1d74fee0f8ea8fd86470537ef5171f003de0ff6f；row55，末row783ab2076d65728dd902881b5827f321a7117dfdc5bcf2ddb583605bea982ec4。此任务不得追加任何行，不重跑任何RPC。
- 原冻结Sol源码供解释，不改：/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/onchain-arbitrage-research-b5afe3/ops/c2/liq/t420-smoke-qualified-readonly-20261016T085140Z/stage/package/ArbExecutorV3.sol SHA1244a476794bc4023e38b4abc2f66e9ea0ad2d24fa0acf4243364b56c2d8114e；_runLeg前后_balance(tokenOut)、callback付款前_balance。既有代理/impl码在这次27读内同N，不凭币名/代码外观猜零税。

## 任务2 可复现frame索引与逐腿矩阵
写独立离线脚本（输入参数明确/原SHA校验）和FRAME-INDEX.json、BALANCE-MATRIX.json、REPORT-T633.md；保留实际命令/stdout/stderr/rc与输出manifest。不改旧文件，不生成伪RPC。
按真实RPC result深度树列JSON pointer（例如 /result/calls/0/calls/1），解析CALL/STATICCALL/DELEGATECALL的from/to/input/output/error及真实调用顺序。从原calldata解析3腿纯V3路线、pool/token/方向/金额/minOut。严禁根据期望数字填结果。
每腿分别列：名义swap输入/输出量、真实recipient余额前后及增量、pool输入token余额前后及增量、付款账户可见读数与缺失的付款后读数、pool输出侧余额扣减是否直接可见；每一个数必须绑定frame JSON pointer+原始hex/bytes解析方法。DELEGATECALL属于同一次token操作的内部调用，不能把其重复返回/transfer多算一笔。
Root已观测61frames/17外层STATICCALL balanceOf、无root error（无output键不是错误）。自行重算并解释计数定义，不能把61/17硬写成验收成功。每腿recipient实际增量=名义输出及pool输入差可见；请用原frame逐条证实，不把“trace只有名义日志”作为结论。EXEC WETH初始0→归还后233657375154943可见，仅历史模拟余额差，非已赚/非生产税许可。

## 任务3 缺口逐项明确与最小提案
明确没有直接可见的：pool输出侧扣减、EXEC中间币付款后余额、贷款方前后净额（若确有可见例外逐pointer说清，不强行制造缺口）。名义transfer参数/Transfer日志不等于真实扣减；余额净额也不能单独证明所有税方向。
给能够改变判定的最小补证方案/具体请求类型与预算（逐项0/1/...读、字节帽、是否可在原N/同一模拟内部观察）。**余5读未获准，本任务0新增RPC**。若5条不足/方法能力未证，明确不可行/UNKNOWN，不虚报已可取。不能将额外call同N链状态当原模拟中途状态。未来实时候选300ms含全部准备时间，不排除异步/审证时间。
历史精确单点不得外推生产金额/方向/区块/codehash范围，不翻production_eligible或PROVEN标签，不改税闸，不设计预塞未来recordSHA/mono的闭环ART。

## 任务4 必要离线复现与真实性
运行离线分析和必要负例（输入SHA/指针/DELEGATECALL去重或观测缺失），网络socket禁止；可脚本内临时socket拦截保证测试不联网，禁止全盘扫描。原样保存输出与exit、source/input/output各SHA。
不能声称生产PASS/全链ACCEPT。实际错误记录UNKNOWN并交报告，不为绿改输入。复核根已收C3数据不重做，0资金动作。

输出只在OUT，不commit，不动TASKS/REPORT主仓。完成交回路径、manifest SHA、实际测试结果、最重要余额矩阵/缺口与预算。每次工具输出限制≤200行/12KB，只读相关路径/局部段，禁止全仓git status刷屏。截止20分钟检查点，不为截止伪造完成。
