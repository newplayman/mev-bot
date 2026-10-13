[DONE] 408诊断有界接受：源码和二级mock已证异常会跳过成功行正式保存；实际失败payload、是否已有成功行UNKNOWN，不能称现场根因全确认。

- medium16949/guard17116退出；WT ad164e38无修改。四源blob全部与报告一致（watch400c5654/multicallc2f192e6/route1e86a1a6/pricer4cef3554），SHA记录在DATA/parent-review/counterchecks.json。
- 实际生产17:50:48第三轮：408、23RPC/103.4s、297仓、batch_calls4/groups7/coverage0。报告“第23次请求导致某150calls包408”和“四次全部是state成功”未有raw/driver，不能从总数推断；stats.batch_calls是state+quote合计。
- 已证代码：watchlist_precompute.py:799-802非budget GateTrip408抛出；run_loop异常分支coverage硬写0且在save_watchlist_cache之前返回；route_quote_producer.py:186将408视同其它4xx不可重试。state checkpoint可有，但不证明成功quote持久化。
- 二级真实precompute入口纯mock：state4calls、batch已有1成功tmp行再返回408stop_reason；函数抛GateTrip、不返回row给正式cache，checkpoint存在。Path.unlink替换no-op确保不删除；纯mock无外联，输出partial_row_before_408留证。不能把这个fixture当现场已丢1行。
- 二级实际encoder150x68：calldata38468/http77074bytes，仅synthetic；worker无估算driver和原始payload，所列23请求序列/精确每包字节、mock exit3只能归档作未复核自报，不当raw实测。
- 下一独立实现任务 S0-WATCH-408-PROGRESS-FIX medium31554/guard31819 PPID1，deadline19:00Z；只研究3源码/纯mock，成功partial持久+真实HB、timeout有界处理、50subcalls及HTTP<=20KiB，保持120/2400/450/429600s与S1冻结不变；禁止tmp删除。
- 部署授权来自本会话一级16:12Z S0预授权，验完具体S0候选再按start_pipeline规程；本轮未部署。无需沿用三级报告所称额外Tier1审批推断；observer兼容仍不在S0授权，需具体patch后报一级。
