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

TASK R029 / R028阶段2，用户21:00Z明确立即启动，agy gemini-3.8-flash-high；CWD /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-r029-phase2。准备≤15min，采集1800s，合计60min硬截止；无需再次确认执行只读现场采集。任务结论须实际30min证据，不把派发当采集开始。
一级已实核R018 Ohio /home/ubuntu/ohio_research/r018-feed-fix/metrics.json：600.02s，5866 seq 84437341..84443206、0gap/duplicate、ping/pong各300，DURATION_REACHED；接受并合本线9c559088。本树tools/feed_recorder.py SHA256 38d55217bc4e8f95085f846b8e2933011d82b0aef83b2f03b0fc399abdee5c27；测试SHA 4bb676e7aa96fbe148b6dba32810b12d93830bb24065453111c88c91ce55c4ff；suite stdout本树T001/R018-SUITE-STDOUT.txt SHA487fac5ba03675b6cd968acfa99b1469994e1815c3faa280dccb2cb8253cb067。根抽maskedpong+rawfixture2PASS。不得重做10minfeed验证，直接阶段2。
Ohio SSH ubuntu@3.18.104.246，只ssh -i ~/.ssh/aws-rh.pem路径引用；运行目录 /home/ubuntu/ohio_research/r029-phase2/，这不是生产服务。统一锁 /home/ubuntu/ohio_research/liq-feed.lock 现文件可能残留PID4104396，先ps/ss证实已退出，再获得flock并覆盖PID，不删除锁文件，不终止非本任务进程。启动前确保全机器单feed（Ohio与本机进程/连接；若无法排除则报告阻塞）。禁止18.191.158.48任何代码agent或启动feed。
复用已审R018 recorder及tools/onchain_research/r010_rpc_compare.py。可取已交R028阶段2工具：另一树 /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-r028-e2e-prototype @90d6ce5c中的scripts/liq_wsnet/r028_phase2.py、tools/r028_feed_capture.py、tools/r028_align_feed_rpc.py、tools/onchain_research/r028_rpc_capture.py与tests/test_r028_phase2.py。但该旧feed adapter用record_frame(payload)在解码时才打时间戳且同步解码，**不得原样执行**；适配已合入R018，使用client.last_recv_wall_ms/last_recv_monotonic_ns与enqueue_frame，gzip真实原始数据，不在线解码阻塞读取。也可直接用R018 recorder CLI加现RPC工具，少量胶水允许。不要修改钱包代码或R028阶段3。
阶段2：单feed + 四RPC（官方、Chainstack主/影、Alchemy）首见对比，30min。源只按 /home/ubuntu/rh/secrets.env、/home/ubuntu/rh/rh_shadow_secrets.env、/home/ubuntu/rh/secrets/rpc_bench.env引用加载，env/token/URL中密钥绝不打印或复制；不读取任何其他秘密文件，尤其probe_key/live_key。各源所有方法合计≤2rps（R010更严格沿用），429退避并计入限额。输出只存源标签，不落带密钥URL。feed recv时间为首见基准，真实seq与L2块要用txhash/解码区块映射证明，不能假定seq=block；p50/p90/p99、n、缺口/覆盖、轮询误差分别报告。无法对齐真实样本可写UNKNOWN但保留完整采集，不伪造ms。
授权Ohio根盘90%仍允许本任务gzip有界≤500MB；采集前df实核有足够空间容纳此上限+余量，低空间则阻塞，不清理任何文件。全run产物硬上限500MB，450MiB触停预留空间，超限/4xx/未知断线停止保留现场notify。重连最多3次间隔≥60s，不第二条feed；1800s绝对截止，不后台无限跑，不删除数据。
先做必要本地fake/test及部署SHA核对，马上启动Ohio采集；用前台ssh/timeout有界会话持有本次子进程，禁止只写脚本无进程。**采集开始后立即notify [STARTED] R029 PHASE2，给Ohio实际PID/startUTC/预期截止/单feed门/4RPC标签/输出路径**。到期退出释放锁保留锁文件、确认零feed连接，阶段3要接手feed。完成后notify [DONE]或[BLOCKED]，原始manifest/SHA/报告≤20行/完整命令stdout/commitclean；不能把worker运行中当采集已开始。
