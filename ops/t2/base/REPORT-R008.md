[BLOCKED] R008 Blockscout PRO 地址日志适配器已提交并通过关键mock；首次Base真实请求在TLS阶段SSLEOF，未取到页面或cursor。
真实attempt：Base地址 `0xf5ff76acf3a54fb8ffe75b31a4aff85e25ce48d9`，request_id `7bea25f4c0dc490eaecdebf01b90348d`，attempt_id `1b944fa8086a4cba873dae3b2c7c3438`，ledger error `URLError_SSLEOFError`。
凭据只由配置解析并通过Authorization Bearer发送，未写URL、ledger或artifact；本次失败不是HTTP认证状态，未改用query key重试。
验证：`test_blockscout_pro_key_auth_cursor_paging_and_metadata_are_safe`、`test_blockscout_pro_credit_remaining_at_80_percent_slows_shared_rate`，实跑 `2 passed, 29 deselected`。
额度：用户提供的免费额度为100,000 credits/day；真实response未返回余额头，当前余额、单次logs扣费与外部账户基线均unknown；未知时共享速率保守降至0.1 RPS。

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
