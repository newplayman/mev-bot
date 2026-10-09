[DONE] R-016 / T-004 Morpho 官方 API 首版，2026-10-09T00:30Z
Base 90 天官方页集3,224事件/1,841交易，30天2,384/1,249；10笔交易12事件链上抽核全符。
90天偿还额现价重估<$100有1,787条；30天清算者event top5占43.54%，存在实际小额清算活动。
严格历史净利、跨线延迟仍unknown，不能证明零本金可达利润；OP当前无足够清算机会证据，停止追采。
判定：Morpho证据不足，保留Base小额上市市场为有限补证候选，不进入正式shadow；延迟留二版。

按R016已用免费官方GraphQL替代Base历史块扫描，并在06:00Z前交首版。只读查询通过RpcPool统一台账；未新扫历史RPC、未启动常驻采样。PoolTogether按R015近期证伪继续停止投入。

冻结窗口为2026-07-11T00:18:22Z–2026-10-09T00:18:22Z，30天从2026-09-09T00:18:22Z开始。17页均countTotal=3224；实际返回96条的首请求随后skip96，以真实返回count推进，最终3224个唯一(txHash,logIndex)，无冲突/缺核心字段。包含未上市市场。API分页按其总数收口，索引滞后、相同timestamp排序和源外记录未独立证明，不能称链上绝对全量。

| 口径 | 90天 | 30天 |
|---|---:|---:|
| 清算事件 / 独立交易 | 3,224 / 1,841 | 2,384 / 1,249 |
| 市场 / 清算者地址 | 78 / 220 | 47 / 114 |
| 清算者事件Top1 / Top3 / Top5 | 13.37% / 26.09% / 35.27% | 18.08% / 33.18% / 43.54% |
| 多事件交易 / 全部交易 | 376 / 1,841 | 282 / 1,249 |
| market.listed / 未上市事件 | 2,793 / 431 | 2,066 / 318 |

集中度按事件计数，不能当交易执行者或获利归属份额；单交易最多30事件，gas不重复分摊到每个借款人。集中度下降也不能单独证明竞争松或我方能抢到。

官方价快照覆盖78/78活跃市场，156个资产侧143有价/13null；价格自己的时间戳为2026-10-08T20:50:29Z–2026-10-09T00:18:59Z。以下是历史token数量乘不同更新时间现价的重估，偿还额repaid不是整仓债务；毛差为抵押品重估减偿还额重估，没有历史兑换、滑点、变现与利润归属证据。

| 偿还额现价重估桶 | 90天事件 | 30天事件 | 严格净利 / 跨线延迟 |
|---|---:|---:|---|
| <$100 | 1,787 | 1,314 | unknown / unknown |
| $100–1k | 844 | 623 | unknown / unknown |
| $1k–10k | 432 | 333 | unknown / unknown |
| ≥$10k | 155 | 112 | unknown / unknown |
| 无偿还资产价格 | 6 | 2 | unknown / unknown |

90天毛差可估2,938条，中位$12.93/P90$584.68，286unknown；30天可估2,108条，中位$12.84/P90$543.28，276unknown。90天上市2,793行现价毛差中位$15.59/P90$614.41；未上市431行仅145行有完整价，其中位$0.000764/P90$3.83，剩286未知。均为重估代理，不作为历史净利分布或日收益。全部数据集同资产地址事件4条，原始seized−repaid均正，也不证明成本后可变现利润。

10笔链上样本固定按四个自然月时间分层加R015两笔复用，非概率代表样本。12条事件的block/market/borrower/liquidator及repaid/seized/shares/badDebt原始整数均匹配，8笔新receipt由公共池成功读取，Alchemy0。10张receipt都有L2 gasUsed×effectiveGasPrice与L1 fee，费用每tx加一次；现价费用尺度中位约$0.088。9笔具有完整估价的tx聚合毛差减实际fee的现价代理中位$3.25，另一笔缺价保持unknown；没有据此证明callback成本、零本金执行或真实净收益。

本轮API交易字段与价快照没有历史健康度序列，未以交易timestamp当跨线时间。R015已有两个相邻块观察仅说明抽样仓位在局部前态健康或不健康、随后成交；不合成总体延迟中位数。按R016允许留二版：若一级继续此对象，限定上市、小额、有真实成本证据的候选补跨线及可执行净利，先不扩大采集或部署。当前不能判Morpho整体证伪，也不能放行影子或实盘。

OP的两次规模查询返回18个市场，17个非空USD状态值和为borrow约$2.73m/supply约$3.27m，但状态跨3月至10月，不是同一时点TVL。R015冻结30天地址来源16,217唯一日志键无Liquidate，来源indexed head未证。因此采用“当前无足够清算市场证据，停止追采”，不声称OP没有Morpho市场或全网零清算。

资源冻结：官方API共28unique POST begin=28success（9 discovery/smoke、17正式页、2价格查询），0error/pending，.2RPS，无key/付费。首begin00:14:45.494053Z，价格末success00:23:34.961070Z；正式raw2,790,940bytes，价格raw32,843bytes，9次发现raw47,724bytes。链上抽核共享窗口00:24:21–00:24:56Z另20unique begin=18success/2endpoint error、0pending，含真实head/chainId/health/receipt；终态样本失败0，公共Tenderly接续成功，Alchemy0。28API与20抽核窗口不和R015598累计相加，也不伪称20全由一个脚本独占。所有任务已收口，不追加网络请求；没有新待批、费用或服务动作。

验收：API原提交63cd29f3/9c8e441d、CENSUS ac033476、AUDIT074352、PRICE46f704ac、VERIFY/SUMMARY5a1ba171已审读关键diff并合入research/base-line；三级工作树均报告clean。二级实际复跑分页两项测试2 passed in0.02s，另抽新receipt 7f9c6b… block48893274/log281九字段全部PASS；此前adapter两项测试2passed。元数据40ledger行与20begin区别已纠正，缺fee不默认0。

证据入口：[API](REPORT-T004-R016-API.md)、[分页](REPORT-T004-R016-CENSUS.md)、[离线审计](REPORT-T004-R016-AUDIT.md)、[价格快照](REPORT-T004-R016-PRICE.md)、[10笔核验](REPORT-T004-R016-VERIFY.md)、[规模与收益代理](REPORT-T004-R016-SUMMARY.md)。外置原文在`/Volumes/My Passport/Local-Migrations/base-research-data/T-004/R016/`。coverage_summary SHA256 `58e9960bba61433c9cf83bd3dabdec7580e6b56349a00f8763b1d08b9a78a1db`；analysis SHA256 `3f79257e70f1b05c0e4756e9e8ae17e3c9171a2a5ef0d111ed52c88e5b5695e2`；verification_run SHA256 `eae2a87c3e099d6b5e0265d3f99cbe6ad597538f3eebfd52b7c732c05cef430b`，二级实际文件hash核对。

官方字段/价格时间语义：[Morpho API](https://docs.morpho.org/developers/api/morpho/)、[官方清算数据查询](https://docs.morpho.org/developers/borrow/tutorials/get-data/)。未知项按未知，不以当前spot冒充成交时价格。
