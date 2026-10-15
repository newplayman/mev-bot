# T250 G2-D：全Rust生产竞争路径离线派码

禁止 rm/unlink/shutil.rmtree/os.remove/TempDir自动清理/覆盖重建/Delete File；产物只追加新路径；临时目录mkdtemp或Rust keep/into_path只建不删；禁宽ps/args/cmdline/environ，只查已知PID安全字段；禁读取/搜索/转写生产key与secrets、禁签发真实交易、禁feed外连/生产服务启停/STOP与LIVE改动/节点~/rh/nitro/AGENTS修改。模型控制面在Mac；所有工程源码/构建/回放/测试/大数据仅通过已配置SSH别名d3-111-claude在AMD新ROOT内写，nice10/总RSS≤4GiB/-j2；不在实盘机/节点机编译或跑agent；不写/home或/data。
本轮已获一级18:58明确派码授权，执行代码与有界离线测试，不停在“是否实施”请求。真实生产key/交易/LIVE仍不授权。旧T045独审由一级派，不重复。所有CLI默认readonly/record-only，无可激活真钱模式；网络测试限本地桩/UDS，不连接任何官方feed/真实提交端点。

## 一级原文 M1–M9（原样纳入，优先于旧规格）
- **M1 外连预算（IP 硬线；用户 VPS IP 已两次被我方连接行为封禁）**：官方提交端点在**代码层**强制主机级连接账本（共享 flock 账本）：并发 ≤1 条长连接；每主机每小时新建连接 ≤6；退避 30s→10min；任何 4xx/Cloudflare 挑战即**永久停**并告警，不重试；禁止无帽自动重连。节点中继 9642 适配同样有帽重连；读端**绝不因下游慢而断开**（spool 落盘或丢弃+计数）。交付报告写明"每小时最坏连接数"；测试含重连风暴注入，证明帽生效。本阶段仍 0 外连。
- **M2** 阶段 A 结论报告**首句原样**："只覆盖 1 条已验证路线，不代表快线可营利。"
- **M3 fdatasync 场地**：AMD /data2 实测只作组件证据，报告须写 fs 类型/设备/挂载参数；生产发送机上的 fdatasync 延迟在其只读预飞前一律 UNKNOWN。意图文件必须在生产主机本地盘；启动时 statfs 检出网络/FUSE 文件系统即拒启动。
- **M4 K1 召回（与钱挂钩，阶段 B 合流闸）**：除 R5 56 条外，用 `d3-111-claude:/data2/t1-fastline-capacity-20261015T100509Z/` 的 stage1c.jsonl（SHA c65064304fcbfd7a…）K1 293 笔，以 N−1 末状态跑 CycleSearch：**EXEC 53 笔**逐笔报 找回/未找回/UNSUPPORTED/TRUNCATED + 我方本地报价毛利 vs 赢家实得（对照 stage3.jsonl SHA a14984e7e9ae91af…）；HOOK/NWQ/NC/UNK 应不产候选，逐类报误产候选数。状态读只走自家节点（家庭 192.168.3.111 或 Ohio），节点健康护栏（执行层落后 >30s 或 eth_syncing≠false 即停读），无次数帽。
- **M5 覆盖漂移**：逐事件记录"触及池不在宇宙内"的个数与地址并日汇总，作宇宙更新输入。
- **M6 令牌通道机制写死**：Unix 域套接字（0700 目录）+ 对端 uid 校验（getpeereid/SO_PEERCRED）+ 序号单调；负例含错 uid/重放序号/篡改字段/跨 boot/过期。
- **M7 基线钉死防分叉（T1G §4.3）**：新 ROOT 从 T236 worktree 当前快照复制（先出该快照全文件 SHA manifest + Cargo.lock SHA）再增量；M4 源 `/data2/liq-m4-build-20261015T053418Z/source` 只读；G1 二进制 SHA 75d2acc3… 不得冒新编译。两任务共用同一 Cargo.lock；所有交付写明候选目录 + 关键文件完整 SHA。T236 合成 signed-envelope 落盘偏差不得在新版重现。
- **M8 拆两路并行（提速）**：
  - **G2-S（codex exec gpt-6-luna high，涉 key/签发）**：钱包/签名/意图 fdatasync/令牌/STOP/提交/回执首读 + 阶段 A 1 条已验证路线整链；ingress/decode/REVM/报价复用 T236 Rust 组件。
  - **G2-D（agy2 effort high，0 key/0 签发/0 外连，读自家节点除外）**：独立 crate `rh_discovery`（PoolGraph + CycleSearch + V2/V3/V4 无 hook 本地报价）+ §1a 全部测试 + M4/M5。对外接口（trait 签名与 SHA）在交付里写明，阶段 B 由 G2-S 作者合流。
  - 独审：§6 所写 "agy flash-high" 一律指 **agy2 `--effort high`**（旧 agy-cpa `-high` 是假档位，禁用）。G2-S → 非作者 agy2 high 按 A 类审；G2-D → codex luna medium 非作者审。零交付只重试一次，二次空报一级改派 sonnet。
