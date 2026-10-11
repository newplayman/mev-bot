# GA5 近期 Base 清算波核查

## 范围与证据

- 范围：官方 Morpho GraphQL，chain 8453，UTC `[2026-10-09T00:00:00Z, frozen_head]`；10/11 当日不完整。
- 独立采集结果、原始页、query variables、HTTP 状态、SHA 与分页证明保存在外置目录 `gen/ga5_recent_base_wave/`；旧 GA0 原件只读。
- 身份：`chain_id:lower(txHash):logIndex`；事件目录保留区间内所有事件。候选按真实事件身份关联，不按 token 名称排除。
- 毛额为 GraphQL 当次偿债数量 × 当次 USD 价 × `max(0,min(1.15,1/(0.3×LLTV+0.7))-1)`，Decimal 运算；不代表历史现金净利。

## 事件与波判据

- 按 UTC 日、小时、market、滚动 3 小时报告真实事件数、borrower/liquidator 数、查询时 gross、窗口 gross 贡献比例和逐笔 top，见 `recent_analysis.json`。
- 预声明波：滚动 3 小时至少 3 个独立事件、至少 2 个 borrower、至少 2 个 liquidator、查询时 gross 至少 10,000 USD。单笔大额不算多笔波。
- 10/09：3 笔、3 borrower、3 liquidator、gross $222,660.9202；10/10：3 笔、1 borrower、3 liquidator、$3.5043；10/11 截至 11:32:42Z：2 笔、2 borrower、1 liquidator、$0.3278。
- 八笔市场分布：RSS/USDC 2 笔；WETH/cbBTC 1 笔；WETH/USDC 两个 market 各 2、1 笔；stEUR/jEUR 2 笔。RSS/USDC 最大笔在 10/09 00:34:19Z，身份 `8453:0x2c8a9255602e2848236eb13a9bd2916bfa35b3a5c6c1c5e92b2ab6e275894e59:659`，gross $222,660.9080，borrower `0x76fa390951fA31185490378F46b6E9F05bA4bC3b`，liquidator `0x03Bdf75d11237C0560F48527F360640d9c7ddCAa`，market `0x1293c4e7708c2fd0239b093a9f43ef7792d66691c1216b106f6cfc270edb2f7b`。所有完整身份、地址、market ID 与原页 SHA 在事件目录。
- 判定 `NO_CONFIRMED_NEW_WAVE_IN_COVERED_SCOPE`：此窗口没有符合预声明条件的多笔波；该 RSS/USDC 单笔保留为大额异常候选，不触发新波历史状态 pilot。30 日整体分析的 7 个历史 episode 不属于 10/09–10/11 新增事件。

## 对账、回放与限制

- 可复算代理窗口 `[09-09 00:00Z,10-09 00:00Z)`：2,384 笔、旧页价 gross $572,673.3269。独立 30 日窗口 `[09-11 11:32:42Z,10-11 11:32:42Z]`：2,379 笔、重抓页价 gross $794,563.4551。一级提供的约 $571.9k / $794.5k 与此接近；10/08 原快照精确 UTC 边界未在 GA0 manifest 留存，故不强行相等。
- 身份分解：共同 2,371 笔；共同事件旧/新页价 $571,960.7545 / $571,898.7028，重估 -$62.0517；滚动进入 8 笔、当前页价 $222,664.7523；滚出 13 笔、旧页价 $712.5724。重构窗口差 $221,890.1282。进入 8 笔按日为 10/09 三笔、10/10 三笔、10/11 两笔；不是 8 笔都属于新波。
- 未确认新增波，pilot coverage 为 0/30 事件 × 0/3 δ；HF 分布 `NOT_RUN`，无状态调用或状态判定。历史可达净额、G015 三波通过条件仍 UNKNOWN。
- 本任务 RPC 0、CU 0；只读共享 key2 journal 累计预扣 201,477 CU / 800,000（含孤立 PRE 预扣），本任务没有新增预算记录。GraphQL 共 6 个 HTTP 请求（1 页 + 5 页），共享锁与 1 req/s 状态文件见外置 manifest。
- 外置结果 `locked_repull/task_summary.json`、`reconciliation.json`、`raw_audit.json` 与 SHA manifest 记录拆分、覆盖和复核；真实交易与现金流不在本研究范围。

二级首轮有界验收附注（T202）：12tests、28产物SHA、6原HTTP/2387原事件身份分页及Decimal毛额父复核通过；新8事件价格齐全，查询时已知毛额222664.7523USD。30d2379事件其中2个loanAsset.price缺失，794563.4551USD仅已定价事件毛额小计，完整毛额UNKNOWN；重估与窗口差额221890.1282同样仅已知部分，不能把缺价记0。NO_CONFIRMED限预声明多事件波规则，10/9 RSS单笔222660.9080USD大额候选仍保留。原状态helper仅合成fixture/未运行历史pilot，不验为通用历史回放代码；本线本轮只导入原件结论与中文文档，代码/tests留子分支。cash/net/可达份额及三波闸门UNKNOWN。父证据外置gen/ga5_recent_base_wave/parent-review1/evidence.json。
