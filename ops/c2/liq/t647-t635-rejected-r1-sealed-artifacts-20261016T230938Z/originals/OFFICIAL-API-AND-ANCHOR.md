# 官方 API 与状态锚：支持事实和未知分列

本说明依据本任务实际读取的官方 HTTPS 文档和源文本。直接 HTTPS 读取 geth 官网两页发生 TLS EOF；失败详情仍在 `official/index.json`。随后 web 工具成功读取两页，原工具返回按 JSON 字符串保存在 `official/web-docs.json`。GitHub 两个指定页面及三个官方 raw 源文本均成功保存。`.go.txt` 是参考数据，不编译、不执行。每个原件的字节数和 SHA 均在官方索引。

| 依据 | 可审位置 | 已确定事实 |
|---|---|---|
| https://geth.ethereum.org/docs/developers/evm-tracing/custom-tracer | web-docs 中 Custom Javascript tracing、Step、Result、Fault、Enter & Exit | JS 表达式须返回具备 result/fault 的对象；enter/exit 成对。step error 非空时其他 log 字段不能读；log 对象复用，保留值须复制。 |
| https://geth.ethereum.org/docs/interacting-with-geth/rpc/ns-debug | web-docs 中 debug_traceCall | 可指定调用与 tracing 配置；文档不能替代当前服务端实现验证。 |
| https://github.com/ethereum/go-ethereum/blob/master/eth/tracers/api.go | `official/02.html`；`04.go.txt`:120–132、871–949 | TraceCall 的 hash 分支直接调用 blockByHash；未在此分支检查 RequireCanonical。无 TxIndex 时从选定块的 StateAtBlock 取状态。 |
| https://github.com/ethereum/go-ethereum/blob/master/rpc/types.go | `official/03.html`；`05.go.txt`:147–170 | BlockNumberOrHash JSON 结构包含 RequireCanonical，并在解析时保存；这是解析支持，不能推出 TraceCall 执行检查。 |
| https://raw.githubusercontent.com/ethereum/go-ethereum/master/eth/tracers/js/goja.go | `06.go.txt`:149–205、332–445、474–510、640–700、792–829、841–886、927–1000、1020–1038 | 当前官方实现的 step/fault、frame enter/exit、helpers、db.getState、contract.getAddress/getCaller/getInput、log.getDepth 和 memory/stack API。 |

GitHub 页面给出的 currentOid 为 `0b714d62c7a8c8d508bc29a346d47e7c5fa28670`。raw 文件由 master URL 单独取得，只把各自保存 SHA 当内容锚；没有把页面 OID 冒充三个 raw 文件的不可变 commit 校验。

第四条请求明确选择 `{"blockHash":"0x1e72fa084f8b131116dff7cdaf05f7cc539f90d4a1c74bf1590c6f3bec99e895"}`，不发送 requireCanonical。第五条仍读取原 N=90211074 的头并比对 number/hash。这个方案待 T1 和非作者独审裁决。第五条核对只能说明该次读头时的 N/hash 一致，不能构成整个调用区间原子 canonical 证明，也不能证明节点已经实施 requireCanonical。

按所读官方 master：没有 TxIndex 和 overrides 时，debug_traceCall 使用选定 N 执行后的状态及 N 的块上下文。它不是 N-1 状态，也不采用 eth_simulateV1 的 parent 语义。原请求本来就是按 N 进行 debug_traceCall；本方案仅改成同一原件给定的 hash 对象，交易字典和内层 JSON 字节完全保留。健康 latest 仅用于原有高度/时效检查，不作为 trace 状态锚。第 4 条失败即停，不改 latest、块号、gas、fee、minProfit 或 fallback。

未知保持未知：RH 节点的 fork/version、JS/Goja 功能、hash 对象支持、历史状态可用性、实际 opcode/frame 回调顺序与配置支持均未探测。本机只有 Node v22.13.1，没有本地 Geth。Node 测试执行实际 tracer 本体，但 EVM、db 和 frame 来自官方 API 形状 shim；不能当成 Geth 集成测试或 RH 支持证明。SLOAD/KECCAK 的测试结果由 shim 的下一步栈提供，未虚称完整 EVM 执行。

代码以 log.contract.getAddress 为 storage context；DELEGATECALL/CALLCODE 继承父 storage，frame target 单独记入 codeTarget。codeTarget 表示 frame 目标，并未解析 EIP-7702 等额外代码来源，所以 codeResolution 固定 UNKNOWN。任何 slot、64B preimage 与余额的语义关系、零化、余额槽位置、税率和生产资格均不推导。未知 slot 不会因 db 返回零就升级为余额槽或零税。
