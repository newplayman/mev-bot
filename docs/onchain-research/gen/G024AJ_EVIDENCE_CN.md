# G024AJ：三链事件序列证据

- 范围：Conflux eSpace、Immutable zkEVM、Morph；离线读取冻结候选与 RPC 响应，无网络请求。
- 分母逐链固定并核验：Conflux 39、Immutable 11、Morph 5，合计 55；任何缺项/重复或错误分母均拒绝。
- Conflux 每笔复制 receipt 与原 `eth_getTransactionReceipt.result` 深比较；复制 tx 与原 `eth_getTransactionByHash.result` 深比较，按 transactionHash 连接。
- Immutable/Morph 直接使用原 receipt body `result`；每个 body SHA 必须匹配原请求账本。原 tx 有可核验 hash join 时关联，否则 `UNKNOWN`。
- `getLogs` 只可证明候选事件出现，不作为 receipt/tx 身份依据；缺 body 或无 hash join 时拒绝，不静默略过。
- 日志按各自 receipt 的真实 `logIndex` 排序，只在单交易内观察，不跨 tx 拼路线。
- Swap topic/形状仅作事件筛选；Transfer 的 indexed from/to 与 actor 切换仅为观察，不证明资产方向或参与者身份。
- pool、token metadata、协议、bot、经济闭环、全费与净利均为 `UNKNOWN`；G015 证据待齐。
- 冻结原输入未改；修复输出、逐输入/输出 SHA、实际 stdout 与 pytest 输出位于外置 `gen/g024aj/repair-offline/`。
