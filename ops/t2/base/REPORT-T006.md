[BLOCKED] T-006 官方匿名订单GET已确认，首批真实采样等待统一RpcPool GET guard与root放行。
结论：Base支持公开UniswapX Dutch V3订单feed；匿名GET，无需API key，30秒采样满足官方4 RPS限制。
机会证据：接口返回开放订单最新最多50条，可观察独占字段、decay曲线及成交元数据；当前尚无本任务真实响应。
下一步：T-005开放固定host/path GET后先取1–5页验证，再按每30秒、≤800 GET采样至2026-10-09T01:00Z。
待批：暂无注册或付费需求；订单feed单页限制导致不可声称历史全量，采样缺失区间单独列示。

官方依据：Uniswap Filler FAQ说明 `GET https://api.uniswap.org/v2/orders` 开放订单poll无需key、4 RPS以上429并要求遇429停止/退避；Fillers Overview 将 Base 标为 chainId 8453、Dutch_V3，订单服务缓存且最多返回最近50单；OpenAPI明示 `/orders` 无分页，仅限最新一页。见 `docs/base/T006_UNISWAPX_SAMPLING_CN.md`。

代码与模拟测试通过后，T-005固定host/path GET adapter已并入本树，root放行首批采样。所有真实HTTP请求仅经 `RpcPool.from_env` 的该adapter，统一使用snapshot ledger `/Volumes/My Passport/Local-Migrations/base-research-data/shared/base_rpc_requests_20261008T1820.json`（由RpcPool派生events `.jsonl`），未使用已有坏段`.jsonl`。

首个匿名真实GET于 `2026-10-08T18:20:06Z` 成功，request `806e2abd73564203bec8a1643f0182da` / attempt `46615623ef024d5fb4b1a77579a8962f`，返回合法JSON `{"orders":[]}`（13 bytes）。本scope首样本为0个开放Dutch_V3订单；这只是单时点缓存响应，不能解释为无市场机会。原始响应按SHA去重保存在 `raw/e031acd7d2a0a13081112896146071e885399a95d98315a55efcd0d0e1817b10.json`，请求/响应meta保存在 `meta/polls.jsonl`；共享events ledger已有同request ID的begin/success。

有界采样后台已启动：PID `81174`（exec session `94881`），30秒间隔，截止 `2026-10-09T01:00:00Z`，最多800个GET（首个单次GET计入预算）、总数据100MB。运行配置记录 `meta/runs.jsonl`，进度记录 `meta/progress.jsonl`，订单响应变化与采样缺口写入 `meta/` 和 `gaps/`。启动后第二次查询响应仍为空且hash与前次相同，按重复缓存响应记录，不重复登记订单。此时累计2个GET、0个订单、0次失败、0个链上核验和0个Alchemy兜底。

数据目录已建立：`/Volumes/My Passport/Local-Migrations/base-research-data/T-006/{raw,meta,gaps}`；尚无真实数据。停止条件：截止2026-10-09T01:00Z、800 GET、100 MB、公共链核验100次、Alchemy兜底5次、HTTP403/429退避、连续3次失败停止。无cron和无限自愈。
