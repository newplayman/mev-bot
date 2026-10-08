# Feed shadow live observer / staging

## 当前提供的能力

`tools/feed_shadow_live` 是持久 Rust 事件驱动器。`--launch-collector` 模式从进程内存 pipe 启动 vendored Python 只读观察器，订阅一条官方 feed 与 8548 `newHeads` / 白名单池 logs；采集器 stdout 由同一个 Rust 进程持续消费，不按块重启 CLI。`collector_readonly.py` 来自 `mev-bot-artifacts/ops/t2/feed/T006-logs/collector-node.py`，源 SHA-256 为 `040e796b7fc29e599ec5d8d0726aba53702af74286489e9a7dd6c7ea54dc7d2c`；vendor差异是移除尾部 T006 专用 P4 豁免、恢复普通 `main()`、把 8547 full-block RPC worker 替换成空闲退出等待，并在 start 事件增加配置字段 `feed_host`。启动参数固定 `sample-target=0`、`max-rps=1.0`；观察器本身没有8547访问路径。节点上不落脚本或数据文件。

Linux launch 模式收到源为 `feed.mainnet.chain.robinhood.com` 的 `start` 和 `channels_ready` 后，会把实际事件及同机单调时钟时间通过继承的控制管道交给内嵌的 `tools/feed_arbos_probe/successor_probe.py`。bootstrap以 `os.read` 精确消费两个带长度源码，不使用缓冲 stdin reader；源码、READY与已排队 heartbeat 即使同批写入也保留控制帧边界。sampler最多运行30秒、检查最多3个候选块；它收到 Rust 转发的 head 原始到达时间作为递增序号的 active heartbeat。它只向 loopback 8547 发送脚本白名单内的只读请求，不增加 feed/8548 连接。sampler 输出被标记为 `source=successor_probe`，与观察器和预测统计隔离。控制管道关闭或不再 active、P4、磁盘、head-lag、pipe backlog 或运行超时会终止并回收子进程。错误 handshake 在 RPC 前退出。该 sampler 只准备 ArbOS tx0 与普通交易前态调查证据，不构成预测器，也不代表池命中或 NET 实测。

默认模式从 stdin 读取 fake/外层 collector JSONL，便于离线验证。输出 stdout 为 `feed_shadow_live.event.v1` JSONL，每个 `observed` envelope 保留完整 `collector` 原始事件及 Rust 收到时的 `received_mono_ns`。输出可由外层 SSH-stdin 启动器转发到 Mac gzip；本 crate 自己不连接 SSH，也不写输出文件。

B3 增加了feed到达时的 `automatic_input_status`：当场解析原始feed frame、`sequenceNumber` 和 L1 IncomingMessage header，保留feed源 `mono_ns` 与Rust接收 `mono_ns`。不会等待当前块 `newHeads` 再装配输入。sequence→L2-height映射缺省为UNKNOWN；可选 `--sequence-height-evidence-json=PATH` 提供至少3组连续、offset相同、hash父链相接的样本。未提供映射时立即输出 `BLOCKED_SEQUENCE_HEIGHT_MAP_UNKNOWN`。映射可用时也只引用feed到达前缓存且父链相接的parent header；后续当前块 `newHeads` 仅产生 `posthoc_head_join`，不回填、不计预测/NET。feed L1 header里的L1 blockNumber/timestamp/baseFeeL1不是L2 EVM header/environment。当前Fork、L2 header、L1上下文、完整feed前缀与canonical ArbOS步骤缺失时只输出带 `null` 未知字段的 `simulation_input_candidate`，`simulation_input`保持null，runner不会把候选传给revm。

### ArbOS startBlock 父态读取计划（仅离线规划）

`system_parent_plan::phase1(anchor, l1_incoming_number)` 以已锁定且feed到达前确认的父 `BlockAnchor` 生成单锚 RPC 计划，并调用现有 `feed_parent_prefetch::plan_for_requests`。计划含 ArbOS root version/upgradeVersion/upgradeTimestamp；L2 pricing 固定 offsets 0–7 与 single/multi vector length；Retryable TimeoutQueue put/get pointers；Blockhashes L1 counter 与 `L1IncomingMessage.blockNumber-1` 对应的 256 项 ring slot；History Storage account proof 和目标链 history storage slot；以及 ArbOS Features subspace 9 offset 0 bitfield（包含 EIP-7623 calldata floor activation bit）。该 slot 直接调用 `feed_sequential_shadow::arbos::history_storage_slot(parent_number)`，即 `parent_number % 0x5ffd0`；按父块号取值，不用 child number，也不套用8192槽假设。边界测试覆盖 `0x5ffcf`、`0x5ffd0` 与 `0x5ffd1`。已从锁定源码核对storage key mapping；pricing layout manifest中scalar与vector length slot有常量反例测试。单批最多128个请求，所有字段绑定同一anchor/epoch，RPC response仍必须经过现有 `rpc_adapter::execute_plan` 与 `system_parent_plan::ingest_responses` 的计划、call id、method、params、anchor校验。测试还直接调用B模块 `start_block_overlay::build_parent_read_plan(parent,hash,Some(2))`，确认B计划要求的同锚物理storage keys与history codeHash账户请求都包含在phase1+phase2计划中。

