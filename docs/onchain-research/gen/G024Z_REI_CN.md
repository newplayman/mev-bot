# G024Z REI Network

- 原窗口：未建立；不以 blocktime/高度差推定。latest block 41876948、timestamp 1791678590（UTC 2026-10-11 00:29:43 观测）；chainId 实测 47805。
- 边界查询：历史高度 20938474 返回 JSON-RPC `result:null`；续试近期高度请求超时，故真实窗口起点 UNKNOWN，未扫描 logs。
- 端点：免费官方文档端点 `https://rpc.rei.network`；HTTP 200 chainId/latest 原始响应已保存；历史可读性受限只代表本端点当时行为。
- 累计账本：5 个唯一请求、10 条 pre/post 事件；包含首次探测和续试，无 429；原始缺失/超时记录不视为空数据。
- 原生 symbol/decimals：REI/18 来自官方网络配置，RPC 本轮未完成身份复核。
- Swap 候选、receipt、闭环、route、profit、费用、infra、bot count：UNKNOWN；无合格窗口/候选，不追 full blocks；G015 未定档。
- freshness 的 latest lag 在首次观测不超过 1 小时；时钟同步与窗口覆盖仍 UNKNOWN。
- 审计数据：`/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/g024z/ledger/rei.jsonl`、`rei/raw/`；stdout `actualstdout.json` 与 `actualstdout-recovery.json`。
- 官方网络配置：<https://docs.rei.network/rei-network/welcome-to-rei-network>。
