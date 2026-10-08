# Feed shadow live observer / staging

## 当前提供的能力

`tools/feed_shadow_live` 是持久 Rust 事件驱动器。`--launch-collector` 模式从进程内存 pipe 启动 vendored Python 只读观察器，订阅一条官方 feed 与 8548 `newHeads` / 白名单池 logs；采集器 stdout 由同一个 Rust 进程持续消费，不按块重启 CLI。`collector_readonly.py` 来自 `mev-bot-artifacts/ops/t2/feed/T006-logs/collector-node.py`，源 SHA-256 为 `040e796b7fc29e599ec5d8d0726aba53702af74286489e9a7dd6c7ea54dc7d2c`；vendor差异是移除尾部 T006 专用 P4 豁免、恢复普通 `main()`、把 8547 full-block RPC worker 替换成空闲退出等待，并在 start 事件增加配置字段 `feed_host`。启动参数固定 `sample-target=0`、`max-rps=1.0`；观察器本身没有8547访问路径。节点上不落脚本或数据文件。

Linux launch 模式收到带 `feed.mainnet.chain.robinhood.com` 的 `start` 和 `channels_ready` 后，会把这两个实际观察事件及 Rust 同机接收时间通过 stdin 交给内嵌的 `tools/feed_arbos_probe/probe.py`。它最多运行30秒、检查最多3个候选块，并只向 loopback 8547 发送该脚本白名单内的只读请求；不调用 `debug_traceBlockByHash`、`traceCall` 或区块级 trace。probe 每行输出被标记为 `source=arbos_probe` 并从观察器/预测统计路径隔离。P4、磁盘、head-lag、pipe backlog 或运行超时会终止并回收probe与观察器进程。错误 handshake 在任何 RPC 前退出。此探针只准备 ArbOS tx0 证据，不构成预测器，也不代表池命中或 NET 实测。

默认模式从 stdin 读取 fake/外层 collector JSONL，便于离线验证。输出 stdout 为 `feed_shadow_live.event.v1` JSONL，每个 `observed` envelope 保留完整 `collector` 原始事件及 Rust 收到时的 `received_mono_ns`。输出可由外层 SSH-stdin 启动器转发到 Mac gzip；本 crate 自己不连接 SSH，也不写输出文件。

B3 增加了feed到达时的 `automatic_input_status`：当场解析原始feed frame、`sequenceNumber` 和 L1 IncomingMessage header，保留feed源 `mono_ns` 与Rust接收 `mono_ns`。不会等待当前块 `newHeads` 再装配输入。sequence→L2-height映射缺省为UNKNOWN；可选 `--sequence-height-evidence-json=PATH` 提供至少3组连续、offset相同、hash父链相接的样本。未提供映射时立即输出 `BLOCKED_SEQUENCE_HEIGHT_MAP_UNKNOWN`。映射可用时也只引用feed到达前缓存且父链相接的parent header；后续当前块 `newHeads` 仅产生 `posthoc_head_join`，不回填、不计预测/NET。feed L1 header里的L1 blockNumber/timestamp/baseFeeL1不是L2 EVM header/environment。当前Fork、L2 header、L1上下文、完整feed前缀与canonical ArbOS步骤缺失时只输出带 `null` 未知字段的 `simulation_input_candidate`，`simulation_input`保持null，runner不会把候选传给revm。

P4 路径存在时启动前和运行中都停止；另检查根盘使用率超过 85%、30 分钟上限、feed seq 到 8548 head 超过 1 秒、单行超过 16 MiB、队列超过128行或32MiB、pipe EOF/连接异常。输入pipe背压超过1秒会终止runner自己的collector子进程；异常后不重连，记录终止原因。channel 未 ready 或未收到正常 `end` 的 EOF 会标记 `early_pipe_close=true`。runtime 检查每 200 ms，根盘检查每 2 秒。

汇总按 8548 白名单日志回调计数，不把 feed heartbeat 当交易或触发；probe 记录不增加这些计数；实际 NET/hitrate 固定为 null。只有当 Python `start.clock_implementation` 精确报告 `clock_gettime(CLOCK_MONOTONIC)` 后，Rust 才记录同机首条日志时间，并计算 `diagnostic_ordering_count`（块级整块模拟完成早于该块首条白名单日志的数量），这不是逐池/逐交易 NET。外部 JSON 的 `qualified=true` 不会生成预测；当前库 ArbOS qualification false，`qualified_prediction_count`固定0。分母小于 10 时 `decision_status=DEGENERATE`。负结果保留，不写入预设正结论。

