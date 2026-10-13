unattended, do not ask Proceed. Execute the full task now; a plan alone is a failed delivery.

# C036-POP 单1返修：真实运行路径，20min封顶
agy gemini-3.8-flash-high。升档理由：同任务medium21503首轮3107ca1e只有函数/测试，CLI pipeline是空壳；二级1候选最短运行exit0但DB verification=0/association=0，不能启动。缺字段反例{}trace返回OK0、Transfer data=bad被填0。截止09:55Z，未完partial后退出，不让会话陪跑长计算。下一单只启动后台，总14Z。
WT /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-c036-pop-script-20261013；base3107ca1e。交付 /Volumes/My Passport/Local-Migrations/codex-t2/c2liq/c036-pop-script-r2-20261013。只关注tools/c036_pop_verify.py与tests/test_c036_pop_verify.py，不通读仓库、不改funds/生产/AGENTS。
1. 补run_verification_pipeline真正串通：读窗口CSV选12324UNKNOWN(原正标记仍未证，另分层)，按pair+block区间的有索引查询映射候选；唯一tx哈希SQLite入队/关联，基准NVDA43宽窗/原23候选优先，不1m行遍历15k窗(O(N*M))。receipt大dict流式导入所需hash(SQLite/受限cache)，缺receipt从本机RPC有限只读补取；callTracer处理/evaluate/JSONL追加与SQLcheckpoint真实写入。不能只“Processed N”但零记录。
2. 对空trace/缺type,from,to/缺转账data/缺logs/缺gas/畸形日志均UNKNOWN或停止，绝不能default0；errored树/DELEGATECALL祖先逻辑正确；币地址统一20B规范化，不能raw units比不同币选“主利润”。多个正币分别列，美元若不完全定价UNKNOWN，稳定币六位仅已知白名单且备注USD1假设。
3. 继续严守资源nice10、self oom1000读回、RSS<4GiB、流式checkpoint、每批RH8547 syncfalse/head<=10s/未来head拒；默认RPC并发1(不超过2)，有限timeout/响应<=16MB/遇旧链头暂停，UNKNOWN尝试次数有限不堆重试。原cache ~/mev-research/liq/c036r2，专属~/mev-research/liq/c036-pop-20261013，不能碰nitro/strata/~/rh/节点服务，禁止不带过滤ps/打印args/环境。
4. 断点续跑能复用索引/receipt和已核hash；缺腿UNKNOWN不能说无利润。写progress.json含阶段/人口总数/trace核数/未处理/未知/唯一hash/RSS/最近checkpoint；支持阶段限制/limit/绝对14Z截止。后续频率金额报告不能用旧verified标签当实证，不年化/q虚构。
5. 先补真正CLI端到端小fixture测试：两个窗同一hash只trace1次、实际SQL1row/2assoc、未知字段故障、resume不重复RPC、基准队列优先、坏JSON/截断有可见错误。小测试fakeRPC有严格call日志，不用现有11PASS当运行完整证明。保留真实测试输出/exit。
6. 仅小样本SSH:把脚本和小fixture复制专属stage，正确RH8547闸后用真实4个已知hash最多8个trace验证CLI实际record与oom1000/无残留；若时间不足明确未测，下一启动单先验4样再后台，不伪称真实4样只是合成fixtures。一级07:55Z授权算力/只读后台，不是用户资金授权。
不在Mac处理444MB/3.45GB，不装工具，不启动全量长计算(另单)，不Task/subagent/background shells。20min以内实际代码+小fixture+报告/英文commit liq: complete C036 population pipeline；只stage自有两文件，不删/reset/push，现有未tracked报告保留不冒充WT clean。