Vector 读取分两阶段：先读 vector length，再由 `phase2_single_constraints` 从同锚、`BlockEnd/RpcParentState` 的producer-ingest结果提取single length；缺值报错，长度超过本地单批预算32则拒绝，范围内才计划每项target/adjustmentWindow/backlog三槽。这个32是本工具预算，不是协议限值；Nitro l2pricing源码注明ArbOS v60起历史20项限制已忽略，当前目标版本为61。Multi vector当前只读length，动态entry布局未闭合；timeout queue只读指针，队列条目与retryable数据未计划。History account响应被producer解析为AccountPresent后，`history_code_request`才用锚定 codeHash生成eth_getCode计划；若输入明确为AccountAbsent则拒绝生成代码请求。eth_getProof为节点/RPC信任域响应，producer不在本机做MPT stateRoot密码学验证。

T-008把phase1/phase2接入launch-only单个有界worker：每个已映射feed在arrival时携带原始事件、causal candidate、sequence、L1号和feed前的parent `BlockAnchor`，以固定loopback8547 client读取同锚system slots。每个HTTP call前后重新检查P4、observer health与root盘；queue容量2；RPC单请求≤2秒、整plan≤30秒。worker继续读history code，并新增Nitro `StorageBackedBytes` ChainConfig subspace 7：先读offset0长度，拒绝错误锚/超16KiB/零长度，再按`arbos_storage_slot(7,offset)`读取精确数据slot并只取最后word所需字节。长度624且SHA-256与profile固定ChainConfig digest相等时还会解析JSON字段并逐项对比chainId、EnableArbOS、debug precompile、DAC、initial ArbOS version和code-size limits；response为RPC信任域且本地未做MPT验证。Root system plan还读取L1Pricing的`payRewardsTo/unitsSinceUpdate/pricePerUnit/perBatchGasCost/l1FeesAvailable`以及ArbOS root的`networkFeeAccount/infraFeeAccount/Brotli level/nativeTokenEnabledFromTime/transactionFilteringEnabledFromTime/collectTips`对应slot；这些值本身不等于执行了poster费用结算。不能将外部posthoc proof回填到feed前锚。

自动worker目前输出`SYSTEM_PREFETCHED_BLOCK_EXECUTION_NOT_READY`及`complete=false`的同锚partial snapshot；它仍没有生成可运行的`BlockInput`、调用`run_block`或产生prediction result。新增`causal_header_evidence`仅做header源字段装配：复用feed前父header和feed L1字段；child BaseFeeWei仅当parent `multiGasConstraints.length=0`才读取同锚`L2Pricing.BaseFeeWei`，非零multi长度或缺值时留空；ArbOS parent version>0时，按锁定geth ArbOS Random分支取`prevrandao=H256(difficulty)`，保留source-reported hash并标独立验证=false；slot/blob字段不默认值。普通parent EVM动态读集、multi-vector条目、retryable内容/timeout、StartBlock写后状态与fee settlement仍未进入`BlockInput`。B startBlock overlay仍是throwaway诊断overlay，A还未将其集成到顺序EVM执行。结果保持qualified/prediction/net false。只有由库profile和真实执行门决定资格，不能手工翻转。

