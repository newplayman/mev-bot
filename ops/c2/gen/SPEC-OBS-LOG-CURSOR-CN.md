unattended, do not ask Proceed. Execute the full task now; a plan alone is a failed delivery.
Do NOT use run_in_background / background shells; run everything in the foreground and finish.
你是三级 agy gemini-3.8-flash-medium。本轮 OBS-LOG-CURSOR 是一级14:02Z新架构范围，不是旧P1-R2第三轮。截止2026-10-13T15:00Z，只local/mock开发/实raw回放；禁止SSH/HTTP/RPC/生产启停、签发/资金/钱包私钥/key2、删除文件、gitcommit、改ART/别人分支/派下级。TMP/cache/test持久目录仅外置盘。Mac单进程<300MB nice10。不预写PASS，不吞未知费用当0。
WORKTREE: /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-gen-observer-log-cursor-20261013
DATA: /Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/observer-log-cursor-20261013
SOURCE: tools/onchain_research/gen_c112_base_shadow.py；基线728bddb3，blob a01d5f40744d20837779ca14ed49e2e08b9f1518，SHA c485788103d5866a71b2da503f6e48daef2d039285e8c8388d65761b454eebf7。
只读证据: /Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/observer-perf-p1-stage-20261013/run-20261013T1338Z/{parent-summary.json,samples.jsonl,runtime/http.jsonl,runtime/raw,out}。
真实stage633s lag2→166/cursor+152，339HTTP全200/key20；publicnode整块receipts87次均3.21s，drpc eth_call158均1.62s，head73均.376s；drpc单receipt仅n1 .314s，DEGENERATE不能宣称倍率。旧全Morpho每tx receipt阻塞游标是本轮新主问题。生产仍c158不变，Mac研究主源将新机2684789，U26D599177备份。
一级14:02方向：游标推进只靠getLogs（小区间批量），回执只给清算tx取，异步补不阻塞游标；普通Morpho事件不取整块receipts。
实现/验收:
1. 有address/topics范围固定Morpho的完整有效getLogs后，按(log.block,txIndex,logIndex)有序、去重，事件事实处理与费用增补分开。普通事件不发receipt，不伪造fee0；日志完整raw落盘，BLOCKTAG因果不变。空合法列表可推进，null/wronghash/removed/异常拒推进/记明确gap；同tx多log保留日志单位，别丢普通事件。
2. 清算事件先持久append durable pending receipt任务（key blockHash+txHash，能重启复用/重复log不重复），再持久cursor；getLogs日志事实可先标FEE_PENDING，收到receipt后单独费用证据append/join，receipt迟到/失败不堵logcursor。清算账本对账不能将PENDING/UNKNOWN算净收益/成功完整样本。只能读取logs已给的事实，B0以前blockTag的仓位/市场因果逻辑不改成latest；如状态刷新仍慢，单列耗时/未知，不声称只getLogs游标已实现全部。
3. 真正异步可单worker队列，ConnectionGate/HTTPConnection不线程共享：每线程独立connection，所有worker共用同HTTP累计PRE/UPDATE预算池+主机/endpointflock限速/429600s。预算整体≤原2000，不开第二个pool/不reset。receipt drpc单笔优先，publicnode按块cache回退仅清算需要，禁止publicnode单receipt403。worker退出/崩溃保留queue，限定retry/backoff/预算饱和failclosed，不能无穷retry或内存无界；run maxduration能收尾停止自己worker，不能挂进程/丢queue，线程异常HB记录。
4. 每poll HB含head/lag/head_stale/data_fresh、pending_count/oldest_pending/fee_unknown；包括headfail/408/429/budget/refresh异常。赶块不固定sleep1，RPC真实速率仍原host.56s/endpoint1.05s不变。head缓存≤30s，在gap判定必须fresh head；逼近归档窗4000主动显式UNBACKFILLED_GAP跳nearhead，不能在卡receipt循环跳普通日志/伪zero。summary独立节流。
5. 先相关meaningful测试（持久外置fixture，禁止TemporaryDirectory删除/cleanup），真实raw离线回放对比同日志集合/顺序/清算事实；mock阻塞或408 receipt时logcursor继续且pending持久重启，回执错block/hash/tx/gas/egp/L1/topic不能放行，重复清算logs不duplicatefee，crash各边界恢复不漏任务，shared budget两thread失败计/429pause无绕速、headstale不gap、archive-window gap durable、run停止无活线程。不要以测试名或计划代替真实stdout。
6. 交source diff/blob/SHA、teststdout、raw回放计数、限制、REPORT-OBS-LOG-CURSOR.md<=40行，另准备单前台只读660s stage入口（不自运行）。stage独立head sample至少600s真实跨度/21点不足明确FAIL；所有网络同预算/raw，可用主observer foreground外30shead hook串行而receipt独立连接。二级核driver后才启动真实stage，10min持续lag<150仍部署门槛，无生产权限。不复制旧stage falsePASS driver，详ART REPORT-OBS-PERF-P1-STAGE-ACCEPT.md待写但原始false-pass在上一DATA/parent-review/false-pass.json。
反造假：数字原raw可重算，判据变量可翻转，未知不当0，n少DEGENERATE，交付已实现与未证区分，不预写结论。若结构无法赶deadline交已证部分，不吞报错/扩大权限。
