# G024AN PulseChain 逐 actor/token 原始现金流

本产物只覆盖 G024AB 已接受的 50 笔候选交易及其 receipt，不代表 1692 个全窗候选。
运行前调用 G024AI 离线验证器，逐一验证冻结 raw body、ledger SHA 与原 RPC result 对象绑定。
每笔交易原样调用公共 `cycle_closure.analyze(tx, receipt)`，保留其 unknown reason 与 evidence error。

输出位于外置数据盘 `gen/g024an/out/`：

- `actor_token_flows.csv`：每笔 tx、实际 from/to actor、emitter 候选 token 的逐 token Transfer 原整数 in/out/net。
- `tx_execution.csv`：原生 value 独立列；gasUsed × effectiveGasPrice 精确计算 fee wei 并归实际 from。
- `unknown_events.csv`：Transfer topic 形状错误、重复 logIndex 等显式 UNKNOWN 证据及 receipt RPC body SHA 定位。
- `summary.json`、`provenance_manifest.json`：范围限制与输入/输出 SHA256。

标准 Transfer 必须有恰好 3 个 32-byte topics、地址 indexed word 左侧 12-byte 零 padding、20-byte emitter 与恰好 32-byte data。
失败交易的 Transfer 不计成功 token flow；fee 仍按 receipt 字段记录。from/to 相同时只生成一个 actor，self-transfer 同时计入 in/out 后净额抵消。
token emitter 仅是候选地址，不表示 token/pool 身份；decimals、native symbol、L1USD、net 与 infrastructure 均 UNKNOWN。
不同 token 的原始整数不可相加作为 profit；G015 证据仍待齐。没有窗口重采、全窗 fee 外推或闭环规则改写。
