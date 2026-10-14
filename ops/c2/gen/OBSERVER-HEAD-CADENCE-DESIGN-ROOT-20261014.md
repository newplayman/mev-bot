# Observer head 节奏与全成本设计：二级修订审阅版（2026-10-14T20:29:10.982310+00:00）

结论：两轮 **PARTIAL / FULL_DEMAND_UNKNOWN / NOT_DEPLOYABLE**。配额算数可接受，完整吞吐/全成本仍未知；没有部署资格。新机209868停，U26D599177原样继续追块。

| 类别 | 每日请求配额（假设每请求20 CU） | CU/日 | USD/日 |
|---|---:|---:|---:|
| latest header每4s尝试 | 21600 | 432000 | 0.1296 |
| getLogs每2–20块批量 | 21600 | 432000 | 0.1296 |
| MC/仓位/Oracle | 44800 | 896000 | 0.2688 |
| 清算receipt异步 | 1000 | 20000 | 0.0060 |
| canonical header | 2000 | 40000 | 0.0120 |
| bootstrap/失败重试 | 4000 | 80000 | 0.0240 |
| 合计 | 95000 | 1900000 | 0.5700 |

这些是拟分配上限，不是实际需求/已实现子闸或全市场覆盖证明；所有物理发出尝试/batch内请求均先过原闸再计，永不减。日1.9M CU及$0.57/月$17/预存$10/余额<$2停、50%与80%告警不动。价格口径来自已存[官方CU文档](https://drpc.org/docs/pricing/compute-units)；未经核价的新方法不自动按20CU获准。

最大已知 canonical 场景：若43200块各独立核头，较配额多41200请求/824000 CU，合计136200请求/2.724M CU/$0.8172，超日帽$0.2472；不能把必需免费canonical/receipt假设为无限0CU。MC/价/Oracle/bootstrap/清算峰值/失败重复的实际全需求UNKNOWN。

原二轮“20-block追平”表其实是**全日按20块批getLogs**：2160请求与calls64240的替代日分配，不是补20个欠块的费用。真正初始20块额外请求至少为1次logs+H次head+C次状态/Oracle+K次canonical+R次清算receipt+B次bootstrap+F次失败；C/K/R/B/F尚未证明，因此启动全成本UNKNOWN。51块/100.01s和59 paid只是Gap E短片段，不作全日保证。

调度提案：head保留独立21.6k配额/优先通道，长call/MC不得占其执行线程；只在for内插time判断仍会被同步call卡住。采用独立reader或有界poll切片，锁内物理限速/timeout/暂停规则照旧；额度预留也需代码计数闸，非文档即实现。4s只是尝试节奏，链上header初龄、响应延迟叠加可超过6s，不能承诺恒定LIVE。HB至少每poll/追块切片写；头旧则更新HB并明确live_fresh=false。

三时间戳request_start/response_received/header.timestamp必须分开；head必须独立header取数，不能用getLogs最大块、空logs或刷新缓存为now。LIVE必要条件：已确认真head−cursor在[0,3]、读取与链上header年龄均在[0,6]、HB年龄[0,30]；所有数值拒bool/非finite/负值/未知。这些是拟定谓词，未实施的新闸不能宣称运行PASS。

canonical cache保留(block_number,block_hash)身份及已证祖先链；轮询跳过多个高度时不可直接将新parentHash与上次head比较。先补验证中间祖先或使受影响snapshot UNKNOWN，重组失效相应范围，不为省CU删除canonical核验。配额用尽→对应仓位/Oracle/canonical/receipt UNKNOWN、下游不发；日志cursor可推进不等于仓位具备执行资格。80%告警是否缩扫描要在后续实施明确排除记录，不能隐去241监控分母。

额外paid方法申请：latest/canonical `eth_getBlockByNumber` 与若采用paid fallback的 `eth_getTransactionReceipt` 均不在当前eth_call/eth_blockNumber/eth_getLogs准入。原一级12:41允许receipt仅给清算取，但计费核心具体方法扩容仍需审实现；此设计不擅放行或部署。

证据须分开：U26D原c32在长catchup内不读head/HB，20:22HB年龄954s；新机Gap E/source525444bd是在100s中仅3head/readage57.754s，属于不同实例。真实source525444bd write_heartbeat调用5样本均无header时间戳，age6.1/10仍legacy fresh=true，不能当新LIVE fresh；medium重放age6.1同结论。二轮calculator三翻转(MC+1/canonical43200/response新而header旧)原始+root复跑exit0接受；坏类型的拟谓词未验，不称完整fresh实现ACCEPT。

初始$10扣停机线$2仅$8可耗，满帽等价14.035天/14个完整日（不是当前余额）；30日$17.10、31日$17.67都超月17，已有消费再减少供能。开销到帽停轨是正确行为，不能承诺整月24/7。

实施建议位置（供一级审）：新机Gap E WT generator write_heartbeat~1520/prefetch~1614/catchup~1665/主head~1731；U26D原c32则1491–1503/1569/1583/1587。不能把两个行号版本混用。下一实施需补上述allowlist/预留调度/完整需求或明确缺口降级，且一级批准生产重启；本日不重新启动新机。

原件 DATA=/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112：observer-head-cadence-design-nm5lsvgy；observer-head-design-r2-high-2_yuulc0；root复跑observer-head-design-root-review-kx4q0en9/ROOT-REVIEW.json。两轮原报告/脚本/raw全部保留，无删除/自动清理/代码或生产变更。
