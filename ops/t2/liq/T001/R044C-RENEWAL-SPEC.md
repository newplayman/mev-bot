unattended, do not ask Proceed. Execute the full task now; a plan alone is a failed delivery.
你是 t2-liq 三级执行器。新任务R044C，一级23:38Z明确直接luna medium（gpt-6-luna model_reasoning_effort=medium），60min绝对截止，必须全量真实离线结果/代码/测试/补采器，不只交计划。核心对照不适用两轮收口，不自行改口径、不自升模型。
只在本worktree修改本题code/tests/report；禁止删除/reset/forcepush/改别人branch/共享TASKS/INBOX。禁止真钱/发送/签名/钱包私钥/live/生产/~/rh/feed/WSS。代码agent不得Ohio/节点SSH；本机只读数据分析。任何key/env/secrets均不得读取打印复制。key3仅根启动新统一gate引用；旧formal账本52545和raw完全保留、不重置。
key3本题请求<=20000元素（batch逐元素记账），全部经根准备的localhost gate，429/额度错误锁存停，不重试、不换端点；不把20000当20000个HTTP batch。根尚在核key3文件路径，本轮先推进所有离线工作，补采器先fake测试供根审；不可猜key3/读secret/自行起代理或找上游。若根生成本out ROOT_GATE_READY.json(含localhost endpoint和cap)才可用其中gate采集，其它网络一律禁止。未ready不循环等待、不在报告说核心完成；交可运行stage1+collector+stage2，缺raw标PENDING_ROOT_GATE，根接手执行/原预算续作。
输入仅冻结 /Volumes/My Passport/Local-Migrations/codex-t2/r044-shadow/20261010T202745Z-formal-frozen/：formal/decisions.jsonl、tri_decisions.jsonl、rpc.responses.jsonl.gz、bridge.range_ledger.jsonl、ACCEPTANCE.json、metrics.json、run_config.json、run_invocation.json；pack/inputs/watchlist.json、tax_cache.json、pair_persistence.json、INPUTS_MANIFEST.json、FROZEN_SHA256.json。窗口85297598..85367609；N+3尾到85367612。
额外已采34完整receipt和尾581logs在 /Volumes/My Passport/Local-Migrations/codex-t2/r044-shadow/B-formal-posthoc-high-root-review/fill-evidence/posthoc-root-fill/raw.jsonl（每行request+response_raw），root-fill-accounting.json；这是偏选样本，不是对手全集。旧B匹配34/153与8/269均未接受，不能用为全集或hit结论。
所有outputs/TMPDIR/cache只能本out/data外置盘；大gzip流式解析，禁止全部解压Mac主盘。raw不可变，冻结SHA mismatch failclosed；合成测试/report只能fake testout，绝不能覆盖真实报告（上轮此失误已发生）。真实报告在真实pipeline最后生成，真实数字与summary逐项对账。
正式固定口径（以下五条原文，不得改动）：
1. **对手原子套利全集**：窗口 85297598..85367609 内，凡触及 watchlist 非 hook 池、且在同一 tx 内有 ≥2 个 swap 事件的交易，取其 receipt，用 Transfer / WETH Deposit / Withdrawal 算 tx.from 及其 to 合约的逐 token 净变动；同一资产首尾闭合、其他资产 ≤dust 的才算套利（若 gen 的 `cycle_closure.py`（G-024M）已合入就直接用）。记下：块号、idx、池集合、起始资产、毛利（原生单位）、gas。
  2. **命中（Hit）**：我方 order 的信号块为 N，池集合 ⊆ 某笔对手套利的池集合，且该对手套利落在 N+1..N+3 块。
  3. **漏报（FN）**：对手套利的池全在 watchlist 非 hook 池内，但 [N−3, N] 内我方没有任何池集合有交集的 order；分开记"我方根本没信号"和"有信号但没下单"。
  4. **误报上界（FP）**：我方 order 在 N+1..N+3 内没有任何对应的对手套利。可选：在 N 状态下用 `eth_call` 复算报价，区分"真有利润但没人做"和"报价错"。
  5. **可达净利**：对 Hit 取对手实现的毛利减去我方估算 gas，给出分布（p50 / p90 / 合计），并按 2 h → 日化；USD 换算用同块池价，换不了就保留原生单位。

