# NE：HIP-4 BTC 日度二元市场成交量

- 快照终点：2026-10-11 09:43:20 UTC；窗口按此时点切成四个不重叠 7 日段。
- 主网 `/info` 实际返回 `outcomeMeta`：当前 BTC `Recurring` outcome=10997，`period:1d`、quoteToken=USDC、expiry=20261012-0600。
- outcome 侧 ID 按官方公式 `10*outcome+side` 编码；两侧 candle 请求均 HTTP 200。
- 当前 candle 只返回 2026-10-11 00:00–10-12 00:00 UTC 一根：两侧各 `v=10901`、`n=191`，close 分别 0.50699 / 0.49301；诊断性 `close × volume` 约 5,526.70 / 5,374.30 USDC。响应晚于冻结终点且 candle bucket 超过请求 `endTime`，故数值不进入冻结快照下界或周量。
- 不把 maker 与 taker 视角重复相加；没有完整历史 fills 或明确的二元双侧市场总量规则。
- 当前元数据只识别到 1 个 BTC 日度 outcome；没有已结算日市场 ID 全名单或历史归档覆盖证据。
- 官方文档把 `outcomeMeta` 标注为 testnet-only，但本次主网 endpoint 返回有效主网当前元数据；此冲突不能证明历史覆盖。
- USDC→USD 稳定报价来源未验证，美元成交量记 UNKNOWN；不以 USDC 数值冒充 USD。
- 四周窗口完整度均为 PARTIAL，美元成交量与下界均 UNKNOWN；不把缺失当 0。
- 判据变量：完整周 `<$3,000,000` 放弃；`≥$3,000,000` 候选；不完整周仅已证下界 `≥$3,000,000` 可列部分候选。
- 本次四窗机器判据均为 UNKNOWN；历史 `$1.2M/9月28日` 仅背景，不参与本次计算。
- 原始请求、响应、SHA-256 与逐窗状态见 `ops/t2/nevm/NE/RESULT.json`；原始缓存位于指定外置 data_dir。
- 来源：[Asset IDs](https://hyperliquid.gitbook.io/hyperliquid-docs/for-developers/api/asset-ids)、[Info endpoint](https://hyperliquid.gitbook.io/Hyperliquid-docs/for-developers/api/info-endpoint)、[Spot API（outcomeMeta 标注）](https://hyperliquid.gitbook.io/hyperliquid-docs/for-developers/api/info-endpoint/spot)。
