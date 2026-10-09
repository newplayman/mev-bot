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

TASK R017 +19:35Z补令（MSGLOG）；agy gemini-3.8-flash-medium（用户agy flash档）；CWD /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-r017-onchain-flow；30min实现预算。
复用 bot/liq_wsnet/traffic_monitor.py，加参数，不另写一套。允许其对应tests/test_wsnet_traffic_monitor.py与ops/t2/liq/T001/R017-*。目标market完整ID现traffic_monitor.py TARGET_MARKET_ID，精确隔离wsNET；每30min getLogs Liquidate并统计当前HF<1头寸，RPC Chainstack或官方，均值≤0.1rps（包括重试/分页/HF读取）；截止2026-10-16，具体硬UTC边界在报告说明。24h真实链上Liquidate≥3或TWAP跳变后HF<1重新出现则notify [ALERT] wsNET flow back，只告警，不能自动解冻L1或重跑C2。
现local file观察0≠链上0，HF库存必须来自可追溯真实账户集合；不完整标UNKNOWN，事件全量覆盖/分页失败不写0；统计保留区块范围、时间、tx/log去重、reorg检查、util/APR/费用-free read证据。行情只读，不签名/发交易，不占feed连接。不使用任何钱包secret。可复用tools/onchain_research/rh_rpc_pool.json无密钥公开RPC，本机或Ohio只读采样；凭据仅获准环境文件引用且不输出。给退出/错误告警，监控脚本硬截止、进程锁与限速参数。离线test通过及一次有界链上样本后冻结，notify [READY] R017 daemon待根启动，附绝对启动命令/输出目录/资源上限/真样本stdout/结束条件；根随后启动持续监控，不由模型常驻。