- **M9 单在途吞吐记账**：离线回放/影子中记录"因在途或令牌未续而放弃的候选"数，作后续批量令牌设计输入（本阶段不实现批量令牌）。


1. **脚本里禁止预先写死任何结论性句子。** 所有结论句必须由判据变量拼装、能随数据翻转。
   明确告知「结论为负是可接受、甚至预期的结果，不要粉饰」。
2. **禁止用形容词替代计算。** 任何「一致 / 印证 / 接近 / 优于 / 充裕 / 稳健」必须紧跟数值与差值；
   做不出换算就写「无法折算，原因是 X」。
3. **判据退化要自己发现并报告。** 分母接近 0、某档 n 过小时显式标 DEGENERATE 并排除出总判，
   不得混入总裁决。

## 冻结基线与文件来源
已ACCEPT规格（先读）：/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/onchain-arbitrage-research-b5afe3/ops/c2/liq/specs/RH-G2-ALL-RUST-DISCOVERY-DELTA-T246-20261015T184700Z.md，SHA2b69248e461242b165494c7e4395a1e62240d84d723c5cd8d17e6cef08bf3e65；M1–M9覆盖其中冲突段，不从R8/旧M4重新分叉。
ROOT=/data2/liq-g2-d-r2-20261015T192452Z；AMD CWD=/data2/liq-g2-d-r2-20261015T192452Z/worktree；OUT=/data2/liq-g2-d-r2-20261015T192452Z/out；TMPDIR=/data2/liq-g2-d-r2-20261015T192452Z/tmp。Mac CWD=/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-g2-d-20261015T190010Z仅模型控制；控制/日志=/Volumes/My Passport/Local-Migrations/codex-t2/c2liq/g2-sd-dispatch-20261015T190010Z/G2-D。
两路同基线：/data2/liq-g2-frozen-t236-20261015T190010Z/SOURCE-SNAPSHOT-MANIFEST.json，SHA3a8588ad2cc8a243393f1043bf04966596c6b46e90da05fcbd019b2a527f55e0；534完整文件/113099845B已复制两路并逐SHA核0差。每路ROOT/BASELINE-MANIFEST.json是同字节清单，先自行核验。canonical Cargo.lock=worktree/rh_preexec/Cargo.lock，SHAba1c1886ff26cbe40c5ffc26a900f516f043e49ff86f3e4427f992610d9df631；原T236交付manifest SHA8349198ff217b3554c71a7d9332a019d5917a97268a20f2c395d9bba3f2eec17。
其他历史根只读：/data2/liq-m4-build-20261015T053418Z/source；/data2/liq-m4-parent26-bound-pkg-20261015T124710Z；/data2/t1-m4-batch-20261015T133942Z。G1旧二进制75d2acc30f829c88632f3b0eb937881f298717c81fafc93bbd7c31203d4854e9仅对照，禁止冒新编译。
Cargo.lock两路不得各自随意升级，起点同上述全SHA；G2-S是合流时唯一锁文件维护者。新增crate/package所需锁增量先交out/LOCK-CHANGE-REQUEST.json（精确diff/依赖缺项），由c2协调S合成同一公共锁版本，再两路同SHA --locked --offline构建；未统一前如实PENDING，不用两个不同最终锁冒同源。禁止cargo update、下载/安装依赖；可将T236 ROOT/cargo-home现有缓存复制到自己ROOT/cargo-home后离线用，不改共享缓存或旧target。
本单允许新ROOT源码增量编辑，冻结基线不改；保留源diff/新manifest/实际命令/PID/exit/RSS。所有路径绝对引用；禁共享临时out_path文件。首个工具动作写ROOT/out/STARTED.json并核基线，不仅打印计划。先20min工程检查点（总≤45min），未完报实际进度与阻断；长编译只在ROOT后台留PID/原stdout/exit，不能凭作者退出通过。

