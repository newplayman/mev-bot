unattended, do not ask Proceed. Execute the full task now; a plan alone is a failed delivery.
R044 Alchemy恢复：新有边界离线任务，agy gemini-3.8-flash-medium 第一档一次，限40min。你只开发与fake测试，不SSH、不读取任何env/key、不连真实RPC、不启动900s/2h；根验收后部署运行。CWD=/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-r044-alchemy，base e56fd4ee/A代码9c89292f。只改tools/r044*和本树ops/t2/liq/T001/R044-ALCHEMY*交付文件；不修改其他树。无私钥、交易、live、生产服务、节点配置、删除、reset；临时文件仅外置盘。
已授权状态源：Ohio /home/ubuntu/ohio_research/r044-shadow/secrets/alchemy_rh.env 0600，部署shell只能set -a; . 指定文件；含RPC_RH_ALCHEMY_HTTP/WSS，不得打印、复制、日志或命令行展示URL/key。gate必须从env读取上游（例如--upstream-env RPC_RH_ALCHEMY_HTTP），禁止展开URL作为CLI argv，异常/日志/metrics脱敏，上游身份只记ALCHEMY_RH。不接触真实文件；fake env含明显secret用反例验证stdout/stderr/files不泄露。
一级17:20Z覆盖旧规格：RH chain4663，所有HTTP/bridge/batch元素共享rolling<=12rps；每次冒烟总upstream请求硬上限12000，正式100000，所有bootstrap/bridge/验证计入，超限锁存并停，429/quota即停，无自动重试/轮换/付费。atomic计数预留，批量按元素计数，失败请求算数，超限不得发出，计数落盘且同phase重启不归零。B事后采集预算须纳入正式总账或停下等待根，不另开无上限渠道。
复用HTTP轮询→localWS bridge即可，不必新WSS；gate cap覆盖全部。修改smoke/2h runners，正式绑定PASS输入SHA。现成二进制SHA d3430b5002964365c476582d60bb9ab1eadec9146039e0867133f2d86cd2e7f3，不改engine。部署root override参考只读 /Volumes/My Passport/Local-Migrations/codex-t2/r044-shadow/runtime-20261010T165125Z/tools：修两个bare boolean flags。修上轮根配置缺口：800ms客户端默认timeout、4workers/16bootstrap并发在低预算排队大量超时，研究engine已有CLI参数设置合理timeout/并发；仅现有支持参数，不编造。bridge轮询需跟上约2.5块/s，所有请求仍共享12rps，不跳过中间块/不以推送次数冒充processed。sampler覆盖整个engine生命周期每10s含bootstrap，完整shutdown/summary不竞态；连续3次CPU>80%停并报告，禁止自动多轮超限。
冒烟新run900s有效观测（bootstrap另算有界<=900s，总outer1800+kill10），正式7200s有效观测outer8100+kill10。不吞退出码，原所有闸门保留。新增coverage>=95%：同一有效观测窗口链上start/end块号形成分母；从engine实际处理的去重块号计分子（不是bridge headers重复backfill/push次数），完整证据无分母/缺时间/差数即UNKNOWN failclosed。合理同窗口边界，不得把bootstrap期间链上增长计进900s分母。bootstrap成功率记录真实ok/(ok+failed)及n、initialized windows，没有成功/状态不完整仍FAIL；一级没有指定成功率阈值，不要虚构一级要求。必要coverage证据来自已有gate/bridge/engine字段或日志，无需改Rust。不能证明实际处理块则明确BLOCKED，不降低标准。
Fake测试：cap并发/batch准确、cap+1无上游、429锁存、secret不泄露、95%通过94%拒绝/零分母UNKNOWN、bootstrap失败拒绝、旧1s/exit1/blocks0拒绝、完整采样。实际执行测试保存原输出。本版无hook模型，旧tax UNKNOWN不声称准确率或净利。
交付：独立commit+diff，工具/配置SHA，≤25行报告，实际测试输出，部署命令模板/运行包（不含密钥）和root控制器模板（先PASS notify一级后2h，失败notify stop，不自己跑）；引用既有vendor/binary/inputs无需复制大包。根会复算判据，不接受自判字样代替数据。
1. **脚本里禁止预先写死任何结论性句子。** 所有结论句必须由判据变量拼装、能随数据翻转。
   明确告知「结论为负是可接受、甚至预期的结果，不要粉饰」。
2. **禁止用形容词替代计算。** 任何「一致 / 印证 / 接近 / 优于 / 充裕 / 稳健」必须紧跟数值与差值；
   做不出换算就写「无法折算，原因是 X」。
3. **判据退化要自己发现并报告。** 分母接近 0、某档 n 过小时显式标 DEGENERATE 并排除出总判，
   不得混入总裁决。