新增launch-only `causal_input_candidate` 路径只对映射已在该feed到达前锁定的未来feed输出；锁映射前的feed不会重算。父header必须已经被Rust观察并缓存，Rust接收时间和collector源 `mono_ns` 都早于feed，并且缓存的前一header与父header `parentHash`相连；不读取当前child `newHeads`。feed outer `blockHash`保留为 `source_reported_block_hash`，可作为来源报告的当前块身份候选；它不等于本地按完整child header重算/验证的hash，后者目前为null。离线目标源码 `nitro-v3.12.1-arbos-block_processor.go`（SHA-256 `1a847ed646a64f8df933d44dcce75f7dd062890363927739395f077cd906ac34`）定义 child number = parent+1、timestamp = `max(L1 header timestamp,parent.Time)`、coinbase=poster、gasLimit=`l2pricing.GethBlockGasLimit`、difficulty=1、mixDigest/extra复制parent。`nitro-v3.12.1-arbos-l2pricing.go`（SHA-256 `3b59b6f6d5b2ada784819f0cc5b765c8d2cd805d73e0aeb0d571969a97cb1c12`）给出 gasLimit=`1<<50`。输入头JSON `sender`对应Poster的证据来自T001归档 `nitro-incomingmessage.go`（SHA-256 `10ed476fcc6da061d49658f171013b21184a860378bbe6650e50cca248f9f9eb`）；该类型源未包含在v3.12.1 manifest，所以候选保留feed sender，但 target-build JSON绑定仍需核验。父header的hash/number/time/mixHash/extraData来自feed前缓存的8548头。T-008后，worker可从同锚phase1读到`multiGasConstraints.length`和`BaseFeeWei()`：仅multi length确为0时按`CommitMultiGasFees` no-op分支使用parent BaseFeeWei；非零/未知分支仍不能推算child baseFee。`prevrandao`依锁定Nitro/geth ArbOS分支为`BigToHash(difficulty)`，非parent mixDigest。child hash仍无法从来源报告的 `blockHash`独立验证，完整父EVM状态、交易prefix闭合和canonical `startBlock`执行/overlay合并也缺。输出 `simulation_input=null`、`qualified=false`，不调用revm、不生成预测/NET。这里是部分头部的条件重建，不能据此声称真实EVM header完整。

P4 路径存在时启动前和运行中都停止；另检查根盘使用率超过 85%、外层1830秒上限、channel ready 后 `newHeads` 超过 1 秒未到达、单行超过 16 MiB、队列超过128行或32MiB、pipe EOF/连接异常。collector仍限定1800秒；外层额外留15秒readiness和15秒正常end/drain余量。启动 channel readiness 最多等待 15 秒；启动期间 feed 不建立 head-health 基线。`newHeads` 订阅先发，最多8个订阅请求以有界启动burst发送，随后立即读帧，避免逐条1秒节流造成订阅事件在待处理队列中过期。head freshness 比较 collector `mono_ns` 与 runner 同机 monotonic；不以 Rust 队列处理时间替代采集到达时间，ready 前已有的旧 head 也不会被重置为新鲜。launch 模式另从 feed outer blockHash 与 `newHeads` hash 配对，只有至少3组 sequence、height连续且parentHash链接的观测样本才锁定运行期映射；映射未知最多等15秒后以 `health_unknown` 和 guard trip 停止。映射锁定后，未匹配的最老feed按原始 feed monotonic 时间超过1秒即停，即使 newHeads 仍持续到达也不会掩盖滞后。若最新head仍是最近一个经hash精确配对的已映射tip，后续新feed只在hash存在、映射高度高于该tip且原始feed年龄不超过1秒时，可暂时覆盖基于旧head时刻的通用静默计时；pending超过1秒仍由独立护栏停止，迟到超过1秒的配对也保留停止记录。head可以先于feed到达，只要source monotonic非零、hash和已锁mapping相符；负向feed→head差值不算正向超时。映射前、非同机时钟、缺hash、末端不匹配、reorg/mapping reset均保留原head-age护栏。该映射只用于健康监测，不回填当前输入。`collector_readonly.py` 的 `newHeads` 输出事件名为 `head`，与 Rust 分发一致。输入pipe背压超过1秒会终止runner自己的collector子进程；异常后不重连，记录终止原因。channel 未 ready 或未收到正常 `end` 的 EOF 会标记 `early_pipe_close=true`。runtime 检查每 200 ms，根盘检查每 2 秒。

汇总按 8548 白名单日志回调计数，不把 feed heartbeat 当交易或触发；probe 记录不增加这些计数；实际 NET/hitrate 固定为 null。只有当 Python `start.clock_implementation` 精确报告 `clock_gettime(CLOCK_MONOTONIC)` 后，Rust 才记录同机首条日志时间，并计算 `diagnostic_ordering_count`（块级整块模拟完成早于该块首条白名单日志的数量），这不是逐池/逐交易 NET。外部 JSON 的 `qualified=true` 不会生成预测；当前库 ArbOS qualification false，`qualified_prediction_count`固定0。分母小于 10 时 `decision_status=DEGENERATE`。负结果保留，不写入预设正结论。