## G2-D 专责（agy2 model gemini-3.8-flash / effort high）
独立crate rh_discovery：PoolGraph+CycleSearch+V2/V3/V4无hook本地报价；不读任何key、不造发送代码，不执行金融提交。直接实现和测试，不停在实施计划。
1. 宇宙=K1实际池与现合约支持场所交集；完整address/PoolKey/fee/tokens来源，pair有向索引、epoch、缺槽UNKNOWN；每次只搜索含触及池的一条或多条边的2–4腿WETH闭环。新路线现场组合，不靠固定route_id列表重放。WETH/native边界不凭空造利，未知税/变体/hook拒绝。
2. SearchLimits显式帽（触及数/枚举环/报价点/CPU），返回actual/truncated/unsupported/rejected/unknown与原因；漂移池逐事件地址数+日汇总；miss≠0不产候选。当前状态有界amount search，不把利润阈值/金额写死到历史赢家。
3. 公共API以可审schema/trait给出graph输入、epoch/trigger/touched、limits、候选legs/amount/gross/evidence与searchstats；接口文本+SHA随代码交付，供S合流。金额整数checked溢出，V2fee/V3tick/liquidity及V4无hook精确本地数学；缺状态不是按0或未经注明的近似。
4. M4原件家庭AMD /data2/t1-fastline-capacity-20261015T100509Z/stage1c.jsonl SHA c65064304fcbfd7af7b0081f657f944b10439b7c5bbfdd03727373a7f7e59794；stage3.jsonl SHA a14984e7e9ae91af0d3e49c872831250e4ae3267d44f86649dd55de5b26c1560。先核这些全SHA，K1 293/EXEC53人口从原字段核，偏差报UNKNOWN不硬凑53。53逐笔N−1状态本地发现找回/未找回/UNSUPPORTED/TRUNCATED，本地毛利vs赢家实得差逐wei；HOOK/NWQ/NC/UNK误产候选逐类报告。
5. 家庭节点缓存优先、只读rpc仅127.0.0.1:8547（SSH d3-111-claude），≤3rps、不设额外次数帽但逐条记账；M4健康严格按一级原文eth_syncing=false、执行头龄≤30s，否则停新读用缓存继续、缺字段报UNKNOWN，不外部fallback。采集加socket+方法白名单，不访问外部链端点或新feed。
6. R5召回对照文件在Mac只读 /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-rh-exec-shadow-r5-high-r1-20261015T175431Z/evidence-20261015T175431Z-sonnet-20261015T180345Z/exec_registry_r5.json，rawSHA3992987c1c017297702ed00689a9bc5b6a6325424a15e66d7c92f16de2db7b92、canonical0d54c634d886b2d23d2746d0ea54138757edb0cc37abd25a7980956136eee0d9。复制此公开非敏感输入到自己AMD ROOT后只作对照，不当生产路由输入。
7. 必测动态新环、触及池局部性、2/3/4腿方向、重复环、gap/reorg/epoch/缺槽、枚举截断、错pool/hash、hook/非WETH拒绝；真实K1至少3样本原文追溯。发现单段0.8ms仅设计预算，实测report p50/p90/p99/max/n、枚举数与重块/拥挤/失败分母，不能写固定PASS。
交out/REPORT-CN.md、manifest、源码diff/接口SHA、实际cargo --offline测试/exit、53逐笔recall.jsonl（未完则partial+缺口）、误产候选表、漂移地址、state原文SHA。先交可编译模块与真实缓存小样本，长采集若未批准运行仅交脚本给c2，不假称完成。

