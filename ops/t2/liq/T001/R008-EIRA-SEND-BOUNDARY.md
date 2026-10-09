# R-008 EIRA 条件发送边界与离线原型

状态：评估与离线原型；没有公网请求、真实密钥、runtime 接入或生产放行。

## 条件语义

Eira 官方页将 `eth_sendRawTransactionConditional` 定义为 `[signedTxHex, options]`，支持 `timestampMin` / `timestampMax`；条件不满足时拒绝。EIP-7796也规定条件校验和拒绝。更精确的上游源码追踪见根树 `ops/t2/liq/T001/r008-independent-REVIEW.md`（SHA `4475cbdde…`）：geth@`260bc5dc` 的 RPC handler 不检查当前块时间，而是把条件传给 `SendConditionalTx`；Nitro@`ccc5c828` 将 options 入队，在候选块 `PreTxFilter` 按该候选 header.Time 检查。通用上游路径因此允许预先提交后尝试进入首个满足 S0 的候选块，但排序与及时包含没有保证。Eira/RH 实际部署是否沿用该路径仍 UNKNOWN，不能从上游源码外推现场行为。

R-007 原有本地时限仍先决：due 到 due+250ms 内、审批/manifest、源鲜度、STOP、expiry、clock、quote、nonce、预算检查都需通过；任一门失败要在 network opener 前零 I/O。S0 取固定已批准经济 intent 的纳秒值；窗口向内按秒量化：`timestampMin = ceil(S0_ns / 1e9)`，`timestampMax = floor(event_planmax_ns / 1e9)`。`planmax` 缺失、负值、早于 S0 或量化后 `min > max` 均关闭 EIRA route。**当前离线 builder 另要求 latest canonical head timestamp 已达到 min；这只是保守旁路约束，会必然错过首个 S0 候选块，不能支持“争首块”的主臂结论。**不承诺省 gas 或零费用。

## 请求与现有 C3 接口

- Eira 端点固定 `https://send-use2-az3.eiranodes.dev/`，POST 单个 JSON-RPC 对象；不 batch；body 上限 32 KiB。条件字段编码为 hex quantity 字符串（如 `0x64`）。凭据仅从 runtime 环境变量引用读取，放 `X-Api-Key` header，URL 不含 key。
- C3 现有入口/manifest 仅允许 `official_rpc` 与 `blockrazor`；`attempt_plan`、外部 Level-1 record SHA/ACK/expiry、route-specific operator、共享 journal、审批 executor 与固定 nonce/budget 共同约束派发。nonce 与 gas reservation 在发送前创建；opener 之后 timeout/transport/响应不确定均落 UNKNOWN，按 tx hash 对账，不重发，不释放 nonce / 资金 reservation。旧路线选择不可动态覆写。
- 本分支原型是独立 request builder，没有网络 opener，也未接入 C3 route schema；它仅可作保守条件旁路，不是 L1 主臂。最小后续改造提案：在**预先批准的 attempt due 点**复用所有现有本地 due+250ms、approval/event/manifest、clock/source、STOP/expiry、quote、nonce、budget 门，在请求 options 上附加 S0 `timestampMin` 及有界 `timestampMax`；不增加 latest-head wait。这样早于 S0 的请求可能在前一候选块被拒绝，也可能被候选排序管线持有后再检查，但绝不把此行为当可靠 hold。接线前须独立复核 route allowlist、approval/manifest schema、attempt_plan、shared journal、限速和响应分类。UNKNOWN、条件拒绝歧义及 `-32006` 均不得自动改 route / region 或重发；nonce/预算按现有 UNKNOWN 锁定与 hash 对账纪律处理。
- `-32006` 表示另一 Eira entry 已提交该交易，首个 entry 的结果仍待对账；不是 canonical receipt / failure，也不许可备用发送。只有 `-32003` 且 message 精确匹配 timestamp 条件才分类为 `CONDITIONAL_REJECT`；Eira 文档中 key blocked 也使用 `-32003`，单看 code 必须是 UNKNOWN。条件拒绝不记 canonical FAIL；任何无法确认“未提交”的错误（包括 `-32000` uncertain outcome、HTTP/transport timeout、未知 error）是 UNKNOWN 并锁住尝试、nonce 与资金预算，之后只查 hash/receipt。

## 路由和速率建议

本次不建议将 EIRA 列为 L1 跳变主臂。若未来实现上述 due 点附加条件的独立提案，EIRA az3 只能在用户批准且通过现场验证后作为候选；BlockRazor 与 official RPC 同样仅能按各自批准、独立 EOA/nonce 使用。失败、UNKNOWN、`-32006` 或条件拒绝均不自动改送另一 route，也不尝试 Eira 其他 region/entry。不能把 RTT 微差折算成成交概率或收益。

R-008 报告所列 Eira Ohio TCP 约 1.2–1.7ms、三臂 RTT 约 1–3ms 是一级输入，本任务没有测量。BlockRazor 和 official 的同口径、现场、分位 RTT 来源 UNKNOWN。Eira 页面明确：free key 2 tx/s sustained、5/1s burst、20/10s、20,000/day，按 API key 且每 entry；source IP 20 req/s，所有请求计入；429 的 `Retry-After` 文档样例为 1/5/3600 秒。有付费计划时不同上限。key/plan 类型未知，故禁止按付费限额配置。遵守更严的现有 C3/R-007全局节流，同时每 entry 不超过文档 free-key 上限。按父核要求，本原型不引 429 自动重试；只记录冷却并等待人工/下个调度周期。绝不以换 entry/region 绕限。R-007 测得的 10.00017s 全局最小间隔来自历史彩排账本，并非 Eira 实测速率。

现有 C3 `FileRateGate` 无 burst bucket，最小 0.5s 间隔；attempt plan 本身要求不同 due offset 至少相隔 1000ms，所以 100ms 多笔计划会在 runner 校验时拒绝，不应为 Eira 放宽。Free-key sustained 2/s 由 0.5s gate 满足；更严的 R-007全局历史节奏继续优先。每 event 一笔 EIRA 足以在速率上合规；这只验证 provider pacing，不证明收益/包含率，也不证明 C3 目前允许该 route。

## 需要现场批准后才能核实

- [NEED-APPROVAL] Ohio 机器的 Eira az3 认证请求链路、凭据引用、真实限额/429 与 Eira 返回的条件拒绝错误映射尚未实测；需用户批准并用获准且不在禁触 `~/rh` 内的凭据引用做现场认证与零发送验证。当前本任务无真实认证/send/key 读取权限。
- [NEED-APPROVAL] EIRA route 的 Level-1 route approval、固定入口 pin、route/schema 扩展、C2 证据、runtime owner/executor/nonce/budget 配置和外部 ACK 均缺；C3 production 继续 NOT_READY。

## 主要来源

- Eira 官方发送文档（methods、固定入口名、header、32KB/no-batch、30s 去重、限制与错误表）：https://eiranodes.dev/docs/send-http
- Ethereum ERC-7796（条件发送 API 与不满足时拒绝）：https://github.com/ethereum/ERCs/blob/master/ERCS/erc-7796.md
- OffchainLabs Nitro `Sequencer.PreTxFilter`：https://github.com/OffchainLabs/nitro/blob/master/execution/gethexec/sequencer.go
- OffchainLabs go-ethereum `ConditionalOptions.Check`：https://github.com/OffchainLabs/go-ethereum/blob/master/arbitrum_types/txoptions.go
- OffchainLabs go-ethereum conditional JSON-RPC handler：https://github.com/OffchainLabs/go-ethereum/blob/master/arbitrum/conditionaltx.go