离线协议支持显式 `simulation_input`、`rpc_plan` 与 `rpc_response_batch`：缺项时调用 `feed_parent_prefetch::plan_for_requests` 输出 parent-hash-bound计划；原始 `call_id`/params/anchor响应经 `ingest` 验证后生成 `PrefetchDone`，追加到本块隔离输入，再从父态重跑。`rpc_adapter::execute_plan`对严格匹配producer计划的只读调用执行真实loopback transport；每请求前后由guard检查P4/磁盘/监督器健康，单请求绝对deadline≤2秒、整批≤30秒、单响应≤8MiB、批次≤32MiB。网络client固定未认证 `127.0.0.1:8547`，校验HTTP status、Content-Length、JSON-RPC版本/id/result-error互斥；失败即停止，不重试。T-008 launch-only feed worker已显式启用此client，仅限固定只读parent state计划；allowlist为观测读取方法以及 `eth_getCode` / `eth_getProof`；无交易发送、trace或eth_call。候选代码尚未通过新包节点运行。

`CanonicalReadSetBridge` 是镜像/producer的consumer接口：它把模拟输出字段请求作为真实 `MirrorDb` 读取并合并到 `CanonicalMirror` 的预测read-set；连续新父锚时用 `plan_for_refresh` 分开RPC和pool-log请求，通过 `ingest`验证RPC、由调用方提供独立pool-log值后完成 `CanonicalRefreshSession` 并安装。它不合并预测值或overlay，且 `complete_mirror`仍为false。该接口和fake transport有本地闭环测试；自动feed worker目前只执行系统slot和ChainConfig计划，未产生EVM动态readset，也未自动retry `BlockInput`。

## 未闭合能力与 readiness

本版本**不是完整 realtime predictor，也不宣称 pool-hit ready**。T-008 launch-only异步worker在feed到达时先以固定loopback只读RPC验证`eth_chainId=4663`及`web3_clientVersion`精确匹配锁定Nitro构建，缓存证明时刻且不重连；缺失/不匹配时只跳过候选。worker随后从同父hash预取history、pricing、queue、费用、Features及恰好624字节的ChainConfig状态，构造canonical StartBlock overlay输入，并调用顺序`run_block`。遇账户或storage miss时会在同一父锚刷新并整块重跑；整任务绝对deadline 5秒、最多512个RPC调用、最多256个父态请求字段、最多128轮，超限该块停止且不计预测。`BlockOutput.qualification`六个library gate与worker有效预测时钟共同决定final summary的`automatic_qualified_prediction_count`；`automatic_attempt_count`、`automatic_block_output_attempt_count`、`automatic_unqualified_result_count`及`automatic_skipped_count`分别保留尝试/执行/未合格/跳过数。旧诊断计数单独为`diagnostic_qualified_prediction_count=0`。caller布尔和外部后验proof不产生资格。普通交易Nitro语义/费用或EVM read-set缺项时仍是diagnostic结果。当前块`newHeads`属后验信息，绝不补入feed-arrival输入。`coverage.complete_mirror=false`不得升格为完整全链父态。没有真实资格预测时NET/hitrate为null；probe只提供短时tx0调查证据，不给预测路径补状态。collector start record现保留完整`v2v3_addresses`和`v4_pool_ids`白名单数组，供离线分析保留false-positive分母。仅启动一个successor probe sampler；旧独立ArbOS probe不启动，collector的RPC sample target为0。自动prefetch queue容量2；观察管道queue上限128行/32MiB、单行16MiB；超预算立即停，持续背压超过1秒也停。Linux单调clock读取失败panic并终止进程。

运行前条件：P4_WINDOW 已由一级确认关闭；父级 review 过 Linux cross-build 与 memfd SSH-stdin launcher；可用外置 Linux Rust 1.93 sysroot；节点启动由父级 nice19 执行；feed inputs 的 whitelist/watchlist 文件存在且来源经审；根盘低于 85%。当前 P4_WINDOW 存在时禁止执行 `--launch-collector`。本批仅使用fake transport和stdin fixture，没有访问loopback RPC、真实网络、节点或启动collector，实际实时样本数 n=0。

父级未来审阅后的本机启动形式（不是本轮执行命令）：

```sh
feed_shadow_live --launch-collector
```

外层启动器必须将编译后的 Linux ELF 通过 stdin 写入 `memfd_create` 并执行 `/proc/self/fd/N`，不得落节点文件；将 stdout 原样压缩回 Mac。新候选源仅由父级审查并另行构建；即使之后运行，也必须由P4/root/head-health监督器控制同锚prefetch。当前源码编辑与测试没有连接loopback、SSH或节点。

