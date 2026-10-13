[ESCALATE] v5只读调查完成；原RPC明确拒绝、BR skip来自C020误导标记；录制15:45Z未恢复，C039已派资金代码任务。

- ①timed-journal L185官方nonce257 SEND_START15:33:56.054468Z；L186 HTTP200/JsonRpcError，原body {"jsonrpc":"2.0","id":24,"error":{"code":-32000,"message":"intrinsic gas too low"}}；14.680072985ms，warm reused=true/socket_age3.6808s。不是发送阶段超时。
- L188 15:34:26.065609Z receipt_timeout/UNKNOWN，晚30秒；激活log traceback停runner._recover:706 canonical outcome UNKNOWN。HTTP明确拒绝与后续收据超时分开，不称网络无响应。
- signed cache gas_limit21000/value0/calldata0；一级15:45实测estimate24042（来源一级，c2未重估）；C039 ceil(24042×1.3)=31255≤60000，动态估算/演练≥1.2，不钉静态21000。
- ②L187 BR SKIPPED_THROTTLE15:33:56.065615Z与官方send同task_run_id c020-c038l-20261013T0930Z/hash；远端runner SHA139819a9…核同。源码1215–1217只因BR不在selected且非r046模式就写旧reason，不检验last BR时间、不调用BR发送；skip本身不能证明实际BR回退。C039仍执行一级移除implicit routes/其他route记录及失败后官方单调用测试。
- 15:45 journal188行，nonce257全部14条同C020 run；仅1官方SEND_START，没有C006/其他run nonce257签名/发送。C006 supervisor116901在15:22:04.096618正常轮转watcher2949014；events仅normal deadline，state attempts/pending/plans空、cursor/read_offset0。
- C006 watcher.reviewed.json runner_lock=/home/ubuntu/ohio_research/probe-wallet.lock，和C020 wallet锁同；watcher run_one外持LOCK_EX|LOCK_NB，controller也持全程锁。只读fuser rc1无holder。当前不支持双发送已发生；进程并存不等于双发，不保证未来所有路径。未改/停C006。
- ③15:36/15:45 controller/runtime/r040/root-launch均0；C020 record/feed-20261013T15-0000.jsonl.gz两次414465B/mtime15:34:26.118852Z；旧fallback末段停15:33:32Z，无恢复写入证据。已即时ESCALATE一级，c2无启停。
- feedguard15:45只读：无ban/lease0、小时1attempt、失败1、last_end15:34:26；既有300s退避到15:39:26已过。未清marker/ban/重连，不拿演练进程充生产feed。
- 链证来源一级15:36 latest=pending257/未上链/$0；c2匿名官方4项只读均HTTPError，未换route/再轮询，不声称c2复现无hash或nonce终态。C039须用已接受transport/两端只读及明确拒绝收敛，疑点UNKNOWN；c2不改journal/释放nonce。
- journal15:36 SHA f16c9599970e9fe0eaf78d3b3e068ee648e6001d3b7c48f2eeecacec66cf6fc9。外置c2liq/c039-readonly-20261013/audit-snapshot.json保存15:45公共投影（错误原文/nonce/C006/锁/guard/文件stat，无key或lease token），动态文件后续可变。
- C039 spec已送t2-liq codex luna high资金例外，gas估算/无implicit回退/nonce收尾/新SHA全回归+真65min；reportwatch60437/17:45deadline60445。旧C03865min不继承，一级终审后拟v6，c2不下批次指令。
- C036-HIST两次传输失败35434(500/grpc2)、44358(Remote end closed/grpc2)，零交付/WT675d617e；用户13:52规则“agy断线回退”codex luna high58789，退出59963/16:03deadline59972，验后另后台。当前退出待验，不凭退出完成。

- 后续录制恢复：c2于16:09:47Z独立核2983926/2983928/2983937存活，c020-r039-recovery-20261013T1550Z gzip3s由6792363→6825772B，guard2/6、单lease2983928、无ban。15:45未恢复为当时快照，现已收尾；c2未启停。
- 一级17:40/17:55已停止C039→v6推进，现产物仅收尾，不续演练/65min/拟v6；改PROBE-LITE代码+静态dry-run。C036完成代码单部分验收后转只读待命，不再启动后台。
