unattended, do not ask Proceed. Execute the full task now; a plan alone is a failed delivery. 禁 rm/unlink/shutil.rmtree/os.remove/TemporaryDirectory/TempDir 自动清理/覆写重建，临时目录 mkdtemp/keep 只建不删。禁宽 ps/args/cmdline/environ，只按已知 PID 查 pid/ppid/etime/stat/comm。禁读密钥/secret 内容、搜索复制暴露值、钱包/签名/发送/LIVE/STOP/节点 ~/rh、router。不可转派。
你是 agy gemini-3.8-flash-high；同任务首轮 d9c6309a 有产物但质量失败，唯一第二轮，不第三轮。就在新 cwd（base d9c6309a）修，本轮18min，仅代码与离线测试，不SSH/接任何网络/部署。原first report/raw保持。
先读原 REPORT-LB-RELAY-SECOND-RECORD-R1.md 和tools/relay_record、stage scripts。c2独立原21tests PASS，但必须修：
1 WS握手 recv4096中

后的帧字节不能丢，验证Sec-WebSocket-Accept、header/frame总上限/分片/控制帧；重用已安装合适库或正确有界实现。握手+首帧同包和fragmented message真实socketpair测试，无网络。
2 时间取整payload读完时刻并另记header时刻/read_elapsed，不能拿header开头当旧官方完整framerecv。逐schema说明UNKNOWN不能混clock。
3 队列按总bytes上限≤64MiB，单帧有界，超过必须journal loss/gap并退出或保守无法观察，禁静默丢；writer异常传主线程且退出非0，不只stderr退出0。测overflow/writer故障。
4 metrics实接recorder主CLI每1s采CPU/iowait/读loop/encode/write/queue；没有app/Base指标写UNKNOWN不填0，只knownPID名单，不宽ps。
5 stage启动dir必须原子新建非mkdir-p复用，日志/pid open x，CLI拒已存在outdir；限定私网relay172.31.20.134:9642和自有唯一研究输出根，拒protected旧record/service/key/wallet路径。停止只自己进程且PID/startidentity检查，PID复用/别的服务拒，safe字段不args。
6 manifest生成真实各source/config/test SHA，不是只有文件名。比较旧官方flat schema用本ART ops/c2/liq/REPORT-PROBE-JOIN-HOUR18-C2.md指定readonly原件，缺时钟/schema/seq不伪p50；消息有batch不能只拿一个hash冒全覆盖。
pytest禁tmpdir/cache/默认conftest，所有temp外置留存，Mac进程<300MB。不重构无关模块。原21+新增关键边界测试原stdout/真实exit，REPORT-LB-RELAY-SECOND-RECORD-R2.md≤35行/commit/clean。仍缺口partial列清单，不称running或部署。

实际首high RPC0于05:18:59Z grpc code2 INTERNAL/HTTP500断线，未完整交付，partial源码diff已保留；这是同唯一R2 transport重试一次，不是第三质量轮，仍flash-high。cwd两文件未提交原patch不要删除/reset。接续其partial code完成原spec，18min，交实际测试/报告。再断线按同任务两断线回退luna high，禁自己转派。