解释边界与验收：
1 先从真实成功range RPC raw完整日志筛窗口内“触及watchlist非hook池且同tx≥2 Swap”的全量tx列表，不只order关联34。可信pool/address+token mapping、hook status明确；missing mapping/hook未知/outside各分母单列。不能因fullraw返回非watchlist其它pool就漏掉mixed tx。完整ABI/topics/types：V2 3topics4words，V3 3topics5words，V4 3topics6words、RH可信manager0x8366a39cc670b4001a1121b8f6a443a643e40951；V4 caller负input正output与V3相反。log身份去重payload冲突实剔除整tx而非只计counter。raw包括最后未交付range，空块覆盖用range成功区间证据，不能用最大有Swap块当覆盖末端；把尾581logs并到immutable evidence视图。ordinary Algebra/Pancake异ABI不可拿2words猜标准V3。未知分母不可装完整。
2 新模块已合 tools/onchain_research/cycle_closure.py（根当前HEAD有它），优先直接复用analyze(tx,receipt,dust,chain,wrapped_native)。现仅标准V2/V3 swapcount，因此RH V4需本题显式可信适配/扩展或把“strict RH swap事件计数”与公共flow module分开，不能把fullclosure UNKNOWN全部等价无套利；observed_token_cycle与full economic closure分列。Transfer全tx actorfrom/to分别保存，不因to共享就合并EOA实体。WETH地址必须来自primary已冻结证据，Deposit/Withdrawal与Transfer不得双计；未知native内部流保持unknown并单列风险，不能冒充全经济证明。dust阈值明确按token raw_units预注册（缺decimals默认0严格）；同资产有真实out和in且其他资产<=dust才计固定口径观察闭环，净delta与gas保留符号，亏损闭环可计模式但不得叫正收益。
3 Receipt优先batch（每次<=12elements/ gate滚动12rps）；tx input/value/native需tx证据，可按候选所在block调用eth_getBlockByNumber(block,true)一次取全部tx并join，只对必要块，不全链70000headers。已有34receipt复用，新receipt+必要block tx+定价calls全合计<=20000，不够照实覆盖缺证不排除无法查到的交易。采集计划要全payload并算预算，计数请求前持久增，batch逐元素，quota/JSON-RPC error立即stop记录脱敏raw/no retry，不自动follow redirects或环境proxy。保存每个request/response/time/SHA/ledger到本out，方法只eth_chainId/eth_getTransactionReceipt/eth_getBlockByNumber/eth_getLogs/eth_call（可选报价同块定价）。key3上游URL从不出现在代码/argv/日志/报告。
4 我方“order”来自真实signals.order有效载荷（已测269个，必须自行重算），不是所有150933signals/gate_outcome order270或非order评估。Hit按N+1..N+3排除N；FN [arbN-3,arbN] 分开根本无信号/有信号无order，watchlist全内条件从正式集合核。FP是“没有对应套利的order”上界，不是证明报价错误；分母支持269个order和明确dedup订单key，不要signal与row混除。匹配只按一级池集合定义，不加未授权direction闸门改变口径（方向仅审计列），一order多arb与一arb多order给明细但净利合计避免doublecount，给明确去重方法与另列raw匹配数。
5 可达净利依口径gross - 我方估算gas；不同资产单位不能相减，gas nativewei换成起始资产需同块价，缺价保留毛利原生raw和gas_native separately与net UNKNOWN。不用链上对手gas冒充我方估算，不能零税/过时tax当真，不能把gross同amountIn规模叫利润。USD同块pool状态或已冻结可信price证据，换不了就native单位，日化=2h合计*12并标coverage/可达假设；p50/p90按资产分别，不将多个代币raw相加。
6 对照输出逐order Hit/FP_upper/UNKNOWN，逐竞争者FN/no_signal/signal_no_order/covered；3Hit/3FN/3FP候选原始case路径给根逐字核；少于3全列标DEGENERATE，不伪造cases。若卡闭环/pricing/missing tx，到具体步骤输出失败/缺证表，不一句UNKNOWN收口。报告<=30行首行标签，三档动态经济口径，Hit/FN/FP有足够原始全集证据则算，不可因为缺价格就把所有统计都UNKNOWN。
交付 tools/r044c_atomic_comparison.py、tools/r044c_readonly_collector.py（可与主脚本同文件但模式清楚）、tests/test_r044c_atomic_comparison.py、ops/t2/liq/REPORT-R044C.md；out/data下universe、raw cache、闭环tx明细csv/json、逐order/counterparty对照csv、summary/manifest/sourceSHA、3x3case indexes、实际commands/stdout。代码tests尽量复用公共module，不修改别线已合模块除非最小RH参数兼容扩展并独立测试。最后commit仅本题文件、输出SHA/status/实际测试，让根验收，不发新任务/不自spawn。
1. **脚本里禁止预先写死任何结论性句子。** 所有结论句必须由判据变量拼装、能随数据翻转。
   明确告知「结论为负是可接受、甚至预期的结果，不要粉饰」。
