# G024AY 区块锚点与调用对齐

离线冻结 G027 `eth_getBlockByNumber` 响应；仅接纳唯一 pre/post、请求意图一致、SHA 匹配、HTTP 成功且 JSON-RPC 无 error 的响应。

处理分两阶段：先完整验证区块响应并隔离同 number 不同 hash，再用冻结锚点对齐 `eth_call`，不依赖 ledger 顺序。

调用仅按原请求显式 number（含 EIP-1898 `blockNumber`）或有效 EIP-1898 `blockHash` 对齐。number 标为 `NUMBER_ONLY`；hash 标为 `HASH_EXPLICIT`，仅表示请求指向所观测 hash，不保证 canonicality。

响应与请求 id 只有 ledger 独立字段和响应 `/id` 一致时才报告匹配；否则 `UNKNOWN`。ledger 配对键本身不是 request id。

`latest`、`pending` 等标签不推断历史区块。区块 timestamp 保留原字段；hex 转 epoch seconds 仅为 schema 候选，collector 时间不替代它。

默认最多读取 600 个输入（ledger 文件和每个 raw 文件各计一次），可用 `--max-inputs` 调整；预算不足的 raw 不会读取或 hash。

输入只限 G027 ledger 与其引用 raw；AW/AX、parent-review2、main-replay 不是 raw。输出含锚点、对齐 JSON/CSV、排除项、SHA manifest 和计数 stdout。

分母按实际 PENDING 行报告：总 request attempts 与 method 计数分开。请求块号一致不证明同一交易或瞬间顺序；不推导报价、汇率、资产单位、偏离、净值、G015 或持续性。

父第二最终有界接受：source12/main15tests、ledger+151rawSHA、4数据产物复跑一致、12原锚点与132请求深比。父小修canonical保证=false、无匹配hash不得对齐、已知requestid/HTTP冲突排除。stdout含输出路径，manifest含stdoutSHA，跨路径不逐字节相等；经济/G015 UNKNOWN。共享raw跨请求的排除尚未验证，不扩大接受范围。
