unattended, do not ask Proceed. Execute the full task now; a plan alone is a failed delivery.
你是t2-liq三级，R044已授权2h之后事后B对照，新真实数据执行任务，agy gemini-3.8-flash-high，45min绝对预算；不自行升级，不等待Proceed。R044优先，只在本worktree自己的helper/tests/report提交；禁止改其他branch，删除/reset/forcepush。
绝对禁止：任何真钱/发送/签名/钱包/key/secret/env读取，SSH/Ohio/节点连接，网络/RPC/Alchemy/feed/WSS，生产或~/rh；仅本机离线。不要做新的全量collector；现存B包collector逐块header70015次超剩预算，根已停止这种路径。
复用本分支d0709635 tools/r044_match_analysis.py（根原21tests PASS），仅允许新增schema adapter/离线partial evidence调用helper，不改A引擎，不把synthetic混真实，不放宽complete coverage门禁。原CLI要求完整header+receipt；真实尚缺receipt/header/trace/prices，不能伪造manifest complete。
真实输入全冻结：/Volumes/My Passport/Local-Migrations/codex-t2/r044-shadow/20261010T202745Z-formal-frozen/ 下formal/decisions.jsonl、tri_decisions.jsonl、bridge.range_ledger.jsonl、rpc.responses.jsonl.gz（真实上游raw JSON-RPC）、pack/inputs/watchlist.json（SHA cba2118253b05847ef45f3f32a022f307cd54ddf5a9c0dd33a4dee0674ce886f，1080池）、tax_cache.json、pair_persistence.json、INPUTS_MANIFEST.json、FROZEN_SHA256.json。
不查大父目录/rpc_raw/secrets/*.env。raw压缩文件必须流式处理，避免所有2GB解压内存；输出/cache/TMPDIR均本out外置盘。
根运行已PASS：window85297598..85367609，69994/70012=99.9743%，尾18且关机1006，根允许尾伪失败但经济对照尾段仍缺证；formal请求52509/100000，剩47491，只根能按原ledger启动授权gate。引擎不含hook模型，hooked池out-of-scope，tax约69.54h过时，trace/同块价缺证UNKNOWN。
目标：复用B包对每条两腿/tri decision，列block/cycle池&tokens/规模/估算gross&net及status、recv到decision延迟、N..N+3窗口有无同一pool组合且真实方向一致的Swap tx候选/执行者未知；缺receipt不能确认执行环路或套利利润，候选只是CANDIDATE_POOLSET_MATCH。原始engine two_leg每行signals list可能空，tri cycle结构，按真实schema适配，不因旧parser不适配返回空就说0。每个decision可复跑CSV/JSONL，有效信号/无信号行分母拆开；三腿state_complete=false/gas estimate/过时tax会限制经济可计算，Unknown保持Unknown。
raw.rpc.responses JSONL每行ts/methods/response_raw，response_raw可能JSON字符串或list/object；只提取对应eth_getLogs结果，按blockHash/tx/log identity去重，冲突隔离，使用可信V4manager 0x8366a39cc670b4001a1121b8f6a443a643e40951，strict ABI/方向/已冻结token mapping，missingmapping UNKNOWN。range ledger只存filtered log identity+block，不能当Swap amount。保留日志源行/原始SHA，抽样≥3真实案例完整tx/block/idx/log/pool/direction，不猜EOA或净利。
对手完整txreceipt缺失时，从日志只能池组合候选，执行者UNKNOWN、hit/FP/FN/可达净利/day UNKNOWN，另给可证pattern counts/coverage；无人执行不能叫FP，缺receipt不能叫漏报0。
交付小helper tools/r044_formal_posthoc.py与有意义schema/missing evidence正负tests；out data下逐decisionCSV/JSONL、候选tx去重列表、unknown缺证表、summary、manifest+sourceSHA、commands实际输出。REPORT-R044-B-FORMAL.md≤25行，基于结果变量三档，未知经济低成本待命；DEGENERATE独立列出。不得硬写结论。
如确实需要补raw：只输出root可审read-only采集计划JSON与collector helper（不运行），方法仅eth_getTransactionReceipt/eth_getBlockByNumber和最后N+3 getLogs≤10块，localhost gate18600 only，不含任何key/URLupstream；按已有logs复用，计划总请求<=剩47491且保留余量>=1000，不能70000逐块headers；receipt tx列表可确定prioritize实际候选，明确partial不能装全链完整。根后续验收后执行。
结束commit/SHA/status/实际测试输出并退出，由根验收。不提交大raw、不改共享TASKS/INBOX/board，不派新agent。绝对45min。

1. **脚本里禁止预先写死任何结论性句子。** 所有结论句必须由判据变量拼装、能随数据翻转。
   明确告知「结论为负是可接受、甚至预期的结果，不要粉饰」。
2. **禁止用形容词替代计算。** 任何「一致 / 印证 / 接近 / 优于 / 充裕 / 稳健」必须紧跟数值与差值；
   做不出换算就写「无法折算，原因是 X」。
3. **判据退化要自己发现并报告。** 分母接近 0、某档 n 过小时显式标 DEGENERATE 并排除出总判，
   不得混入总裁决。


根第一次真实任务验收：8 tests PASS/full replay数字一致，但核心FAIL，升级flash-high第2档一次，45min。本任务out改为 /Volumes/My Passport/Local-Migrations/codex-t2/r044-shadow/B-formal-posthoc-high/data，所有测试tmp也外置盘。
阻断逐一修复：
B1 V4 caller负delta0/正delta1才zero_for_one=True，与V3相反；根完整真实ABI shape反例已证相反。
B2 生产strict topics/data长度(V2 3topics/4words，V3 3topics/5words，V4 3topics/6words，canonical字段type)，截断/Algebra/不可信manager/missing token mapping/hook未知/非零hook不得direction匹配；分开unknown/outofscope，不静默舍弃。源码测试当前只造2worddata误称strict，换完整正例并恶意反例。
B3 两腿production dec_directions=None从未验direction；从真实token路径/order方向+cheap/exp池映射导出各腿方向，有缺证只能POOLSET_ONLY_DIRECTION_UNKNOWN（不得混入direction-confirmed candidate）。tri每腿方向逐一核；samepool多swap不能最后一个覆盖，应保守AMBIGUOUS。
B4 去重payload不一致必须隔离conflict；缺blockhash/tx/index/logIndex/错from排序不得默认0；冻结SHA missing/mismatch必须main failclosed停止，不继续运行后打印FAIL而提交统计。
B5 两腿matched是每signal计数3545，不能用43402/24876行分母，应signal3545/150933与unique decision matched row count/24876分别算，所有gate_outcome细分，非order不能叫可出手；latency按原decision行统计，不按signal重复权重。tri state false34298与engine34308差10要写统计口径原因，实证查数据。
B6 根窗口end85367609，完整N+3应85367612，原tail只到raw当前max85367594错；取正式run_config/acceptance边界，不用最大可见swap决定范围；负匹配若日志窗口覆盖不足UNKNOWN_TAIL，禁止NO_MATCH当confirmed negative。
B7 verified economic n=0，missing receipt/prices/native economics DEGENERATE独立，候选sample大小不代替经济分母；三档低成本待命。根接受运行PASS不意味着B完整。
B8 报告首行[DONE]/[BLOCKED]，≤25行，改成helper实际自动生成，不能手工把报告写作另一个静态稿；n0/n1/n多数量随fake回归翻转，不能总成本0 (计算时耗非0，成本未知)。
B9 原补采plan有allowed methods但无可执行body，只列txsample10，真正838名单另文件，有848数字不等于可运行；若提交计划提供全部RPC payload/cap/noheader爆炸、每getLogs≤10块并明确N+3缺段、总elements可动态算<=46491/保留1000。本轮严格离线，根不执行未审计划；不绕过localhost统一gate，不重置52509状态。
不要为了覆盖率而编造headers/receipts/native/prices。输出逐decision有候选/raw严格方向和partial证据，无法可信确认保持UNKNOWN。3真实原始案例需完整hash/block/idx/log/pool/delta来源与重算，不要只给5个missingmap samples。沿用新一级22:12Z两轮规则：本轮若仍缺部分，根可收可证分母/schema/明确UNKNOWN，不能强造经济结论；高档不替用户扩权限。
提交本题helpers/tests/report、manifest和实际commands，退出待根。