2. **禁止用形容词替代计算。** 任何「一致 / 印证 / 接近 / 优于 / 充裕 / 稳健」必须紧跟数值与差值；
   做不出换算就写「无法折算，原因是 X」。
3. **判据退化要自己发现并报告。** 分母接近 0、某档 n 过小时显式标 DEGENERATE 并排除出总判，
   不得混入总裁决。


最新一级授权2026-10-11T00:42Z：同luna medium续作20min，补完4251计划元素和18缺口、tx/WETH/gas闭环，不算升级/第三轮审；总key3任务20000不增，实际余5323。最新00:40Z裁决允许按部分样本保留已证Hit/FN/FP。旧23:38Z不收口规则由新裁决取代；禁止把partial计数变全量rates。完成后根会接R044D，不自行派下一项。
原树bf479927继续，在本树out/r044c/data原真实cache继续。根已将pending r044c-14665从Ohio原gate已保存raw按IDs校验恢复，本机raw文件新落盘、原ledger只追加complete provenance行，原ledger快照保留；没有重发任何RPC。Collector现应无未终态，现计数14676。READY已更新在本树out/r044c/ROOT_GATE_READY.json，endpoint18600；cap_elements19999是累计Mac元素cap（包含已14676），剩5323，另根预飞1即C总20000。严禁将remaining5323当本机累计cap或者重置count。Ohio同formal账本累计67222/cap72545，12rps，429即停。
立即先续已有collection_plan_receipts.json，只发未完成4251元素，全部SHA/ID/ledger核。不要重新stage1解析460MB输入。gap_logs18含18block必须补，新增candidate receipt在余预算中择证不得遗漏装完整。阶段2仅离线更新，不重发已完整payload。max-inflight<=2保持12rps安全，网络错误/UNKNOWN stop不重试；输出真实完成/未完成数和root可对账。
根已15tests+真实stage2精确equal+3x3 rawaudit，但发现：
A 两个Hit样例缺fulltx(value=None)，WETH Deposit/Withdrawal wrapped_native=set()未解码，禁止其原子经济闭环；公开已有watchlist/token归属不能当WETHprimary身份。只可从本仓允许docs/已冻结primary地址元数据（小范围rg，排除secrets/*.env/rpc_raw，不扫描target）取有据RH wrapped地址；若原输入不含证据可按授权gate只读eth_call代码/metadata最小补证（计余配额）并保留为什么不足。WETH识别必须有据，不猜chain ETH。Deposit/Withdrawal与Transfer避免双计；native缺traceUNKNOWN不等于无套利。模块RH参数适配有fake E2E证明，固定同assetin/out+othersdust0观察口径保持，零净流仅cyclepattern不是正收益证据。
B gas字段在真实order_payload：gas_estimate_units=474834、gas_price_wei=20106000（样例），你读取signal顶层总null。按order载荷取真实每单gas字段与source/税unknown，不能写死示例；每Hit按资产gross并我方gas separately，有同币换算才net/日化，缺定价写具体缺步骤。不能用competitorgas当我方。
C decode_swap只有topic长度，缺indexedaddresspadding/typedbounds(V3 uint160 uint128 int24 signextended，V4金额int128/signextension与sqrt160/liquidity128/tick24/fee字段RH原schema)；失败counter和tx隔离，不猜非标准ABI。不要改池集合Hit口径为direction，方向仅审计。
D 完整tx到手后重新校actor全部token/net/native；3x3case重选完整tx真实样例，亏损/零delta可计观察模式但无USD/全经济proof均UNKNOWN。最后报告<=30行动态summary与commands输出、manifest。原提交/report/raw都保留沿用新本次证明文件不覆raw，合成fakeout不覆真实report。
根审证据在本题外置 /Volumes/My Passport/Local-Migrations/codex-t2/r044-shadow/R044C-root-review/root-3x3-raw-audit.json，原REPORT-R044C-REVIEW。20min绝对截止由wrapper enforce，commit仅本题files/newSHA/status退出根验收。预算耗尽诚实partial，根按新00:40Z规则部分接受，随后R044D另派。