本轮改派：agy gemini-3.8-flash-high，v2第二档一次，40min；cwd以当前wt-liq-r044-alchemy-high为准，base失败包0f94bee0。上一档失败证据：11 gate测试与10 acceptance测试根均PASS，但实现对真实协议不匹配。
B1：bridge在首次poll就设window_start，发生在engine bootstrap之前。必须建立与实际engine有效观测启动/结束同步的窗口，记录monotonic时间/链上head（请求全部经gate计入限额）；不以bridge启动作为观测开始。观察engine已有日志/输出找到实证边界，不能猜。窗口结束head应为链上实际最新head不能只是落后的last_processed；缺证据UNKNOWN。
B2：acceptance缺start/end时回落state_updates作分母，违背failclosed；删fallback。分子未按[sb,eb]裁剪，会把bootstrap历史记录计为900s覆盖。分子来自corpus/decision实际schema，核实嵌套结构；日志只代表有事件块，不涵盖空块，不能宣称已处理所有链块。研究已有engine/tape/HTTP请求/订阅证据能否逐块证明真实engine处理进度；若只能证明bridge交付，应明确delivery与processed两者区别并BLOCKED交根，不自行换口径或放宽95%。分子≤分母，重复/窗口外/malformed无效；无同窗口时间或空分母UNKNOWN。覆盖测试必须包含window外大量记录不抬高比例、缺window且state_updates>0拒绝、真实corpus schema。
B3：真实metrics.bootstrap_job_counts来自rh_replay/src/pipeline.rs SchedulerStats.jobs_ok/jobs_failed（非ok/failed）；按真实字段计算n与success_rate，缺字段UNKNOWN，不将所有rpc errors当bootstrap失败，禁止用窗口数代替成功job数。initialized windows实证另列；真实13/3409应得13/3422=0.003799，不是0/0UNKNOWN；失败/0 initialized仍拒绝。
B4：gate save/load accounting失败当前except:pass，会在账本损坏或磁盘故障后绕过预算。必须failclosed不发上游，真实fake证明不可写账本/损坏账本不放行。429并发在途只允许已发出，不得锁存后再新发请求，检查reserve→等待limiter→发出之间race并测。脱敏不能只依赖长度>=16的regex；确切env URL及其credential在所有异常/response/log中不泄露，fake短key/任意echo异常反例。不得读取真实secret。
B5：root模板verify_cmd嵌套fstring引号可能非法；编译模板及真正拼出的python -c代码，用fake远端subprocess完成smokePASS→notify→formal与FAIL不formal流程，确保notifier不存在必须failclosed而非print后启动。模板不加载秘密到本机。
原fake测试保留，再跑针对上述负例和实际schema测试。只离线不SSH不真实RPC，未通过不得部署。交commit/diff/SHA/实际测试输出与≤25行报告，原二进制与冻结旧包保留，不改Rust/不删除。40min截止由wrapper强制终止，PID守护独立；失败交根按v2升级，不私自换模型。

一级18:11Z明确最新裁决A，覆盖此前B2的engine全链95%与bootstrap门槛要求。本轮spec歧义修正，同档flash-high，不计失败/升级；原预算截止18:32:17Z不延长。原小返修53736已由根停止避免同树写入并发，保留未提交变化，请先检查git status并接续。
必须执行最新A：bridge逐块完整交付率>=95%，同观测窗口[start,end]每块eth_getLogs成功，空块记录0条；记录完整per-block ledger（block/hash/filter identity/log_count/log ids/delivery completion/monotonic timestamp），不以state_updates/header推送代替logs已交付。保证每个有效订阅的全部logs发送完才标delivered，空块拉logs返回[]也标完成；只计算当前engine已建立订阅后的窗口，缺失/未补gap清晰记录。没有订阅时不算engine delivery，别把bootstrap中headers算入。
分母同窗口链上块数，分子裁窗去重且成功logs拉取+发送完整的块数，>=95%，无未补gap。结束时独立上游head经gate记录，尾部未交付块须missing明确不能伪装none（可有界补尾但仍原phase预算；窗口冻结）。空块可记逻辑交付0事件，不需要engine空块ACK。
engine事件完整性单列不设门槛：实际处理log事件数/bridge交付log事件数，统一事件ID(blockHash,txHash,logIndex,address)去重、裁窗；用真实corpus schema核对，不以decision条数替代事件数。分母0记DEGENERATE，UNKNOWN不编造比例。
bootstrap成功率单列不设门槛：真实jobs_ok/jobs_failed，任一缺失或负/非法UNKNOWN；不以missing当0。13/3409=>13/3422测试。删除bootstrap_complete作为PASS门槛；不要通过tri_state_complete或engine_rpc_errors_zero间接重新要求bootstrap100%/所有状态complete。保留engine正常退出/有效时长/真实更新/链4663/禁方法0/4290/总请求与12rps/资源summary/无CPU连续超限/无fatal等运行安全判据；状态不全与RPC失败计数单列给一级和B，不声称利润。
继续修根此前missing jobs_failed小问题。原readonly安全/cap/secret/failclosed全部保持，不改Rust不出新二进制。短fake tests：95%通过94%拒绝；空块成功记录0、getLogs失败不计交付、发送失败不计交付、gap不能凭header消除；事件完整性低比率与bootstrap低成功率仅report不影响A PASS；missing failed UNKNOWN不当0；原控制器模板验收改为A coverage门槛+budget/health，不检查bootstrap_complete/engine95%。输出能直接部署的runner/gate/bridge与rootcontrollertemplate，做fake control-flow。
只离线不SSH/真实RPC/secret，不自行长跑，根验收后直接Ohio冒烟。收到裁决不再等待一级/用户；按当前新spec完整交付代码commit与实际测试/≤25行报告。

