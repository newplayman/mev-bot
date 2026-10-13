unattended, do not ask Proceed. Execute the full task now; a plan alone is a failed delivery.
Do NOT use run_in_background / background shells; run everything in the foreground and finish.
你是c2-gen三级agy gemini-3.8-flash-high。OBS-BATCH-FIX第二轮：首轮medium40206源码分包未按实际编码大小、测试未证明unsplit等价/周期HB，二级REJECT-1；按PROTOCOL同任务失败一次后升high，理由已入TASKS。只在原独立worktree返修本地observer+对应tests，不网络/RPC/SSH/生产、不派下级、45min。
只读tools/onchain_research/gen_c112_base_shadow.py和tests/test_gen_c112_base_shadow.py、DATA_R1报告与parent-review反例；不要通读仓库。原生产仍c15806a9，候选首轮2a5dc2f8/SHA7f2aabdf。
1. 已证首轮固定70子调用对70个position calls产生HTTP body36118bytes，不是报告<30KB；必须按真实encode_aggregate3加JSON payload大小上限及合理count双约束，或明确adaptive超时拆分方案，不把所有call等长当假设。不要未经验证把30KB写成免费服务器硬阈值；cap是保守本地参数而非已测服务器上限。
2. 首轮102markets205calls强制3chunks =>getLogs1+drpc3；限速1.05s/endpoint、0.56s/host长期吞吐上限min(1/(3*1.05),1/(4*.56))=.31746块/s（非报告.238）；加head轮询只更低，需清楚评估固定分包长期积压。不降低限速/不key2/不删市场或仓位或Oracle更新，不宣称付费是唯一出路。优先保持正常小bundle一次调用，大bundle有界按编码大小或超时才拆；给102market和大量position的实际包数/API下界，分包上限设计与95/99危险market频率限制明说，无法满足稳定链速则UNKNOWN/剩余限制，不造lagPASS。
3. 对每chunk decode结果数/结构验证与请求数严格匹配，全部chunk成功后才映射market/position状态；缺失/多出/破损/第二chunk失败拒，cursor不进。首轮原代码morpho_event文件在chunks前已写，不能声称整块全事务原子/不污染；不用全面改架构，但报告诚实注明旧继承append重复风险。
4. 时间片：保留真实head30s和lag150闸，catchup受有界块数与实际elapsed时间约束，在块间及时返回run刷新真实head/HB，duration/stop不要在一大批期间漏检查。昂贵单RPC/单块仍可能超过10s，不伪造读数、不放宽fresh。只需小而明确diff；不要无依据扩充headRPC每块导致追赶更慢。
5. 首轮test_chunked...给所有response同值且market payload仅1word（真实market至少6words），未跑unsplit比较：新测试用彼此不同oracle_price/6word market/3word position，以及跨chunk边界多市场和touched_positions；运行原未分包基线与分包候选对同固定块结果对比，逐项HF/B0/k/cursor与输出行（忽略观察时钟字段）相同，而非只assertcount。保证固定hex_b，各位置与market不串。
6. 首轮run测试未推进clock，周期HB分支根本未跑，只在停止final写HB；新test注入推进时间（真实clock受mock控制），记录各次head读与heartbeat写发生顺序/在退出之前至少2次周期更新，真head失败标脏不跳、duration跨slice退出、stop块间退出。HB期望基于真实head，不拿timestamp假刷新。
7. 保留旧13receipt/gaps/no-key2/全机锁限速覆盖，全量相关tests+gitdiffcheck/pycompile原始输出；所有temporary/raw缓存外置DATA，PYTHONDONTWRITEBYTECODE=1。无需网络或独立后台任务。
8. DATA/REPORT-OBS-BATCH-FIX-R2.md<=30行首行标签，SHA256/blob/change.patch/原始测试log/实际HTTP包size与API/吞吐测算，区分ACCEPT部分/未证零408/生产未部署。两轮仍不足二级按PROTOCOL部分接受，不第三轮同spec。原一级正常窗口裁决待定，不能自行更换任何生产。
硬线：生产U26D599177/新机438283/S02133741和908277/Mac同步均不碰；不交易/资金/签名key/付费key2/删除resetforcepush/节点18.191.158.48或~/rh/路由器。当前禁一切网络，测试mock只本地。
WORKTREE: /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-gen-observer-batch-fix-20261013
DATA: /Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/observer-batch-fix-r2-20261013
DATA_R1: /Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/observer-batch-fix-20261013
DATA_MON: /Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/observer-u26d-monitor-20261013
