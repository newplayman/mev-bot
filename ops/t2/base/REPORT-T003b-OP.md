[DONE] T-003b-OP R-007 收据闭环小样本：Blockscout PRO 补回一笔此前公共 RPC 403 的交易详情、7条日志、3笔WETH转账及费用字段。
机会证据：tx.from `0x97ce…5c1b` 收到 `851780831273` wei WETH；执行费 `21032254945` wei + L1 data fee `90287797127` wei = API报告费用 `111320052072` wei。
若将可赎回WETH按1:1 ETH计值，本交易 sender 的WETH奖励减掉交易总费为 `740460779201` wei（约 `0.000000740460779201` ETH-equivalent）；非native ETH直接收入。
限制：Blockscout internal-transactions 返回空页；没有内部 native 转账证据。结论只限此一笔，不能外推或归因全体事件。
下一步：若T003b继续分布分析，将该样本列为已核验的单笔sender净额样本，其他交易仍须逐笔补费用和转账；本轮0 RPC、0 Alchemy。

## R-007 receipt addendum

针对此前两笔 OP 公共 RPC `HTTPError_403` 的第一笔已知交易 `0xde00ae7d54892e97e29f03216257b41977a43cfee19377e815aacde7007993fa`，改由已授权 Blockscout PRO v2 只读接口检查。Blockscout 官方 OpenAPI 列出 `/transactions/{transaction_hash}`、`/logs`、`/token-transfers` 与 `/internal-transactions`；RpcPool 只提供固定 host `api.blockscout.com`、chain 10、严格 hash/resource allowlist 的最小客户端入口，Bearer key只在内存请求头，统一 ledger 每次一个 request/attempt。

4 次 PRO GET 均成功，调用顺序和 ID：

| 资源 | request_id | attempt_id | credits_remaining |
|---|---|---|---:|
| transaction | `72bb578b82f54a279c5209c47dff91c5` | `c95db02d062446f09fb63ecf05516aac` | 99340 |
| logs | `37470eaa6a6a4333bfa9b0c9e723f222` | `4609eeac5b204722b84ebcde62b0a22f` | 99310 |
| token-transfers | `379d09e25b184ea3bb7843e468046bd6` | `8c1564fb6cc542a2ae07693233ab5b44` | 99280 |
| internal-transactions | `2b06be1a11b74a6d9dc13842eec23e9f` | `113e9546a50147e29bad11cab7d73595` | 99240 |

交易状态 `ok`，区块 157940999，`tx.value=0`，`gas_used=207605`，`gas_price=101309 wei`，`fee.value=111320052072 wei`。执行费乘积 `gas_used × gas_price = 21032254945 wei`；L1 fee `90287797127 wei`；两项相加与Blockscout实际总fee相符。API报告 `l1_gas_used=2597`、`l1_gas_price=3948428094`。

Transfer数据与 logs 响应相互印证：WETH 从 VaultBooster 合约 `0xB233C584CfB92b8C2065e111af2A162ca9042Fd9` 转入执行合约 `0xe3d7…7821` `4268453580209742 wei`；执行合约向订单接收方 `0xF35f…9B55` 转出 `4267601799378469 wei`，向 tx sender `0x97ce…5c1b` 转出 `851780831273 wei`。后两项之和正好等于转入量。Blockscout `/internal-transactions` 返回0条，交易原生 `value=0`，因此本样本没有观察到直接 native ETH 收款；内部 ETH 路径不能由此一般化证明不存在。

严格的不同资产记账：sender获得 `0.000000851780831273 WETH`，支付 `0.000000111320052072 ETH` 总费用。只有按 WETH可1:1赎回ETH的价值假设折成同一单位，单笔费用后净额才是 `0.000000740460779201 ETH-equivalent`；这不是该tx收到的native ETH，也不是全链/协议净利润分布。此前事件 `amountOut−amountIn` 与这笔sender可观测转账净额是不同口径。

完整四份经客户端记账响应保存在外置 `/Volumes/My Passport/Local-Migrations/base-research-data/T-003b/OP-r007-receipt/`。本轮没有重试 RPC receipt、没有做额外公共 RPC 或Alchemy调用；4次PRO调用均记录在 canonical shared ledger `base_rpc_requests_20261008T1820.jsonl`。Blockscout credits_remaining序列下降120，但PRO账户共享且其他任务可能并发，不能把余额差分归因成本轮4次请求。

API定义：[Blockscout官方v2 Swagger](https://github.com/blockscout/blockscout-api-v2-swagger/blob/main/swagger.yaml)。客户端改动经离线测试 `test_blockscout_pro_transaction_resources_are_fixed_and_ledgered` 与 `test_blockscout_pro_transaction_rejects_unlisted_inputs`，结果2 passed。

[DONE] T-003b-OP / R009 免费地址级历史实测完成；一个活跃pair分页结束，净利仍证据不足。
机会证据：WETH/WETH pair 801日志/801tx，149140506–157940999；3笔tx.from同一EOA，仅样本不外推。
限制：两笔receipt实际HTTP403，统一账本begin/error已核；不能把事件差额当净利润，未做74pair全历史。
下一步：已有历史保留复用，优先补可用费用/资产流来源；暂无新增待批，Base402不付费。

三级交付e158e7c4（含da80c521）已核clean/diff并合并。二级抽核外置OP-r009/pair_weth_weth_pagination_checkpoint.json：801条、16续页成功、最终cursor null；统一新台账精确命中两receipt request IDs ec1852126b5244619ab583f2c8e52b58/c4773eeef7d94c8da238b0e3837f51d9及HTTPError_403。没有代码改动，无新增测试。

完整方法、覆盖范围、原始数据路径与请求证据见 [研究报告](../../../docs/base/T003B_OP_R009_CN.md)。三笔发送者0x97cefd7176c68d2156e2382bf3cc195e1fed5c1b，调用合约0xe3d7b0ce028d502a8af00637244296d29fec7821；topic身份不是tx.from。20次PRO地址日志请求、最终credits_remaining99360，不用请求次数代替credit数。没有Base PRO、Alchemy或交易请求。

二级补核：API未单列operator fee，internal空页不构成完整native trace独立对账；因此收益口径限于可见WETH奖励减API报告费用，保留完整费用/native资产流缺口。两个安全路由mock抽跑2 passed；dfafddbe已合并。
