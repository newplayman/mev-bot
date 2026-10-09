# N010 成本、可达性与爆发期权：限定验收

来源执行器提交16869822b6ec0bb549c65d25e20b4edf54d9c4f8；二级仅接受六次公共只读查询及原始gzip/解压正文SHA复核。原提案误把数据接口费0当必需执行月成本0，已在 T2_ACCEPTED_RESULT.json 更正；原RESULT.json保留追溯，不作验收结论。

| 链 | 实际查询结果 | 延迟ms | 当前查询API边际费 | 必需执行月成本 | 可达日净利 | 覆盖比 | FOMO倍率 | 分类 |
|---|---|---|---|---|---|---|---|---|
| SOL | HTTP200，getHealth=ok | 881.32 | 本次公开免鉴权API为0 | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | 待证，未三档终裁 |
| SUI | HTTP200，serviceConfig返回节点/超时约束 | 775.79 | 本次公开免鉴权API为0 | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | 待证，未三档终裁 |
| XRPL | HTTP200，server_info complete_ledgers=32570-107546030 | 885.75 | 本次公开免鉴权API为0 | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | 待证，未三档终裁 |
| STRK | HTTP200，chainId=SN_MAIN | 656.26 | 本次公开免鉴权API为0 | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | 待证，未三档终裁 |
| XLM | HTTP200，fee_stats ledger64858190 | 1412.63 | 本次公开免鉴权API为0 | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | 待证，未三档终裁 |
| SEI | HTTP200，eth_chainId=0x531 | 861.44 | 本次公开免鉴权API为0 | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | 待证，未三档终裁 |

单次免鉴权查询成功不证明长期SLA、完整历史吞吐、总机器/运维费用或免费档捕获交易机会。执行设施分母UNKNOWN，覆盖比UNKNOWN，不是DEGENERATE_DIV_ZERO。免费测量保留，不因此声称低成本待命终裁。

SUI实测maxQueryDepth20/maxQueryNodes300/maxOutputNodes1000000/queryTimeoutMs40000；不等于RPS限制。STRK的2.1秒间隔是本地采集节流，不是官方限额。SOL旧响应头6/10秒不由本次getHealth验证。各端点数字限额只接受实际文档/响应字段，不推断。

原提案引用SOL611/净128.72、STRK48/失败131、XRPL严格0为已验证总体，均超出二级当前验收；以N003限定证据为准。不能推断专用TPU/Jito/feed一定必需，或SEI存在已证微秒竞争。补证可用只读历史费用、排序、竞争与套餐资料；本线不以真钱实单补证。

30–90天真实套利收益日序列仍缺，六链FOMO全部UNKNOWN，不能用DEX量代替。下一步需要我方可达机会归因及所需设施价证；无此证据不发布推进/待命/放弃。

缓存位于外置盘 nevm/n010_access_20261009T201007Z；每链URL/UTC/bodySHA/gzipSHA见 ops/t2/nevm/N010/T2_ACCEPTED_RESULT.json，实际复核输出 T2-PROBE-VERIFY.log。官方文档入口：[SOL公共集群](https://solana.com/docs/references/clusters)、[SUI GraphQL](https://docs.sui.io/develop/accessing-data/graphql/graphql-rpc)；当前验收以缓存实际响应为依据。