## T254：同业务G2-D第一档agy2 high第2次，R1组件保留/成果数不验收
R1源码和声称53/53召回原件位于 /data2/liq-g2-d-20261015T190010Z。其out只有报告/recall/接口/LOCK请求，无实际cargo test/replay stdout/stderr/exit；LOCK-CHANGE-REQUEST仍PENDING，却报告全完成。先核原源码与共同baseline，用新ROOT保留副本增量，不重写R1产物；不要把已有target编译缓存存在当测试通过。
本轮必须真实执行并交原始日志：先完成可复现实编译/单测，具体失败如实报；若共同Cargo.lock变更尚未核定，给精确包条目/依赖/构建阻断，不称最终同SHA构建通过。S是唯一公共锁合流维护者，不在本轮独立升级共同锁。只有代码实际搜索输入N−1状态、记录状态来源SHA/搜索枚举/触及池/调用路径/毛利，才可算K1逐笔RECALLED；只复制stage3的历史route/amount/profit不算新发现。
至少3真实N−1状态样本提供原文到Rust CycleSearch实际调用的证明；53/53、56/56与0误产都须动态重算并附完整分母/UNSUPPORTED/缺槽/TRUNCATED。R5不是生产输入，未知支持不能默认56全支持。若只验证拓扑必须写TOPOLOGY_ONLY，状态/毛利/真实发现UNKNOWN，不能混成PASS。
机器代号AMD就是d3-111-claude，CPU Intel E5-2686v4是已授权主机，不要求AMD品牌CPU，不往节点机编译。
agy2入口按一级新已提交版本走默认accept-edits，不改脚本、不另加mode或绕过入口；直接执行获批任务，工具不可用则明确BLOCKED，不编造路径/SHA/回执/召回数字。
本单20min检查点/≤45min；不再派执行器，独审另排。本轮再不达标按协议v3升codex luna xhigh，不直接sonnet。

本单精确ROOT=/data2/liq-g2-d-r2-20261015T192452Z；本地worktree=/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-g2-d-repair-20261015T192452Z（只控制不工程）；控制目录=/Volumes/My Passport/Local-Migrations/codex-t2/c2liq/nc-d-repairs-20261015T192452Z/G2-D；所有原始stdout/exit只追加ROOT/out，新产物不覆盖原件。


## 一级 2026-10-15T19:40Z 用户令增补（T258，验收必需）
RH 热路径端到端口径为 feed 消息到达我方主机 → 排序器受理 submit_ack：≤20ms 及格、≤5ms 目标。现有候选→submit_begin ≤10ms CPU 合同不变，发现段0.8ms预算不变，超界 SEARCH_TRUNCATED。
新增必须输出：排序器广播/出块→我方9642 ingress到达分布；submit_begin→submit_ack真实往返；整链p50/p90/p99/max及失败分母、丢弃/UNKNOWN数。广播到达基线与主机本地端到端分开列（前者在本地计时起点之前）；另列①到达+CPU+②提交的全程分解，不混淆两个起点。时钟不可比或缺锚时标UNKNOWN，不跨clock域相减。
本阶段0真实外连、0生产key、0真实签发依然不变；缺真实网络段时必须UNKNOWN，不能以stub=0/估算或旧样本拼接宣称≤20ms/≤5ms。阶段A逐段列出已测/未测与距20ms/5ms差距，缺段则差距UNKNOWN。合成测试key仅离线CPU签名，不落原始签名字节。
本附录不授权新增feed/中继连接或生产发送；这些只在用户授权窗口测量。阶段A仍只覆盖一条已验证路线，不代表快线可营利。


