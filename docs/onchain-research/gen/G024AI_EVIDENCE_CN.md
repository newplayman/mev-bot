# G024AI：PulseChain 已接受 Swap 样本证据

## 已核验事实

- 仅重放 G024AB 冻结数据；没有新窗口、HTTP/RPC、CLI 网络调用或链上操作。
- 冻结窗 3,590 秒；本轮原始请求 175，累计请求 0→175；ledger 记录 175/175 body SHA 一致。
- 从原始 response body 按运行时 topic 与 V2/V3 标准 shape 重算出 6,805 条 Swap（V2 6,692、V3 113）。
- 候选定义为同 tx 至少 2 条 shape-valid Swap；全窗候选分母 1,692，emitter 候选数 1,673。
- 样本分母独立为 50 个 tx 与 50 个 receipt；每个复制 JSON 对象均与对应原始 RPC response 的 `result` 深相等。
- 50 笔 receipt 与 175 个 getLogs body 按 address、topics、data、transactionHash、blockNumber、logIndex 完整多重集匹配：166/166；双向差异为 0。
- 更改复制 receipt 的 data/from/to、tx 的 value、原始 body 字节、移除 body 或破坏 tx join 均会拒绝；没有把缺证据填为 0。
- 同块候选峰值 33 笔，共 343 个候选区块；按可得区块时间的 10 分钟候选数为 28、35、5、43、30、14。
- 可映射时间的候选为 155/1,692；其余 1,537 时间 UNKNOWN。50 笔样本中 41 个 from signer，top1=12%、HHI=0.036；不外推到全窗。
- 逐输入与分析 CSV 输出 SHA、实际 CLI stdout、pytest stdout 位于外置 `repair-offline/`；分析文件位于 `repair-offline/out/`。

## 未知与边界

- endpoint coverage/completeness、emitter 的合约/池身份、bot 数、route、闭环、净现金流与基础设施成本均 UNKNOWN。
- topic 与 shape 只识别事件结构，不证明部署、协议归属或 bot 身份；G015 证据未齐，不评级。
- 可支持候选及证据缺口排序；不能证明协议归属、闭环或净利。
