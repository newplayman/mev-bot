[NEED-APPROVAL] R-011 免费The Graph key已攒批；Base公共日志首阶未通，付费不批。
结论：OP免费Blockscout仍可用；Base四公共端点500块首阶本轮失败，最近30天未补齐。
待批：用户自行申请免费The Graph API key，以THEGRAPH_API_KEY提供；用于官方Base子图部署/索引头及交叉计数。
局限：官方代码有目标factory/router映射，线上发布、ABI兼容与完整覆盖尚未证；获key不保证解决净利/余额窗口。
下一步：不自行注册、不发新源查询；OP801详情与既有Morpho/UniswapX有界采样继续。


Blockscout 地址级分页的节省取决于实际日志数与页长，目前未知，不能承诺固定倍数。The Graph 免费 key 仅用于 PoolTogether 交叉计数，不作唯一完整性来源。两者均不自行注册。新任务新增越权/注册事项追加于此，早上集中交一级。

先前 Blockscout key 申请项已由 R-008 关闭；The Graph 尚未获key且本轮不申请、不调用，不阻塞现已授权来源。

OP 更正已经由 R-007 确认，不再列为待批；复测与公共池样本已经派发。

## [NEED-APPROVAL] The Graph 免费 API key（R-011）

- 请求：用户自行在[官方 Subgraph Studio](https://thegraph.com/studio/)创建免费API key，并以环境变量 `THEGRAPH_API_KEY` 提供；不要把key写进URL日志/报告，不由研究代理注册。
- 免费额度：官方文档称Free Plan每月100,000 queries；超额进入付费档，当前任务不授权付费。
- 用途：只验证/发现官方 `GenerationSoftware/pt-v5-subgraph` 的Base线上部署、索引头与当前PoolTogether TPDA pair/liquidation实体计数，作为RPC历史事件的交叉计数。
- 覆盖边界：仓库当前Base manifest声明factory `0x8557…74ea`、router `0xa9c9…c22c`、起始块14506826及PairCreated/SwappedExactAmountOut映射；尚未证明该版本已发布并索引完整，也未证明91个当前pair、旧factory或source可用余额覆盖。未获key前不发Graph查询；即使获key也不能当唯一完整来源或推出净利。
- 官方依据：[查询入门与额度](https://thegraph.com/docs/en/subgraphs/querying/introduction/)、[API key管理](https://thegraph.com/docs/en/subgraphs/providers/subgraph-studio/managing-api-keys/)、[PoolTogether Base manifest](https://github.com/GenerationSoftware/pt-v5-subgraph/blob/main/subgraph.base.yaml)。
