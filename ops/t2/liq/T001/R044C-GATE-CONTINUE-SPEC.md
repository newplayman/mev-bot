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


同档续作（spec路径/字段歧义，不算失败，不升级），原截止2026-10-11T00:33:48.687932Z不变。原stage1提交c9cc0414根10tests PASS；根同gate已有READY但你未找到，因此没发receipt不是限流。现READY明确在本worktree out/r044c/ROOT_GATE_READY.json，字段endpoint/cap_elements已与你Collector一致。根已重新开启Ohio同gate/同formal账本，累计52546，硬上限72545，本题根预飞1+你最多19999，不重置。无需等一级，立即在原预算内collect→stage2→报告。
继续用本worktree out/r044c/data/已有真实stage1，不能重解析大gzip浪费预算。先修两个局部漏洞再实采：stage2 zip(request,responses)不可靠（JSONRPC batch可以乱序，按id join且核SHA/ledger complete后才能分析）；CSV loop目前在with之外写closed file，会stage2失败，改缩进并加真stage2 E2E至少一Hit/FN/FP与乱序响应反例，不止函数测试。READY接口已由根统一。
固定五条口径完全不变。先完整plan18,927元素经现localhostgate，约27min<=原剩余预算；batch<=12，持久计数，任何429/额度/UNKNOWN网络状态即停，不重试。不自行SSH/key/env。采集后如有gap新候选扩展，在本19999总余量内继续，保留原始request+response+ledger。
真实结果必须闭环证据足够才Hit/FN/FP；cycle模块unknown_reasons不能直接等价无套利，wrapped identity无证保留unknown；pool hook未知不算非hook。严格raw所证实stage1数量与原received窗口覆盖不同（successfetch vsdelivery）要标解释，统计不伪称全经济闭环。细节报告每笔毛利按资产raw与我方gas分列，无法gas换币则net UNKNOWN；价格缺证不能抹除有据Hit/FN/FP。
补足真实pipeline报告生成（当前stage2不写最终report），≤30行，cases3x3不足全列DEGENERATE，所有数字与summary对账。提交自己code/tests/report/newSHA，退出由根核实。全权只读补采已授权无需询问，原预算不增加。