## 验证

```sh
CARGO_NET_OFFLINE=true cargo test --offline --manifest-path tools/feed_shadow_live/Cargo.toml --jobs 2
```

worker结果每轮最多取一个，避免连续大结果排空队列时饿死feed/head事件。外层结果保留BlockOutput的交易logs、状态delta、资格gate、版本及计时；重复的大状态快照与`final_overlay`完整放在`state_evidence`传输包，`snapshot`与`result.final_overlay`设为null。传输包schema为`feed_shadow_live.state_evidence_transport.v1`，字段`encoding=gzip+base64`、`payload_schema=feed_shadow_live.state_evidence.v1`、`source_sha256`（未压缩payload字节SHA-256）、`uncompressed_bytes`、`compressed_bytes`、`payload_base64`；解压JSON含原始`snapshot`与`final_overlay`。gzip级别1，无损；不能只凭外层null推断原状态不存在。

测试覆盖RPC method拒绝、请求前后健康guard/失败停止、request和全批deadline、HTTP status/Content-Length/chunked/JSON-RPC反例、fake父锚计划执行、canonical read-set merge→producer refresh ingest→install、feed到达即输出missing-map blocker/未来head不回填/mapping样本hash链校验、压缩证据SHA/长度/JSON往返，以及原有时钟/资格/P4/pipe/feed-log/probe路径。测试没有连接真实feed/RPC。

## 离线 capture timing analyzer

`analyze_capture.py` 只分析已经封存的离线材料。对 `.gz` 用 `--gzip-complete` 并读到 gzip EOF 验证校验尾；只有同时观察到 `channels_ready`、`end.status=COMPLETED`、`summary.input_closed=true` 且 `early_pipe_close=false`、成功 `collector_exit` 才输出 `completeness=COMPLETE`。无结束标记、非正常结束或截断输入不能标完整。JSONL 前缀必须显式使用 `--immutable-prefix`；分析前后文件大小与 SHA-256 必须相同，结果固定标 `PARTIAL`。

工具复用 `tools.feed_stage0_t002_analysis.fast_extract_feed_txs` 从 feed 原始签名交易字节算 hash；按 tx hash 与 collector logs 匹配，重复 hash 使用最早 feed source `mono_ns`。pool type 按日志 topic/emitter分类为 V2、V3、Algebra、V4；V2 Sync 与 Swap 另存 `event_type`。按源时钟计算 `log mono_ns - earliest feed mono_ns`，保留负值，字段名为 `feed_to_log_delta_ms`；这只是观察器到日志的时间差，不是预测 NET。Rust queue `received_mono_ns` 不参与间隔计算。汇总同时给原始 log denominator、唯一 trigger tx denominator、hash matched/gap 和各池型分母。小于30项的统计标 `DEGENERATE`。

分析器不把任意 JSON 的 `qualified=true` 当作真实预测；只有观察采集结构时并不存在 library-authenticated qualification record，所以合格预测数维持0，pool hit rate 与 NET 为 null，理由保留在 JSON。读取超过16MiB的行或512MiB的单源流会拒绝分析。示例：

```sh
python3 tools/feed_shadow_live/analyze_capture.py \
  --input /path/to/frozen-prefix.jsonl --immutable-prefix \
  --out-dir /external/artifacts/ops/t2/feed/T007-live-logs/timing
```

## 本地构建与启动包

`build_linux.py` 使用外置官方 Rust 1.93 sysroot 与 cargo-zigbuild，target为x86_64 Linux/glibc2.31；Homebrew rustc与官方Linux std曾因crate metadata不匹配失败，已改用同版官方host rustc。未在节点构建。

`launch_readonly.py` 默认仅检查ELF与输出准备元数据，不连接SSH。收到本会话主脑P4清除通知后，父级才使用 `--execute-after-notice`：SSH stdin传入已验收ELF，节点先核对P4/根盘、nice19，通过Linux memfd执行，节点不落脚本、二进制或产物；stdout gzip只写Mac外置盘。节点collector30min上限，Mac外层33min超时终止自身SSH。启动时仍独立检查P4，通知不替代文件门。

此前观察器ELF已由父级在节点完成30分钟只读运行并封存原件；该在线ELF的完整未提交编译源快照未保存，精确source-to-ELF绑定未知。本轮因果候选、系统读取计划和组合模块是后续候选源码，尚未在节点部署运行。完整自动输入、持续账户镜像、网络prefetch调用与ArbOS转换仍缺，真实池型准确率与NET保持UNKNOWN；观察器捕获量不进入预测分母。
