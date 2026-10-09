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

TASK R017 第一次验收返工，用户21:00Z要求汇报状态，原持续监控目标继续。agy gemini-3.8-flash-medium，同档一次修正；CWD /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-r017-onchain-repair。20min硬预算。基线a638d4b9 author树已冻结，但未合/未启动daemon；禁止运行旧daemon脚本。
允许仅bot/liq_wsnet/traffic_monitor.py及对应tests和T001/R017-*；保持复用原monitor，不另写系统。
根验收明确错误：
1. 初次getLogs仅head-2000..head，event_meta.full_coverage只是这2001块的完整，不能作为24h完整。需按真实区块timestamp定位now-24h边界（或起始状态标覆盖UNKNOWN，逐30min累计覆盖达到24h才允许24h完整）。覆盖状态必须窗口起止timestamp、每段和缺口/reorg证据；不足24h的0不能写24h=0。
2. R015触发为连续24h真实Liquidate>=3，或**TWAP跳变之后HF<1头寸重新出现**；现代码 hf>0 直接alert违规。HF静态计数可以观测，但缺oracle/TWAP前后证据或此前不存在状态就不能触发reappearance。两条判据独立，未知一条不能抹掉另一条已证实。
3. 样本snapshot rpc_metrics.effective_mean_rps=.1184但EVIDENCE写.088矛盾；每源请求间隔至少10s包含初次/分页/错误重试/HF；startup burst不能越过≤.1rps闸门。按真实请求timestamp计算定义清楚的rate，不捏数字。
4. accounts用T5旧positions仅181历史账户，不能声称完整当前HF inventory CURRENT。失败subcall当前continue也使count漏报。报告observed_hf_lt1与inventory_complete分开，缺完整账户发现/失败任何position query则完整数UNKNOWN。债务1/2 wei产生HF0、Infinity样本仅是dust观测，不证明流量恢复；JSON必须strict finite序列化，不写Infinity。审查资产/份额/虚拟shares计算和mathfloor，必要单元反例。
补真正会在旧实现失败的覆盖/错误trigger/首请求间隔/未知账户/partialmulticall反例，然后限定suite与一次有界真实RPC观测；不调用任何钱包/交易/秘密文件，不feed连接。完整报告≤20行写commitclean/SHA/原stdout/判据变化/启动参数；准备30min周期至2026-10-16硬截止daemon命令，但由根安全抽验后启动，自己不启动持续daemon。完成/失败notify [READY]/[BLOCKED] R017 repair。