一级18:56Z最新裁决覆盖旧逐块header设计：spec问题同档flash-high重做，不计失败；新独立tree wt-liq-r044-alchemy-range/base bfc9c9e9；本轮新有界40min（wrapper记截止），禁止长跑/SSH/真实RPC/读secret，根验收后直接新run900s，不需要重新问批准。不改Rust不出新engine binary，沿用d343；只改tools/r044*和本树自有ops/t2/liq/T001/R044-RANGE*交付。
关键真实失败证据：root外置目录 /Volumes/My Passport/Local-Migrations/codex-t2/r044-shadow/20261010T182357Z-alchemy-root-final-review.json 和final-raw-metrics.json；请求12000达到总cap（本地marker TOTAL_UPSTREAM_ELEMENTS_EXCEEDED，不是上游429），getBlockByNumber6446/eth_call3357/getLogs2164。engine有效900.05s但bridge同步rpc循环starve event loop，回填bootstrap期间历史块、订阅处理延迟、TERM处理延迟；总controller近1800s，退出后继续消耗请求。安全停正确，改并发/调度而非放宽预算。
1 每~1s查询head并取区间eth_getLogs：range=上次成功完成+1..当前head，按实际engine订阅中的watchlist地址与topics过滤（核实际filter，若订阅无addresses则传watchlist参数给bridge从watchlist提取真实addresses；V4 manager/filter含poolID不能漏，hook exclusion保留）。地址多可批，但同一区间所有地址批都成功+全部WS发送后才算完整；单批失败不得跳过范围。不要逐块getBlockByNumber；仅启动/抽样reorg/时间需要有界header，不能每块。12rps与12000/100000总cap不变，所有head/getLogs/bootstrap记账。
2 核心async不能在eventloop执行同步urllib/blocking RPC大循环；用异步to_thread或现成方案，订阅、取消、TERM、close必须及时，避免历史追块长期阻塞。订阅开始先freeze当前chain start，cursor从这个窗口start开始；bootstrap前只健康检查，不无限历史header拉取/不把boot区块回填成实时。engine只需要有效观测期间logs，旧bootstrap状态已有自行estimate，不将未订阅历史事件当当前窗口。同frameevents多保留。
3 持久range ledger记录from/to，actual filter identity/address-batch SHA，所有batch fetch成功/发送完成、logs IDs/count、monotonic times，空区间[]覆盖其所有块；覆盖率计算union裁窗，不以区间长度简单加总（防重叠）/不看逐块header。明确missing intervals/unfilled gaps；仅header不能消除gap，失败range不能算，重复range不会重复计数。95%通过94%拒绝，空块自然包含。
4 观测start同engine订阅，不包含bootstrap，end同engine900s结束/关闭WS，head取样在这个边界（gate预算）并freeze；不得sampler等待/cleanup额外把新链增长计入分母。若需要补尾范围，不能向已关闭engine假称交付，应如实FAIL；正常poll尾留有限95%余量，但未补gap按裁决保留。退出2s内处理自身bridge stop/WS close，不继续发请求消耗cap（外部网络单请求可有界短timeout），fake慢RPC与8.8blocks/s模拟startup/loop/close证明无阻塞。
5 engine完整性统计核对已知数据：2220 corpus logs及2220 decisions JSONL按日志行，两者块范围85210630..85211971，全部<window_start85212091；因此窗口processed0不是数量矛盾，是历史追块污染。tri2763行亦旧块。分母bridge日志121只在窗口201完整块内；实际全运行delivered_log_count3113不能混窗口。统一event ID，裁相同range窗口，只统计实际发送成功日志与engine实际处理corpus；0分母DEGENERATE，单列不设门槛。decision signals数227/hypothetical orders4另列不可与2220行互换，不真实下单/不声称净利。
6 bootstrap真实jobs_ok/jobs_failed缺任一UNKNOWN；成功率单列不设门槛。原A runtime health/budget/CPU与key安全保留（env引用不argv/key日志，不碰secret真实文件）。root模板和验收改range ledger，不能沿用旧逐块ledger checker；交可用rootcontroller模板供根独立重算coverage/caps，先PASS notify再2h，失败自动停notify，不重试。
7 fake反例：8.8blk/s、多地址batch部分失败、overlap union、空区间、订阅前历史区间排除、处理率/bootstrap低成功率只report、unsubscribe/TERM及时、slow rpc不阻塞ws、headonly不计coverage、cap并发/429/secret保持。根抽样复跑真实输出；测试数据不是自己写PASS字串。
交独立commit+SHA+实际测试logs、≤25行报告、可直接部署运行包（不含secrets），worktree clean；根起Ohio长run，不自跑。不要只给计划。
