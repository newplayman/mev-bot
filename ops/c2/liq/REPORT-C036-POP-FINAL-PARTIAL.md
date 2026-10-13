[ESCALATE] C036-POP部分验收：真实流水线/小基准通过，全量因新鲜度暂停；并入R-046，经济频率与完整23人口仍UNKNOWN。

- 截止14:00Z未完成；15:02:42Z只读SQLite复核938056唯一hash队列、875已验证、937181待处理，作业PID均不在。退出0对应PAUSED_STALE_HEAD，不是完成；截止后未擅自续跑。原1,186,722候选行是重复输入，15,680窗口不是经济事件。
- 源码worktree wt-liq-c036-pop-script-20261013，真实pipeline 6f46d485、SHA6b9c4a1b2bd11981af187c8be43d383b88856744e10382ef96cbde2a645d3ec5，c2此前26PASS；首版3107空主入口驳回。续跑wrapper675d617e只恢复checkpoint、不重读全部receipt；接线接受，未并入生产。
- AMD自有作业nice19（低于nice10优先级）、ulimit≤4GiB、oom_score_adj1000，顺序≤1trace/s、新鲜度每25笔检查、截止14Z；源流式/SQLite去重续跑，观察RSS31.5–60.8MB。新鲜度不足即暂停；算力来源一级07:55/PROTOCOL§5，不是用户资金授权。
- 875独立tx分类：107工具标记闭环且已知稳定币金额；29闭环金额UNKNOWN；3日志异常UNKNOWN；350库存/单向兑换排除、39native流出排除、347零盈余排除。未知32单列，待处理937181单列，不能视为无套利或判零。
- 已知稳定币毛额分层（单tx、USDG等稳定币按$1假设、gas未扣）：<100有38；100–500有6；500–5000有55；≥5000有8；合计107，名义毛额117486.666114。不是净利润/经济窗口次数/收益下界，优先队列样本有选择偏差，不外推人口均值或年期望。
- 12,324原UNKNOWN窗口未完成整体tx/native闭环覆盖，不用107个tx替代窗口。每金额层经济频率/持续≥5min/我方q仍UNKNOWN；候选窗口集合内未收紧的合格窗口逻辑范围[0,15680]仅有限集合的界，不把未知窗口填0，不作为全链事件数/月期望。窗口次数区间需完整覆盖与去重后才能收紧。
- 10/12基准逐hash复核：宽块86709912–86751793为43候选，工具闭环26、库存16、native流出1，USDG毛額34437.439223；核心块86729116–86745520为28候选/21闭环/7库存；精确两个目标池为27候选/21闭环/6库存，毛额30943.623453。金额均gas另计，不称实得利润。
- 原C017过滤人口16hash全部在上述21工具闭环中，链上token/native计算USDG毛额25212.751927；旧CSV profit_usd 25212.5669865199684（含旧gas代理），二者不得混作同一金额。c2原始匹配/Decimal复算已保存；完整原23 hash名单未找到，不宣称23就是误计，不凭16/27/43拼造23。
- 核心多出的5个闭环hash adc211/fdc80b/5043fb/0f419e/aaf803均是同两个目标池，总USDG5730.871526；三级报告“额外5为多池”错误，已由c2实际candidate.pools否定。拒收该人口解释和“净下界/完整23复现”措辞。
- 16旧CSV的block−c分布：4:1、5:1、6:5、17:1、19:1、50:1、52:1、53:3、55:1、60:1。c是旧CSV基准，未重证为因果触发块，不能把它当全部真实落地提前量；旧“约c+4”仅单例不代表总体。
- 真实callTracer小样本4笔：6245ea native−80ETH，67e4e8 native−66.7ETH，a557库存−2m WALLET，均排除；b274 USDG+8101.149355、NVDAx3L/native净0，gas5437440534000wei单列。43条有真实pipeline输出；c2抽核四例，不声称逐条独立重trace全队列。
- 资源/流水线报告接受范围：工具严格receipt/log/native证据、缺腿UNKNOWN、单hash/断点/流式有证；全量频率、原23完整、净USD计价、持续时长/对手排位/可达q未交付。无需付费API/增节点，增量成本$0；既有RH节点按全链分摊，仍保留/结网，不能因样本集中放弃。
- 原始证据：外置c2liq/c036-pop-launch-20261013/{benchmark_candidates.jsonl,benchmark_verified.jsonl,c2-benchmark43.tsv,c2-benchmark-population-audit.json,real_4_samples_eval.json,benchmark.log}；c036-pop-resume-20261013/{c2-final-db-audit.json,c2-partial-strata.json,population_progress.json}。AMD checkpoint保留未删除。
- R-046已更新§C036-POP部分；未重启/杀用户扫描器676342，不动nitro/feed/录制/资金。本线后续要扩大扫描须一级重新明确deadline，不用过期14Z指令自行续跑。