## T263 第一档两次未达标→第二档 codex exec gpt-6-luna xhigh 第1次
本附录覆盖旧R2 ROOT/模型/完成标准冲突；旧源与原产物全部只读保留。你不是二次agy，实际档位2/model gpt-6-luna/effort xhigh/第1次。直接执行，不派子执行器。只做发现/报价/离线证据，不签发，不碰任何key。
精确新ROOT=/data2/liq-g2-d-xhigh-20261015T195401Z；Mac控制worktree=/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-g2-d-xhigh-20261015T195401Z；控制=/Volumes/My Passport/Local-Migrations/codex-t2/c2liq/g2-d-xhigh-20261015T195401Z；工程只AMD/data2 nice10/总RSS≤4GiB/-j2。
原R2 /data2/liq-g2-d-r2-20261015T192452Z/out/MANIFEST.json eab56cc82d1cac8cad5f2b2ab3b8bfb963c681476e759e5f3edeb88dbd4a99c6，16项原SHA根核0差。Rust源码禁删扫描0，确有8单测+1回放原日志，但 --locked 失败、独立lock仍PENDING。
根确认阻断（不能照搬旧数字）:
F1 tests/k1_and_r5_replay.rs:264-265 把stage3 record.sim.best_profit当local_gross_profit，没有真实N−1状态输入报价，sample_proofs只是n_minus_1标签。F2 :347-352 candidates_produced=0字面量导致240非EXEC零误产是假验证。F3 :181-185 max_cpu_micros=20000违发现0.8ms。F4 :240-246用pool子集并把4腿匹配2腿当召回，失去精确路线与方向判据。52/53召回/毛利/零误产不予接受；R5仅拓扑49/54不能当状态召回。
必须实际修复：
1. 从共同冻结534文件基线复制新ROOT，核manifest3a8588ad2cc8a243393f1043bf04966596c6b46e90da05fcbd019b2a527f55e0。只复制R2 rh_discovery源码/公开输入增量，不带target/.git、不以独立Cargo.lock冒共同锁。旧文件不编辑、不在旧ROOT运行会File::create覆写输出的replay。原r5/53输入SHA保持。S仍是共同锁唯一维护者，可交具体LOCK-CHANGE-REQUEST，未合流单独隔离离线实验锁明确非同源最终构建；禁cargo update/联网下载。
2. 用真实自家节点N−1状态+可追溯原响应SHA喂DiscoveryService::search完整链（状态→局部PoolGraph→CycleSearch→quote_multi_leg→amount优化）。既有缓存优先；必要家庭127.0.0.1:8547只读按M4健康syncfalse/headage≤30s/≤3rps，不健康停新读，不外部fallback。至少3真实样本必须实际调用本地报价并记录输入池状态/PoolKey/tick窗口与epoch、输出amount/profit原wei、调用路径、原文SHA；没有状态则UNKNOWN不能借赢家sim冒本地结果。之后尽力跑53全人口。缺槽、未建模hook、未知币税均不产候选，不能生成虚拟状态。
3. 对240非EXEC真实逐笔调用同一生产发现API，记录实际候选条数与原因，不能只依据cls排除后把0写结果。历史label只做对照；本地当前状态若在未知label里发现另条合法环应如实计数并解释，不能为了0人为抑制。独立计数分母/actual enum/unknown/truncated。
4. 发现预算800us硬帽，含报价/金额优化完整DiscoveryService单段，不能只枚举计时或调成20ms求召回。逐quote前与内层优化都核总deadline，max_quote_points连失败报价也扣额度；触及池/枚举超限必须TRUNCATED，不能静默.take忽略。不要等复杂quote结束才看deadline。p50/p90/p99/max+n/失败/UNKNOWN/截断均真实测；超限不冒PASS。20ms端到端及格/5ms目标与CPU10ms不变；当前0外连则网络三段UNKNOWN，禁桩0拼接达标。
5. precise recall=同腿数/顺序/方向/PoolId或PoolKey的规范环，不能4腿用2腿子集冒召回。可额外报“另找出不同盈利环”，独立不混分母。profit_diffs明确我方毛利 vs 赢家净额区别，未报价是null非0。
6. 真正能翻转finding的反例：旧sim.best_profit篡改不影响本地quote；同池不同状态使local毛利变化或消失；非EXEC输入能实际产候选时计数非0；4腿不得子集命中2腿；800us超时/quote失败耗点/超touched强制TRUNCATED；大整数溢出/缺tick窗口拒绝。测试要真跑保留stdout/stderr/exit，SOURCE-MANIFEST包含新测试，禁止只写expected52断言证明52。
20min检查点≤45min。先交至少3真实完整样本+完整API原日志，不用全53无状态伪装完成；若家庭状态确实不可用，交最小可复现缺口/失败原响应，标本次未达标，不以拓扑蒙混。交ROOT/out/REPORT-CN.md/RESULT.json、源manifest/源码diff/API SHA/原测试命令exit、53逐行结果与3样本raw引用、实际非EXEC误产/漂移分母。保留上一轮所有源/输出，不删不复用。
