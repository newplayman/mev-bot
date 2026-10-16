# T323 严格事后验证绑定：v3第二档第一次
# T313 报价准确度16笔（最高优先），只读家庭节点0签发
禁止rm/unlink/shutil.rmtree/os.remove/TemporaryDirectory/TempDir自动清理/Delete File/os.replace覆盖目标/Path.replace覆盖/覆盖重建；所有产物新唯一OUT追加，临时目录mkdtemp或Rust keep/into_path只建不删。禁宽ps/args/cmdline/environ/凭据搜索转写，仅已知PID安全字段；禁secrets/生产key/真实签发/部署/LIVE/STOP/生产锁/账本/服务/节点~/rh/AGENTS。AMD仅/data2 nice10/≤4GiB/-j2，仅自家RPC按本spec额度/0外部或9642/官方feed连接；测试仅loopback/UDS，socket默认拒。单一模型前台交付，不派后台Task/Agent/子模型，不只计划，不请求再确认；modelgemini-3.8-flash原生efforthigh，档1第1次。
1. **脚本里禁止预先写死任何结论性句子。** 所有结论句必须由判据变量拼装、能随数据翻转。明确告知「结论为负是可接受、甚至预期的结果，不要粉饰」。
2. **禁止用形容词替代计算。** 任何「一致 / 印证 / 接近 / 优于 / 充裕 / 稳健」必须紧跟数值与差值；做不出换算就写「无法折算，原因是 X」。
3. **判据退化要自己发现并报告。** 分母接近 0、某档 n 过小时显式标 DEGENERATE 并排除出总判，不得混入总裁决。



执行器阶梯v3：T316原agy第1次空return当profit0失败，T320 agy第2次绑定假绿失败；现同业务第二档codex exec gpt-6-luna effort xhigh第1次（只读测量代码的明确v3回退，非签/发代码）。不写真钱代码，不用key，不对t2下指令。所有新目录保留旧原件，不删不覆盖。单作者前台，不再派模型子代理。20min检查点/25min先交可验部分。
原R2 /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-posthoc-r2-20261016T005543Z/evidence-20261016T005543Z ，原R1 /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-posthoc-validator-20261016T003232Z/evidence-20261016T003232Z。根新counterexamples在主树ops/c2/liq/t321-newheads-intake-20261016T0100Z/T320-ROOT-COUNTEREXAMPLES.json。五条实际反例：evidence_source_sha='f'*64、parent_hash全0、N+100、calldata错selector/整段替换、local_profit999...但任意SHA，全部仍SIMULATION_SUCCESS且notDEGENERATE。源硬写sample_id=='NEG_NAT_10...'与synthetic_sim_case分支是假自然测试，build_validation_dataset.py把local_profit写成链上exact事件值，不能称独立quote零误差。先拒此数字结论，不污染原已有raw。
本轮收窄为可复用严格offline binder+decoder+真实schema读入口，0新RPC/0网络(测试仅loopback也无必要)/0feed/0生产改动。Python只异步离热路径工具允许，本单不写Rust实时逻辑。已写好的事件解码可复用但须证ArbExecutedN topic/address/data严格；主判据必须把缓存request/response/输入/报价四者真正绑定：
1) 原request+response字节SHA/id/hashmanifest全核，不允许只给resp文件名；缓存请求必须是eth_simulateV1且params实际对应N-1、blockOverrides N/header/timestamp/baseFee、stateOverrides冻结runtime/owner/必要槽、末call from/to/value/calldata与sample逐字节一致、完整prefix与type/nonce/accesslist/gas语义一致。若旧R1请求缺正确header/index/系统语义，标STATE_CONTEXT_UNPROVEN并拒纳准确度，不凭重标签成sameN。
2) 读取真实block raw核 number/hash/parentHash，显式N_POST_BLOCK或PREFIX，PREFIX index严格int非bool且范围有效；同hash但number/parent错拒；缺parent raw不能仅验长度代替链关联。receipt/block前后canonical保护在离线有原件则核、缺即列UNKNOWN，不联网补。执行成功/失败与前缀预期receipts须一致；无法证ArbOS系统语义写UNSUPPORTED。不能靠sample开关requires_unsupported_system_tx决定。
3) local_quote证据必须实际读取可信freeze文件/manifest某条记录，验证SHA并从内容取block/hash/state_semantics/prefix/route/amount/localGross，不能让调用者随意写local_profit配任意64hex即通过。若给值必须逐字相等且state/calldata route解ABI同输入；无法证明local quote来源就UNBOUND_LOCAL_QUOTE，不为了给阳性把exact利润抄local。SHA真实不等于same-context证明。
4) 原HIST02/03可仅作为事件解码真实样本，exact事件分别10598026718256/13992857631259，是否有独立local引用须读原golden查；没有就n_accuracy0，负结果可接受。原HIST04手写2.811e15不纳入。T313 EVAL_RESULTS_16+requests/trace可当eth_call_trace分离工具source，不能混作simulate真阳性。没有同状态simulate+quote证据时不得声称精度PASS。
5) CLI自然摄取真实shadow events/would-send JSONL字段，缺actual candidate payload就0candidate/列字段，不能只手填samples数组或synthetic_case生产开关。输出逐条sample provenance/原request+responseSHA/semantic/header/prefix/calldata/quote binding检查，利润UNKNOWΝ不0，REVERT单列不进误差。若纯解码与严格accuracy验证接口分离，命名scope明确，不能把仅decoder PASS当整套验证器PASS。
6) 所有测试以真实输入变异走同一validate入口，不按测试名/ID分支；必须含5根反例、同SHA不同记录/金额/路由、同hash错N、错parent、错runtime/owner/selector、bool index/负index/越界、缺/多prefix、response错id/SHA、先后header、空return无事件、错事件/多事件、真实REVERT/zero denom。真原raw≥3个event逐ABI解算，旧数据不适用严格state就说明精准缺口。不要新起收集器/改旧source或占位report后覆盖；先报告定稿最后新manifest，命令stdout/stderr/exit分文件留。
仅Mac小数据处理；重活AMD /data2 nice10≤4GiB/j2但此单不需编译/新链请求。代码≤必要规模，不做全框架；所有network connect默认拒。本单0签发，0生产资金闸改动，0私钥读取，0部署。交source/原offline replay测试/新root完整manifest/REPORT≤60行；如某项旧材料无法通过明确UNKNOWN而非硬编PASS。

新工作树/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-posthoc-binding-luna-20261016T011309Z，交付/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-posthoc-binding-luna-20261016T011309Z/evidence-20261016T011309Z。
