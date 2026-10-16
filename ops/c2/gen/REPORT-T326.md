[ESCALATE] T326 付费观察器恢复首启已停保现场；实际 WATCH v2 d356e0c2，未用旧r2
- 实际目标WATCH.py SHA256=d356e0c2084d9bdca03712d2b6d6ded3f8c4714895b9ba461a964c06a520096d；START=afdad9f4cb9117871c6cc28d19907f4335ace9452c419647e3d5b2a24bb543f3，目标先核字节，事后MIXED-WRITER-SOURCES再次实hash同。20业务源仍冻结gen d6bd5c4c…，未混入GraphQL候选0338036c0。
- 起跑前target load_selfcheck --instantiate实际exit0；生产模式拒offline-guard-json返回64；读取真实state/metrics成功，scan(+31s)对已停旧HB正确返回HB_STALE；network/subprocess/delete/secret审计拒绝0、无子进程。这个自检仅覆盖WATCH加载，没有覆盖GraphQL limiter的journal一致性，不能视为完整业务启动PASS。
- 05:39:03Z重读真账SHA201aa18a…/seq1389/anchor821同，今日0CU，累计/月$0.005250，估余$9.994750；S03696337活、旧observer/continuous均gone、原cursor/gaps SHA同，暂停已自然到期。未改ban/STOP/账本预算。
- 起跑命令START --evidence /home/ubuntu/base/c112/staging/observer-t326-run-20261016T053950Z，实际05:39:53.456 START_OK。
- observer PID2290165/starttime39012340，argvSHA93e873bc9f604a7600e36244b994f1b4df7465f75d0c70fa3d7636c63f2418e9；watch PID2290158。watch READY先于child STARTED。
- fresh paid head N=52669923；原cursor52642151→N-21=52669902，blocks_processed仍55272；新增[52642152,52669902]共27751块，reason UNOBSERVED_STOPPED_20261016_RESTART/status UNBACKFILLED_GAP。先备份旧cursor/gaps与存在journal，旧gap前缀实逐字不变；gap9→10，不删除/不回滚。
- 05:39:56.033 WATCH记录BOOTSTRAP_TRACEBACK；child退出码1，运行约2.51s，watch也退出；SIGTERM未发因为child已退出。主机精确ps仅S03696337仍Sl，未触S0/continuous/U26D/S1/钱包，无自动重试。
- 根因trace：gen:1153→graphql_call:864→HostRateLimiter.wait_and_dispatch:419→_load_latest_snapshot:121抛CANONICAL_STATE_JOURNAL_DIVERGED:/tmp/c112_host_rate_limiter.json。非网络类，不适用≥10min瞬时错误重启规则。
- 费用原账seq1390：本次仅1次eth_blockNumber，20CU/$0.000006；累计/月$0.005256，今日20CU/$0.000006，day剩1899980CU；物理metric HTTP200/RTT0.051216s/429=0。没有eth_call/getLogs付费请求。
- 首15min验收未达：observer未推进新块、HB仍旧15日14:15记录，真实运行lag UNKNOWN；只记录resync瞬时N-cursor=21，不能当持续追平/新鲜源。GraphQL精确页数UNKNOWN：此前报“整个bootstrap0HTTP”撤回；失败那页在物理发包前，journal含本运行窗口的一次graphql限速提交，gate计数仅内存未落盘，缺逐页HTTP原件，不能扩称全部0。
- 0RPC后验：canonical/journal只last_host_dispatch与last_endpoint_dispatch两键不同，pause表相同；canonical在child退出后仍推进，另有共享写入者，但具体每次写入PID无动态审计=UNKNOWN，不用宽ps/ptrace取证。共享canonical/journal/ban未手改、未删、未重置，也没另建空限速文件绕过。
- 全部raw /Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/scheme-a-t326-watch-v2-target-3wh1higa：LOAD/PRESTART-READONLY/START/INITIAL/JOURNAL-DIAG/MIXED-WRITER-SOURCES/S0-WRITER-GRAPH/NATIVE-GUARD-WRITER。后续最小方案见REPORT-T328，等待一级裁。
2026-10-16T05:51:51.226856+00:00
