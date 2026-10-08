# successor_probe 使用与证据边界

`successor_probe.py` 是只读、离线可测的后验采样器。导入模块不会联网。执行会对固定 loopback `127.0.0.1:8547` 串行发 HTTP JSON-RPC，不开 WS、不订阅 feed/8548；只允许 `web3_clientVersion`、`eth_chainId`、`eth_getBlockByNumber/ByHash`、`eth_getTransactionReceipt`、`debug_traceTransaction`、`eth_getProof`。每个请求有 2 秒绝对截止（SIGALRM/setitimer 覆盖连接与慢流读取）及 8 MiB 响应上限，单次总时限最多 30 秒，最多 3 个块；遇 RPC/guard 错误不重试。执行限定在主线程以保证绝对截止；setup/restore SIGALRM handler 与既存 timer。运行会将进程 nice 调至至少 19。根盘占用超过 85%、固定 P4 文件存在、observer supervisor pipe EOF/停止，都会在下一次请求前或收到响应后终止。

## 采样流程

必须由外层 supervisor 传入继承的 `--observer-control-fd`，并把现有单 feed + 8548 observer 的 `channels_ready` 输出包装为第一行 JSON；该事件必须在当前 host monotonic clock 上新鲜至多 5 秒：

```json
{"schema":"feed_shadow_live.event.v1","kind":"observed","clock_domain":"host_monotonic","received_mono_ns":123,"collector_start":{"feed_host":"feed.mainnet.chain.robinhood.com"},"collector":{"kind":"channels_ready","mono_ns":122},"observer_health":{"status":"active","channels":["feed","8548logs"],"sequence":1}}
```

后续 supervisor 在同一管道发送递增 `sequence` 的 `{"kind":"observer_health","status":"active","sequence":2}`；observer 停止时发送 `status` 非 `active` 或关闭管道。脚本 heartbeat deadman 为 3 秒，但父级 outer 1 秒 health/head guard 才是上线必需的权威停止闸；supervisor 必须在该护栏触发时立即停止子进程。该控制管道应由外层 supervisor 从现有采集器健康状态桥接，不应另开 WS/feed 连接。`channels_ready` 只代表采集器通道已确认；脚本还要求 loopback `latest` 两次返回相邻且 parentHash 相连的高度，才把 RPC head 标为推进。时间戳秒粒度不用于判断 head 新鲜度。该 RPC 头推进不能单独证明远端采集器健康，也不构成精确 1 秒 head freshness 证明；JSON 输出始终保留 `head_health_asserted=false`。

启动后核对 `eth_chainId=0x1237`，取得两个相邻 latest header；对新块拉完整交易列表与 tx0、parent header。仅当 tx0 经 type `0x6a`、index0、system sender/target、StartBlock selector及 ABI四个 u64 检查，才采 tx0 receipt 和 `debug_traceTransaction(prestateTracer,diffMode=true,timeout=1s)`。再选同块 tx0 后第一笔非 `0x6a` 且有 hash 的已打包交易，采 `debug_traceTransaction(prestateTracer,diffMode=false,timeout=1s)`。后者是 ordinary tx 的完整 prestate tracer 返回；它包含 tracer 报告的 touched prestate，不标注单独的读/写方向。比较字段只报告“prestate touch overlap”和值是否等于 tx0 post 值，`read_proven=false`。系统写集差分只接受 pre/post 两侧都有的字段/槽；单侧缺失单列 UNKNOWN。

对 ordinary trace 中触及账户（并优先包含 sender、to），最多每块对 4 个地址调用 `eth_getProof(address, slots, {blockHash: parentHash, requireCanonical:true})`；slots 来自 ordinary prestate touched slots，最多16个/地址，并补入同地址 tx0 写槽。这个证明锚在父块状态，即 tx0 执行前；不是 ordinary tx 前的状态。输出保留 parent header 和 stateRoot、proof 的 account/storage 数值、hash及节点数，但本工具不执行 MPT 密码学验证，也不会从零 balance/nonce/codeHash 推断账户不存在。`account_exists` 固定为 null。缺少的账户或字段继续为 UNKNOWN，不补零。证明源码/状态没有被本工具验证时，不得作为 prefetch ready 或 qualified mirror。

比较集合只是 tx0 tracer 两侧可比较的写集，与下一笔普通交易 prestate tracer 报告的 touched fields/slots 交集。它既不表示 Nitro StartBlock 的完整 read-set，也不区分普通交易对该槽的读与写。v3.12.1 / ArbOS61 的 L2 pricing 还需按约束模式枚举动态读取：先检查 multiGasConstraints 长度，再检查 gasConstraints 长度，否则 legacy；各分支需读取 minBaseFee 和相应 backlog/constraint 参数。动态 vector 的物理槽尚未在本脚本中定位，必须保留 `UNKNOWN`，不得猜 slot。EIP-2935、L1 blockhash、retryable、upgrade 的系统调用也不由这个交集采样器执行。

每笔结束后以该块高度 `eth_getBlockByNumber` 复查 canonical hash；不匹配标记绑定缺口。当前块头通过连续高度推进和后查 canonical hash，只是 posthoc trace 证据，不是 feed-time 预测/NET 证据。`eth_getProof` 父态与 ordinary prestate 是不同执行阶段；tx0 diff 只用于将可确认改变作为单独写集比较，不能把父态 proof 当作 tx0 后账户的完整状态。

建议外层命令形态（需 supervisor 提供 FD，以下不代表已执行）：

```sh
python3 -B tools/feed_arbos_probe/successor_probe.py --observer-control-fd 3
```

fake transport 测试覆盖顺序绑定、tx0-diff/ordinary-prestate overlap、零值账户不等于 absent、P4/root/observer guard、chain mismatch、无 head 推进、RPC allowlist与 bounds；运行这些测试不会建立 RPC 连接。采样器没有执行 tx replay、`traceCall`、`debug_traceBlockByHash`、签名或交易发送。
