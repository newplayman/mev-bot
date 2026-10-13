unattended, do not ask Proceed. Execute the full task now; a plan alone is a failed delivery.
Do NOT use run_in_background / background shells; run everything in the foreground and finish. 不派下级。不提交、不碰ART，不删除文件，不动生产/S0/钱包/签名/资金/key2/节点~/rh；密钥仅文件引用不得读内容/打印。输出简体中文，代码英文。
你是三级agy gemini-3.8-flash-medium，一级11:32Z P1并行只读诊断：生产两机独立head/cursor连续30min监测 + 免费dRPC已公开限速核对。截止10/13 12:30Z。不要改任何代码/生产文件/进程/守护，不部署、不回填、不改UNBACKFILLED。
WORKTREE: /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-gen-observer-gap-probe-20261013（仅harness目录，不读其旧observer，读DATA基线）
DATA: /Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/observer-perf-p1-diag-20261013
BASELINE: /Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/observer-newmachine-deploy-20261013/gen_c112_base_shadow.py
生产：ssh u26d；PID599177；/home/u00/mev-research/gen/c112_base_shadow/gen_c112_base_shadow.py；run_7d/runtime/{heartbeat,cursor,gate}.json及out/gaps.jsonl。新机ssh -i ~/.ssh/aws-rh.pem -o BatchMode=yes -o ConnectTimeout=10 ubuntu@18.188.1.151；PID2684789，/home/ubuntu/base/c112/observer/gen_c112_base_shadow.py；/home/ubuntu/base/c112/run_7d/{runtime,out}。S0 PID2133741/908277只核存在，不读钱包key，也不重启；U26D c112-sync2976/exitwatch2981只核存在。
1. 两机61样本（首末相差>=1800s，间隔>=30s）同步SSH仅读PID/HB/cursor/gap行数/最新事件尾部、gate计数与新增error；每机各独立免费eth_blockNumber一次/样本=122 HTTP上限，HEAD未知写UNKNOWN不填0，不得用HBhead自证lag。使用该机生产相同ConnectionGate no_key2=True或同_post_keepalive/UserAgent，必须复用其HostRateLimiter默认/tmp/c112_host_rate_limiter.json；禁urllib默认UA导致403误判。每次head只一次原始HTTP不自动重试；全任务统一前置HTTP预算200（含失败/探针/所有HTTP），每endpoint>=1.05s/host>=.56s，429暂停该endpoint10min并记样本UNKNOWN；与生产共享闸门不并发冲端点。
2. 每样本留原始返回、HTTP attempt trace时间/alias/method/bytes/hash，SSH读数留UTC/延迟、HBage、外head-cursor lag与HB自报差；独立head之后立刻读cursor尽量减时差，SSH延迟展示。两个主机分开判定lag<150，全部样本、连续1800s/进展/gap增量/key2增量及error不得只均值。参考U26D11:27lag586上升、新机11:37恢复lag~7，本轮不假PASS。若PID退出、gap增加、lag>=3500立即调用t2-notify '[ESCALATE] ...'（用户授权监测汇报，不触任何进程）；出现异常继续其余只读采样，不重启。
3. 在122监测请求之外，最多20次U26D免费诊断：正确42字符Morpho地址从基线导入，head-20..head已知窗口eth_getLogs按address/topics及eth_getBlockReceipts/同固定block MC3（优先从已有失败raw/基线构造，不钱包）对比payload与耗时；只<=1rps、遇429暂停不要提高速率压测。总全部HTTP含供应商官方文档最多200，预算前占保存persistentledger，不复用S1已经超支的100预算。只U26D研究临时目录，不在新机起研究observer，不抢生产candidate.lock；写研究脚本只在DATA和U26D独立/tmp?必须用/home/u00/mev-research/staging/obs-p1-diag-20261013，勿改生产目录。
4. 官方文档已二级10/13核：https://drpc.org/docs/howitworks/ratelimiting ：120000CU/min/IP常态、最低50400CU/min、最大timeout2s、batch最多3项、log<=10000；链可有定制限速。这是供应商声明，不等于Base当前保证。https://drpc.org/docs/base-api确认base.drpc.org公共地址。我们的<=1rps仍不变，无注册/key/付费/提升速率；不把408直接当1rps429，单bundle2s服务预算与85k数据是待证。文档结论和原始采样各标清来源。
5. 全前台执行，最多35min，禁止自己后台。产生samples.jsonl、http_attempts.jsonl/raw、SUMMARY.json由数据重算、REPORT-P1-DIAG.md<=40行。若worker被终止不得假完成；此轮只基线生产监测，不是新版性能30min验收，后续新版仍需独立窗口。
反造假：
1. **脚本里禁止预先写死任何结论性句子。** 所有结论句必须由判据变量拼装、能随数据翻转。结论为负是可接受、甚至预期的结果，不要粉饰。
2. **禁止用形容词替代计算。** 任何「一致 / 印证 / 接近 / 优于 / 充裕 / 稳健」必须紧跟数值与差值；做不出换算就写「无法折算，原因是 X」。
3. **判据退化要自己发现并报告。** 分母接近 0、某档 n 过小时显式标 DEGENERATE 并排除出总判，不得混入总裁决。
