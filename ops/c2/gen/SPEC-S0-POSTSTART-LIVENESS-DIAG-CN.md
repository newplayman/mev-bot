unattended, do not ask Proceed. Execute the full task now; a plan alone is a failed delivery.
禁止 rm/unlink/shutil.rmtree/os.remove/TempDir 自动清理/覆盖重建，产物只追加到新路径；验收先 grep 交付脚本与 diff 中这些调用，命中先停止执行该版本并让执行器机械替换后复跑；实质内容按原证据保留，不因此否掉实质内容。
临时目录用 tempfile.mkdtemp() 或 Rust tempfile.keep()/into_path() 只建不删、留给系统清理；禁 TemporaryDirectory/TempDir Drop 自动删。
Do NOT use background tasks, run_in_background, background shells or spawn agents. Everything in foreground; deliver REPORT, not plan. 默认agy gemini-3.8-flash-medium新只读scope，截止2026-10-14T00:35Z；每实验<=60s/RSS<300MiB。
WT=/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-gen-s0-poststart-liveness-diag-20261014@63b4dac1；DATA=/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/s0-poststart-liveness-diag-20261014。
背景：S0新运行3539915 00:00:29按一级预授权更新guard2b9ac37/watch1c8e6f/candidate生产627579（原891+6行临时报价保留安全修，主库fb514含默认关HFledger未生产）。十分钟20样本/600.044s，实际统计看DATA/s0-graphql-progress-fix-20261013/r2/parent-review-eea93b9e7fb14d919f3e7818a28f9b87/monitor-independent-audit.json：offset155482→157037，line402→406，两线程都在，但watch HB始终旧00:00:23无新页级进度，报价UNKNOWN。此前GraphQL队列诊断与两轮实现已收口，不第三；本单是新运行“启动后十分钟无HB”独立只读页级活性诊断，不修同spec。
现observer3548368/5596单行、sync4601/条件守护4907，一级批准在观察；不得启停/修改S0/observer/U26D/S1，不用RPC/HTTP/WS/web/search、不签发/nonce/读私钥/环境内容/key2/费用；SSHv只读两快照允许，ssh -i /Users/bendu/.ssh/aws-rh.pem -o BatchMode=yes -o ConnectTimeout=10 ubuntu@18.188.1.151。不是节点18.191；不碰~/rh。凭据只路径引用不内容。
目标：
1 两次纯文件快照间隔10-20s：/proc/3539915/task/<tid>/wchan、comm、status仅Name/State/voluntary/nonvoluntary_ctxt_switches；允许已知源码repo/tools/base_liq/research/三源SHA、s0/candidate_loop_heartbeat.json、watchlist_heartbeat.json、positions_offset.json；cache/c2-rpc-guard/blue-api.morpho.org.last/lock只stat(不抢锁)与数值last更新；/tmp/c112_host_rate_limiter.json只时间戳/endpoint_alias/pause统计，禁止打印URLs/token；gate budget hour counts可读取safe fields。禁不带过滤ps/proc argv/environ/keys。进程已退/换了停止相关观测并报告，不重启。
2 静态核实际entrypoint：watchlist_precompute_loop共享SerializedRpc的RLock范围、GraphQL全分页循环(maxpage/时间/停止event/心跳)；不能把75s全当单锁时间，不把无HB当0 API。诊断字段只有完成fetch/异常才写HB是否让正常长分页静默？链上报价是否等全分页结束？按file:line，区分有原证的现因与仅可能机制。
3 只local/mock真实MorphoApiClient.query/fetch调用、真实loop，构造>=3分页含empty终止/未知重复page不收敛等可复现实例，虚clock记录页/physical_mock socket开始/实际HB生成点、STOP延迟（virtual本地无网）；不要mock待查核心函数或自写理想模拟。保存原stdout/exit/JSON counters与sourceSHA，调用前rg执行闭包，发现清理版本机械转换后复跑，全部x/newUUID。切勿执行原candidate2unlink版本（生产安全627在上文DATA/production-no-cleanup-s0_candidate_loop.py可只读）。
4 给最小新的工程建议：页级心跳含pages/socket/guard/localwait与UNKNOWN覆盖、分页有界/STOP及时、真实RLock范围与询价逐位置更新；不改市场范围/HF筛选/参数/阈值/预算/日闸/offset/Stop/frozenR5，不伪归因为一个原因、不提前写恢复。实现另任务裁决二级，不直接改产品源。
交REPORT<=30行+manifest+实际两快照/driver/output。No Commit/No Deploy。所有产物DATA独占新路径，原证不覆写。所有测试是synthetic诊断，不G1资格PASS。

最新背景覆盖：一级00:03条件守护已于00:17:50回滚observer3548368→3561437/c32，10min独立lag1837；gaps仍1，Mac sync10298，S0/R5未动。一级00:18另派RPC-SPLIT统计+官方限额方案，整机1rps不足仅推断待证；本单只继续S0分页/锁/HB诊断，不重复限额检索或RPC探针。
