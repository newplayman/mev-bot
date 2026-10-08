# Feed shadow live observer / staging

## 当前提供的能力

`tools/feed_shadow_live` 是持久 Rust 事件驱动器。`--launch-collector` 模式从进程内存 pipe 启动 vendored Python 只读观察器，订阅一条官方 feed 与 8548 `newHeads` / 白名单池 logs；采集器 stdout 由同一个 Rust 进程持续消费，不按块重启 CLI。`collector_readonly.py` 来自 `mev-bot-artifacts/ops/t2/feed/T006-logs/collector-node.py`，源 SHA-256 为 `040e796b7fc29e599ec5d8d0726aba53702af74286489e9a7dd6c7ea54dc7d2c`；vendor差异是移除尾部 T006 专用 P4 豁免、恢复普通 `main()`、把 8547 full-block RPC worker 替换成空闲退出等待，并在 start 事件增加配置字段 `feed_host`。启动参数固定 `sample-target=0`、`max-rps=1.0`；观察器本身没有8547访问路径。节点上不落脚本或数据文件。

Linux launch 模式收到带 `feed.mainnet.chain.robinhood.com` 的 `start` 和 `channels_ready` 后，会把这两个实际观察事件及 Rust 同机接收时间通过 stdin 交给内嵌的 `tools/feed_arbos_probe/probe.py`。它最多运行30秒、检查最多3个候选块，并只向 loopback 8547 发送该脚本白名单内的只读请求；不调用 `debug_traceBlockByHash`、`traceCall` 或区块级 trace。probe 每行输出被标记为 `source=arbos_probe` 并从观察器/预测统计路径隔离。P4、磁盘、head-lag、pipe backlog 或运行超时会终止并回收probe与观察器进程。错误 handshake 在任何 RPC 前退出。此探针只准备 ArbOS tx0 证据，不构成预测器，也不代表池命中或 NET 实测。

默认模式从 stdin 读取 fake/外层 collector JSONL，便于离线验证。输出 stdout 为 `feed_shadow_live.event.v1` JSONL，每个 `observed` envelope 保留完整 `collector` 原始事件及 Rust 收到时的 `received_mono_ns`。输出可由外层 SSH-stdin 启动器转发到 Mac gzip；本 crate 自己不连接 SSH，也不写输出文件。

P4 路径存在时启动前和运行中都停止；另检查根盘使用率超过 85%、30 分钟上限、feed seq 到 8548 head 超过 1 秒、单行超过 16 MiB、队列超过128行或32MiB、pipe EOF/连接异常。输入pipe背压超过1秒会终止runner自己的collector子进程；异常后不重连，记录终止原因。channel 未 ready 或未收到正常 `end` 的 EOF 会标记 `early_pipe_close=true`。runtime 检查每 200 ms，根盘检查每 2 秒。

汇总按 8548 白名单日志回调计数，不把 feed heartbeat 当交易或触发；probe 记录不增加这些计数；实际 NET/hitrate 固定为 null。只有当 Python `start.clock_implementation` 精确报告 `clock_gettime(CLOCK_MONOTONIC)` 后，Rust 才记录同机首条日志时间，并计算 `diagnostic_ordering_count`（块级整块模拟完成早于该块首条白名单日志的数量），这不是逐池/逐交易 NET。外部 JSON 的 `qualified=true` 不会生成预测；当前库 ArbOS qualification false，`qualified_prediction_count`固定0。分母小于 10 时 `decision_status=DEGENERATE`。负结果保留，不写入预设正结论。

离线协议支持 `simulation_input`、`rpc_plan` 与 `rpc_response_batch`：缺项时调用 `feed_parent_prefetch::plan_for_requests` 输出 parent-hash-bound 请求计划；外部执行器可回传带原 `call_id`/params/anchor 的响应，由 `ingest` 验证后生成 `PrefetchDone` 并把父态条目追加到该 block 的隔离输入，再从父态重跑。allowlist 是 6 个明确只读方法：四个观测读取方法，加 `eth_getCode` 和 `eth_getProof`。预测路径仍无 RPC socket client；单独的 ArbOS 探针只在上述 observer handshake 后访问 loopback 8547。

