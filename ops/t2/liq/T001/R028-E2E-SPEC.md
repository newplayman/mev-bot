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

TASK R028阶段2/3；codex gpt-6-luna medium（用户R028资金路径指定）；CWD /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-r028-e2e-prototype；60min实现预算，现场阶段2最多30min。先离线准备阶段2工具和阶段3Python原型，阶段1真实验收成功之后才单连接运行阶段2。不得等待模型轮询阶段1；若阶段1尚未完成，发布可启动脚本/命令并结束待根安排。
阶段2复用R009工具与R010源封装：tools/probe_latency.py/tools/feed_recorder.py；官方feed recv时刻对齐4个RPC源首次看到blockN，30min。主Chainstack/影子/Alchemy/官方源，文件引用仅 /home/ubuntu/rh/secrets.env、rh_shadow_secrets.env、secrets/rpc_bench.env，禁止输出key。每源≤2rps（R010资源限额更严格采用2rps，禁止R009旧25ms高频），phase2 feed连接只在R018完全退出且新SHA/tests核对后启动，统一feed锁。统计真实seq与block偏移、各源p50/p90/p99及量化采样相位误差，不编造ms领先量。允许添加本任务scripts/liq_wsnet/r028_*与测试及ops/t2/liq/T001/R028-*，勿覆盖他人的feed改动。
阶段3资金Python原型代码先交完整diff一级审，**本任务不签真钥，不发送真钱**，只有一级审过新runner SHA且实际预飞PASS后另执行。R027已关R011C样本，不追加旧基准。复用R011C journal/nonce/B2 UNKNOWN停机制，预签下一nonce零值自转账；feed目标选择RH真实swap频率最高1–2 WETH/USDG等主池，基于只读样本和合约地址/Swap topic证据写选择理由，池未知不可编造。命中recv立即用warm持久socket把同一rawtx双发EIRA az3/BR，BR上次发送未满6s仅EIRA并记journal，不官方发送。记录trigger_seq、我方seq/块内位置、Δseq、后续同池首个竞争者seq/Δseq、recv→send纳秒与分解；竞争者是后续触池交易的代理，不能无证据宣称因果backrun；feed seq未必1tx/1block必须解析证明。
授权只probe EOA 0xb9848821eEFfeec00f0Ca06ec3155F6f2B9FA91A、唯一key_file /home/ubuntu/rh/secrets/probe_key，只路径、不读取打印复制；不得live_key。每日gas≤$1，至10/16累计≤$3，与既有$0.018样本支出按证据计费（不可直接当已核账本）；运行前跨journal累计账本/未决reserve核实，不完整即UNKNOWN停。20触发初批，100必须按结果、预算和一级裁决扩展。每run预飞PASS，UNKNOWN即停不重试不释放nonce，journal保留，对账及notify。
测试全部fake离线，无真实签名发送，覆盖BR节流/EIRA-only、连接不warm、欠费预算/账本不完整、UNKNOWN对knownhash结算、未结算nonce不推进、seq映射/竞争者缺失与计时。交候选commit/SHA/core完整diff/作者测试原输出/≤20行REPORT-R028-DIFF.md，发notify待一级审。不要合入本线。
