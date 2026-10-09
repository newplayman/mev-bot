# N011 六链成交量爆发代理与公开报价（限定验收）

来源三级提交d1cf6d81342341ca3a16bd9fa7a5c12baf40af18，工作树干净。六链原始JSON/gzip SHA及链身份独立核对，直接从totalDataChart复算90个完整UTC日（2026-07-11..2026-10-08），无缺日/重复；中位与p90用线性插值。summary端点不接受链slug，执行器按响应改用overview/dexs；每链原始缓存及URL见N011/T2_ACCEPTED_RESULT.json。该指标是DEX量代理，不是套利净利倍率。

| 链 | 中位日USD | p90日USD | 峰值日USD | 峰值/中位 | p90/中位 | 付费API起步USD/月 | 覆盖比 | 三档初判 |
|---|---|---|---|---|---|---|---|---|
| SOL | 1981793559.82 | 3045124982.27 | 3776897028.70 | 1.9058 | 1.5366 | 49（订阅范围） | UNKNOWN | 待N012，未终裁 |
| SUI | 31752976.50 | 70197860.90 | 130720322.00 | 4.1168 | 2.2107 | 49（订阅范围） | UNKNOWN | 低成本待命 |
| XRPL | 4557405.00 | 11519256.60 | 39829083.00 | 8.7394 | 2.5276 | 49（订阅范围） | UNKNOWN | 低成本待命 |
| STRK | 4574464.00 | 12565329.80 | 41222262.00 | 9.0114 | 2.7468 | 49（订阅范围） | UNKNOWN | 低成本待命 |
| XLM | 1247839.50 | 4370602.90 | 8696607.00 | 6.9693 | 3.5025 | 49（订阅范围） | UNKNOWN | 低成本待命 |
| SEI | 7130339.27 | 12464174.85 | 21170505.00 | 2.9691 | 1.7480 | 49（订阅范围） | UNKNOWN | 低成本待命 |

报价已对公开网页及执行器缓存，不能照收原交付：

- [Helius定价](https://www.helius.dev/pricing)：Free 1M credits/月、10RPS、standard WSS；Developer49美元/月、10M credits/月、50RPS。原1M/天、100M Developer错误，撤回。credits与stream字节计费需按方法核对，不能拿瞬时10RPS推断整月可10RPS。
- [QuickNode定价](https://www.quicknode.com/pricing)：Free trial为一个月10M credits、15RPS，不能作为长期免费档。Build月付49美元/月，页面年付折算34美元/月，80M credits、10 endpoints、50RPS；额外credits和gRPC/addons另计。[链清单](https://www.quicknode.com/chains)列六链；仍须核对各链具体服务面及额外选项，不声称每条WS都包含。
- [Chainstack定价](https://chainstack.com/pricing/)：Developer免费3M request units/月、25RPS、1node及WebSockets；Growth月49美元、20M units、250RPS、10nodes。此为提供商通用报价，未据本页确认六链全部支持，不按六链免费覆盖估算。
- [Blast页面](https://blastapi.io/pricing)实际为Service Deprecation Notice，原12M免费/月与50美元报价不接受。Shinami/Infura原额度未缓存验真，未接受。SUI官方10–20RPS、SEI官方15–30RPS、Soroban约10RPS亦无已核实出处。

免费档长尾判断按N011允许的桌面估法：已有本地机器，一个窄事件流或0.1RPS选择性轮询（每30天259200请求）+每日200次只读查询（6000/月），合计265200请求/月。这是低占空比观察/准备负载，不是完整状态套利执行预算；stream消息/字节、每方法credit权重、回补、模拟吞吐与竞胜率未知。免费额度需逐项匹配，不声称免费长期SLA或总执行成本0。没有注册/启用任何key/服务。

API月49美元的订阅保本额=49/30=1.633333美元/天，只覆盖该订阅；若一个共享账户确能容纳6链所需endpoint及总quota，则49/6/30=0.272222美元/天/链是条件均摊，不是已发生费用。不需要假定买6份，也不能假定一个计划包办所有feed/本地机器。原0.05/0.10美元/天电费为无据估计，撤回。

我方可达净利仍UNKNOWN，故净覆盖比仍UNKNOWN；不能把API0费用当总执行分母，也不能把候选上界当可达收益。STRK按N012一级明确“低成本待命、先不再投入”。SUI/XRPL/XLM/SEI在已有机器、公开低频观察可维持的条件下提出低成本待命桌面初判，代理峰值/中位分别4.1168/8.7394/6.9693/2.9691；具体执行可行性及高倍率阈值未由一级指定，交一级裁决。SOL峰/中位1.9058，分类等待N012严格普查，不靠绝对量宣称垄断或推进。

证据：ops/t2/nevm/N011/T2-VOLUME-VERIFY.log（六链实际复算exit0）、T2-PRICE-CACHE-VERIFY.log（价格缓存SHA及异常HTTP）、T2_ACCEPTED_RESULT.json。原RESULT与DELIVERY保留为提案，不等于全内容验收。
