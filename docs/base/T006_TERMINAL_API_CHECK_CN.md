# [DONE] T-006 官方订单终态查询 Schema 核验

官方 OpenAPI 为 UniswapX `GET /orders` 列出单个 `orderHash` 与 `orderStatus` 过滤器，状态枚举包含 `filled`。
推荐 Base 单单查询：`GET https://api.uniswap.org/v2/orders?orderHash=<hash>&orderStatus=filled&chainId=8453&limit=1`；响应顶层为 `{orders:[...]}`。
OpenAPI 未声明认证方案，官方 README 将 V2 `GET /orders` 列为 Public 并说明 terminal statuses 使用独立索引；无 key 结论据此判断，未做 API 实测。
填单记录 schema 字段包含 `txHash`、`fillBlock`、`fillTimestamp`、`settledAmounts`；后台状态跟链轮询，可能落后实际链上事件。
本轮仅核官方 docs/schema，未发 API/链请求；实际终态 GET 与客户端改动等待 root 核验字段并放行。

## 精确 schema

OpenAPI server 是 `https://api.uniswap.org/v2`，路径 `GET /orders`。操作说明要求至少一个筛选条件，可用 `orderHash`、`orderHashes`、`chainId`、`orderStatus` 等；一个请求只取最多 50 项，按 `createdAt` 倒序，不提供该路径的分页/其他排序。适合对已知 hash 作有界 lookup 的 query：

`orderHash=0x<64 hex>&orderStatus=filled&chainId=8453&limit=1`

OpenAPI 的 `OrderStatus` enum 为 `open`、`expired`、`error`、`cancelled`、`filled`、`insufficient-funds`。200 schema 是 `GetOrdersResponse`，含 `orders` 数组；Dutch V3 entity 声明 `orderHash`、`orderStatus`、`chainId`、`txHash`、`fillBlock`、`fillTimestamp`、`settledAmounts`。填单交易 hash、区块、时间以及结算 input/output token 和 amounts 是可用于后续复核的字段；具体某个实体是否给出字段仍应以响应内容为准。空数组或无填单字段都不能单独证明订单链上从未成交。

## 公开访问判断与时效限制

官方 OpenAPI 的 server 是 api.uniswap.org/v2，`GET /orders` 没有声明 `security` / `securitySchemes`。官方服务仓库 README 将该 public path 映射到 `GET /orders`，说明 terminal statuses read their own index；该仓库称其对 filler 服务公开。官方 Filler FAQ 也明确 filler 用的 `GET /v2/orders` open feed 无需 API key，并区分另一个 `trade-api.gateway.uniswap.org/v1/orders` 状态接口需 API key。故本报告将 `/v2/orders` 的 hash + terminal status query 判断为公开无 key，但没有实际调用验证访问控制。

FAQ 中要求 key 的是独立 Trading API `/v1/orders`，不是此处 `/v2/orders`。同时，Uniswap service README 说明 order status 由后台状态机/链轮询更新，可能滞后链上实际成交；收到 API filled 记录后仍应以其 `txHash` 和 Base 链上 receipt/log 交叉验证成交者与时点。

## 官方来源

- [UniswapX 官方 OpenAPI / Swagger UI](https://api.uniswap.org/v2/uniswapx/docs)
- [Uniswap 官方 uniswapx-service swagger.json](https://github.com/Uniswap/uniswapx-service/blob/main/swagger.json)
- [Uniswap 官方 uniswapx-service README（GET 查询语义、Public path、状态索引与滞后说明）](https://github.com/Uniswap/uniswapx-service/blob/main/README.md)
- [Uniswap 官方 Filler FAQ（无 key 的 V2 open feed 与需 key 的 V1 Trading API 区分）](https://developers.uniswap.org/docs/liquidity/uniswapx/filling/faq)
