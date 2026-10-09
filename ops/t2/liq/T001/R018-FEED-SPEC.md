unattended, do not ask Proceed
你是 t2-liq 的三级执行器。所有报告简体中文，代码标识/commit英文。独立工作树仅改本任务文件，不改本线或别人分支。不删除任何文件，不 rm/reset/force push；不改systemd/cron/账号/路由/iptables，不停生产服务，不启停nitro/live引擎，不碰18.191.158.48或家路由器。临时/输出只外置盘；Ohio仅用户授权的只读探针/测试目录，不碰其他~/rh内容。凭据仅经获准路径由程序加载，绝不输出env/token/key，不复制私钥。不得签名或发送真钱。遇安全阻塞写[NEED-APPROVAL]，其余继续。用户当前本会话授权R018/R017/R028派发，最新规则覆盖旧feed禁连：全机器同时最多1条feed连接，现场检查已有连接/进程，统一Ohio /home/ubuntu/ohio_research/liq-feed.lock锁，无法排除已有连接即不新连；4xx立即停止+notify，断线≥60s再连，最多3次，禁止无限恢复。Ohio磁盘90%：只允许本任务有界小输出，gzip总≤500MB，不能删除清理。
反造假三条禁令（原文）：
1. **脚本里禁止预先写死任何结论性句子。** 所有结论句必须由判据变量拼装、能随数据翻转。
   明确告知「结论为负是可接受、甚至预期的结果，不要粉饰」。
2. **禁止用形容词替代计算。** 任何「一致 / 印证 / 接近 / 优于 / 充裕 / 稳健」必须紧跟数值与差值；
   做不出换算就写「无法折算，原因是 X」。
3. **判据退化要自己发现并报告。** 分母接近 0、某档 n 过小时显式标 DEGENERATE 并排除出总判，
   不得混入总裁决。
冻结交付commit+clean状态、每个改动文件SHA、具体测试命令和原stdout、原始数据路径/哈希，报告≤20行。未完成现场验收不得宣称PASS。进度与完成都经本地 /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-t2tools/bin/t2-notify 中文告警（≤400字）。阶段成果可以notify根后结束，不靠模型轮询持续监督。长周期监控仅交脚本与启动命令，须由根安全抽查后启动，不能伪称监控在跑。

TASK R018 / R028阶段1；agy gemini-3.8-flash-high；CWD /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-r018-feed-fix；45min硬预算。
修 tools/feed_recorder.py 与 tools/test_feed_recorder.py，可新增本任务fixture及ops/t2/liq/T001/R018-*文档，不改资金代码。
读本树INBOX R018/R028、T001/FEED_PROBE_20261009T1724Z_CN.md、现tools/feed_recorder.py及其测试。先离线复现0.49s重置，夹具Ohio /home/ubuntu/ohio_research/feed-probe-v2-20261009T1735Z/raw.bin，可从现外置盘本地副本取，若缺仅scp该非密钥原始文件。SSH Ohio ubuntu@3.18.104.246 使用 ~/.ssh/aws-rh.pem 引用。feed修复要带deflate报价，正确处理client/server_no_context_takeover，回pong，recv后立即记录monotonic_ns/wall时间戳，解码移出读循环，确保序号去重与缺口检测。
离线测试通过后仅上传本任务脚本到 /home/ubuntu/ohio_research/r018-feed-fix/，按统一锁与ss/进程预检查执行单连接10min，有界gzip≤500MB；到期自动退出。不得给实盘引擎连feed。需原始握手扩展/ping-pong/seq首尾及缺口/连续存活时长/输出bytes证据。若4xx立停notify，失败不写“已验收”。成功冻结后notify [READY] R018 10min PASS +commit/SHA/report，供阶段2使用；只此任务负责当前现场feed。
