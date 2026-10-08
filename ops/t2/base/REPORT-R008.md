[DONE] R008 免费Blockscout PRO key已纳入RpcPool并实际启用；按R009仅OP免费覆盖，Base402不付费。
证据：OP factory74pairs已完整分页、单pair801tx；Morpho OP四页200logs/97tx未见Liquidate，仍有历史游标。
来源：OP历史日志/交易优先PRO，RPC公共池抽核、Alchemy最后兜底；Base T003b/T004继续公共池，不把key到位当Base可用。
下一步：有限历史采样已验收；两筆奖励减API费按WETH/ETH 1:1呈正差，仍需当前可达性/完整native流；Base采样继续。
待批：暂无；100000 credits/日、80%降速，密钥仅配置引用/请求头，不记录或打印。

## 实现与接口

主代码提交：`bb4f4995de44fcb9b60a52a26945d778e6c18c67`，`Add secure Blockscout PRO address logs support`。读取 `~/.config/mev-research/base_rpc.env` 的 `BLOCKSCOUT_PRO_API_KEY`；官方开发者门户文档推荐Bearer认证，key只加在Authorization header，不放URL。公开方法兼容既有分页客户端：

- `pool.get_blockscout_logs(chain, address, page, api="v2", return_meta=True)`
- `pool.get_blockscout_pro_address_logs(chain, address, page=None, return_meta=True)`

路径固定为 `https://api.blockscout.com/{8453|10}/api/v2/addresses/{address}/logs`。只允许官方cursor数字字段 `block_number`、`index`、`items_count`；返回的 `next_page_params`保留这些字段并过滤凭据字段，任何cursor都不会接收任意host/path。Metadata含body、provider、request/attempt ID，以及安全的credit remaining/used/limit/state；ledger没有URL、Authorization值或key。

共享provider rate alias为 `blockscout_pro`。Response `x-credits-remaining`按用户给定100,000/day额度计算，remaining ≤20,000时降到0.1 RPS；若余额头缺失，也将credit state记为unknown并降到0.1 RPS。此处不把CU等同credits，不臆测单页价格。

## 来源与真实探测

- [Blockscout官方地址日志API文档](https://docs.blockscout.com/api-reference/get-address-logs)展示地址logs endpoint与`next_page_params`分页cursor（示例字段 `block_number`、`index`、`items_count`）。
- [Blockscout Developer Portal说明](https://dev.blockscout.com/llms.txt)规定PRO API以Bearer token认证，并指向额度查询API。
- [Blockscout官方MCP仓库配置说明](https://github.com/blockscout/mcp-server/blob/main/.env.example)引用`x-credits-remaining`作为额度余额响应头；[官方PRO API Postman教程](https://www.blog.blockscout.com/blockscout-pro-api-postman/)概述免费档100K credits/day及endpoint依资源收费。当前未取得成功response header或官方logs endpoint单次价格，故本轮扣费保持unknown。

一次Base页面请求经RpcPool新统一账本发出，User-Agent固定。begin后在TLS阶段以`URLError_SSLEOFError`失败；没有HTTP status、response header或response body。key与`proapi_`标记均未出现在artifact/ledger。下一步由root决定是否在同一官方入口等待网络恢复后重新放行；本线没有对key/query形式尝试第二种认证，也没有继续采集请求。

后续覆盖状态以首段为准：下文TLS首探是当时故障快照，R009已由一级修复网络并证明OP免费200/Base402；不再以历史TLS失败阻塞OP或重新请求key。四笔最新transaction资源原始响应及实际ledger ID见REPORT-T003b-OP。

R008续采验收：fd6445c9与21e09dcb已核SHA/diff并合并。二级实际读factory summary（74unique/all topic match/uint64范围正确）、新sender的6笔完整token-transfer页（cursor null、只见WETH奖励转入）与Morpho第4页meta（50条、Liquidate0、有next cursor）；交易接口分页两项安全mock抽跑2 passed。T003b本轮7PRO（6成功/1HTTP500）、T004四PRO全成功，均无新增公共/Alchemy请求。最新Morpho余额观测98940，账户共享不归因本线；不把请求次数等同credits。