## 未闭合能力与 readiness

本版本**不是完整 realtime predictor，也不宣称 pool-hit ready**。runner 可以接收 `simulation_input` 并调用 `feed_sequential_shadow`，也能为其缺项生成计划、接收外部响应并从父态整块重跑；但尚未从官方 feed + 8548 head + 同父 hash 镜像自动组装 `simulation_input`。launch 模式的 collector 子进程 stdout 是唯一观察器消息源，当前没有可接入的双向 control pipe 来注入 simulation input / RPC responses；probe 只提供短时 tx0 调查证据，不给预测路径补状态。ArbOS canonical 系统步骤、L1 上下文、anchor/reorg 协调仍闭合不足；无真实资格结果时不能计入 NET prediction。`coverage.complete_mirror=false` 是 producer 固定事实，不得升格为完整父态。queue 上限为 128条且合计32MiB，单行最大16MiB；超预算立即停，持续背压超过1秒也停。Linux单调clock读取失败panic并终止进程。

运行前条件：P4_WINDOW 已由一级确认关闭；父级 review 过 Linux cross-build 与 memfd SSH-stdin launcher；可用外置 Linux Rust 1.93 sysroot；节点启动由父级 nice19 执行；feed inputs 的 whitelist/watchlist 文件存在且来源经审；根盘低于 85%。当前 P4_WINDOW 存在时禁止执行 `--launch-collector`。本任务没有连接网络、节点或启动 collector，实际实时样本数 n=0。

父级未来审阅后的本机启动形式（不是本轮执行命令）：

```sh
feed_shadow_live --launch-collector
```

外层启动器必须将编译后的 Linux ELF 通过 stdin 写入 `memfd_create` 并执行 `/proc/self/fd/N`，不得落节点文件；将 stdout 原样压缩回 Mac。本 crate 不带任何密钥、交易发送接口、`debug_trace*`、`eth_call` 或地址发现路径；虽然白名单含 `eth_getCode` / `eth_getProof`，本版本并无可发送 8547 请求的 RPC client。

## 验证

```sh
CARGO_NET_OFFLINE=true cargo test --offline --manifest-path tools/feed_shadow_live/Cargo.toml --jobs 2
```

测试覆盖 RPC 方法拒绝、时钟不可比时NET/hitrate为null、同机排序仅作diagnostic、注入布尔不能生成prediction、cache miss不转prediction、P4启动拒绝、未ready pipe EOF、head lag >1秒停止、队列背压>1秒停止、白名单logs分母独立于prediction、真实顺序模拟fixture能生成父锚请求计划、fake probe handshake/错误退出隔离、真实probe对错误feed_host在RPC前拒绝。测试没有连接真实feed/RPC。

## 本地构建与启动包

`build_linux.py` 使用外置官方 Rust 1.93 sysroot 与 cargo-zigbuild，target为x86_64 Linux/glibc2.31；Homebrew rustc与官方Linux std曾因crate metadata不匹配失败，已改用同版官方host rustc。未在节点构建。

`launch_readonly.py` 默认仅检查ELF与输出准备元数据，不连接SSH。收到本会话主脑P4清除通知后，父级才使用 `--execute-after-notice`：SSH stdin传入已验收ELF，节点先核对P4/根盘、nice19，通过Linux memfd执行，节点不落脚本、二进制或产物；stdout gzip只写Mac外置盘。节点collector30min上限，Mac外层33min超时终止自身SSH。启动时仍独立检查P4，通知不替代文件门。

Linux ELF只完成交叉构建和静态检查，节点实际运行尚未验证。启动包准备完成不能称完整实时预测器就绪：自动因果header/持续全账户镜像组装、网络prefetch客户端与ArbOS完整transition仍缺。真实池型准确率与NET保持UNKNOWN，不能以observer捕获量代替。