离线协议支持显式 `simulation_input`、`rpc_plan` 与 `rpc_response_batch`：缺项时调用 `feed_parent_prefetch::plan_for_requests` 输出 parent-hash-bound计划；原始 `call_id`/params/anchor响应经 `ingest` 验证后生成 `PrefetchDone`，追加到本块隔离输入，再从父态重跑。新增 `rpc_adapter::execute_plan` 可执行严格匹配producer计划的只读调用；每请求前后由guard检查P4/磁盘/监督器健康，单请求绝对deadline≤2秒、整批≤30秒、单响应≤8MiB、批次≤32MiB。唯一网络client固定未认证 `127.0.0.1:8547`，校验HTTP status、Content-Length、JSON-RPC版本/id/result-error互斥；失败即停止，不重试。调用需由上层显式创建client并调用，本轮runner没有loopback prefetch开关，也没有启动client。allowlist为四个观测读取方法以及 `eth_getCode` / `eth_getProof`；无交易发送、trace或eth_call。

`CanonicalReadSetBridge` 是镜像/producer的consumer接口：它把模拟输出字段请求作为真实 `MirrorDb` 读取并合并到 `CanonicalMirror` 的预测read-set；连续新父锚时用 `plan_for_refresh` 分开RPC和pool-log请求，通过 `ingest`验证RPC、由调用方提供独立pool-log值后完成 `CanonicalRefreshSession` 并安装。它不合并预测值或overlay，且 `complete_mirror`仍为false。该接口和fake transport有本地闭环测试，但自动feed候选目前因上下文缺失不能产生EVM read-set；接口尚未接入runner的自动feed循环。

## 未闭合能力与 readiness

本版本**不是完整 realtime predictor，也不宣称 pool-hit ready**。B3在feed到达时自动生成输入状态/部分候选，但**尚未自动产生可执行的 `feed_sequential_shadow::BlockInput`、调用revm或前向预测**；height映射、准确L2 header/fork、L1 context、完整prefix与ArbOS canonical transition缺失。当前块 `newHeads` 属后验信息，绝不补入feed-arrival输入。runner仍可接收调用方显式提供的 `simulation_input`；只读parent-RPC适配与canonical read-set刷新是可单测的显式API，不由feed循环触发。`coverage.complete_mirror=false`不得升格为完整父态。无真实资格结果时NET/hitrate为null；probe只提供短时tx0调查证据，不给预测路径补状态。queue上限128行/32MiB、单行16MiB；超预算立即停，持续背压超过1秒也停。Linux单调clock读取失败panic并终止进程。

运行前条件：P4_WINDOW 已由一级确认关闭；父级 review 过 Linux cross-build 与 memfd SSH-stdin launcher；可用外置 Linux Rust 1.93 sysroot；节点启动由父级 nice19 执行；feed inputs 的 whitelist/watchlist 文件存在且来源经审；根盘低于 85%。当前 P4_WINDOW 存在时禁止执行 `--launch-collector`。本批仅使用fake transport和stdin fixture，没有访问loopback RPC、真实网络、节点或启动collector，实际实时样本数 n=0。

父级未来审阅后的本机启动形式（不是本轮执行命令）：

```sh
feed_shadow_live --launch-collector
```

外层启动器必须将编译后的 Linux ELF 通过 stdin 写入 `memfd_create` 并执行 `/proc/self/fd/N`，不得落节点文件；将 stdout 原样压缩回 Mac。未来若调用loopback prefetch API，须由父级在P4/root/head-health监督器内显式配置并调用；本批未调用。

## 验证

```sh
CARGO_NET_OFFLINE=true cargo test --offline --manifest-path tools/feed_shadow_live/Cargo.toml --jobs 2
```

测试覆盖RPC method拒绝、请求前后健康guard/失败停止、request和全批deadline、HTTP status/Content-Length/chunked/JSON-RPC反例、fake父锚计划执行、canonical read-set merge→producer refresh ingest→install、feed到达即输出missing-map blocker/未来head不回填/mapping样本hash链校验，以及原有时钟/资格/P4/pipe/feed-log/probe路径。测试没有连接真实feed/RPC。

## 本地构建与启动包

`build_linux.py` 使用外置官方 Rust 1.93 sysroot 与 cargo-zigbuild，target为x86_64 Linux/glibc2.31；Homebrew rustc与官方Linux std曾因crate metadata不匹配失败，已改用同版官方host rustc。未在节点构建。

`launch_readonly.py` 默认仅检查ELF与输出准备元数据，不连接SSH。收到本会话主脑P4清除通知后，父级才使用 `--execute-after-notice`：SSH stdin传入已验收ELF，节点先核对P4/根盘、nice19，通过Linux memfd执行，节点不落脚本、二进制或产物；stdout gzip只写Mac外置盘。节点collector30min上限，Mac外层33min超时终止自身SSH。启动时仍独立检查P4，通知不替代文件门。

Linux ELF只完成交叉构建和静态检查，节点实际运行尚未验证。启动包准备完成不能称完整实时预测器就绪：自动因果header/持续全账户镜像组装、网络prefetch客户端与ArbOS完整transition仍缺。真实池型准确率与NET保持UNKNOWN，不能以observer捕获量代替。
