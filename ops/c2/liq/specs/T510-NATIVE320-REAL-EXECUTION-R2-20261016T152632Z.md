# T505 sender nonce320所需canonical当日proof只读采集/原程序验证
禁止rm/unlink/shutil.rmtree/os.remove/os.replace/TemporaryDirectory/TempDir自动清理/覆盖重建。只追加新唯一OUT/xb、mkdtemp保留；禁宽ps/cmdline/environ/secret搜索/真实key/签名/发送/生产钱包锁/任何生产账本写/节点代码/服务改动/新feed。只读collector非钱代码，不改native/rebuild/SMOKE/sender/TTL/闸/帽。agy2 gemini-3.8-flash high档1第1次；ROOT=/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-t510-proof320-r2-20261016T152632Z/evidence-t510-20261016T152632Z，controller=/Volumes/My Passport/Local-Migrations/codex-t2/c2liq/t510-proof320-real-execution-r2-20261016T152632Z。

T1J14:52已核冒烟收口且要求§5最终sender R3 pin62241/实盘readonly。T500已交稳定源但当前日proof/nonce320原件不足而NOT_READY。本单为先行准备只读输入，不授权实盘/写账，不要求在生产账本追加daily_proof。目标=用canonical原证+已审重建程序出新当日proof/来源目录，实证frozen BootstrapProof.load及R3严格proof闸能否兼容真实11行ledger；不能则报告精确阻断，不放宽闸/不改任何钱代码/不假造proof。

## 原始依据
冻结程序=/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/onchain-arbitrage-research-b5afe3/ops/c2/liq/t473-terminal-reload-fix-20261016T115027Z/native_ledger_rebuild.py SHA8a1a4523e659c9c18034ad26fdf7a2f7ecdf98212a2a7f9eec399a0e566c20d8；native同根62241a8a，旧proof输入集=/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/onchain-arbitrage-research-b5afe3/ops/c2/liq/t464-smoke-readonly-complete-inputs-20261016T110531Z/stage/package/bootstrap-evidence（dc3f/逻辑7d36，nonce319）。只是源schema/历史证据参考，不能修改/伪造新nonce；previous_proof链60ad与旧7d36的ab33差异须原程序实核，不混。
真实11行ledger/receipt/公开submit结果=/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/onchain-arbitrage-research-b5afe3/ops/c2/liq/t502-smoke-closeout-raw-intake-20261016T150213Z/original/runner_materials，ledger b1a090720174fb1b90ad14b037f78b94d66cb78bfe28be4843be5278f3b5d41a；末seq10 fee665544816000/nonce320/env70810646466000，余额1797424455911195。tx0x9c9d30546c070583f5819cf2c942d00a60305076f00f0fa496a2fce0c65798bf/N90160518/status0。先复用已核raw，不重复请求已满足来源。CREATE与前日历史已旧proof原证，不从未知猜。
R3冻结候选=/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-t447-minimal-sender-r3-rebase-bridge-20261016T101012Z/evidence-t500-20261016T145619Z/candidate-r3-native62241-20261016T145619Z，SOURCE35/0e042112，src/arb_runtime_adapter.py require_current_native_daily_proof。只读导入和合成副本验证，禁止invoke sender CLI/send_once、读真实signer、借scope标志绕闸。

## 实施只读
1. 确认原程序schema与真实来源需求，先列最小请求表。自家家庭归档优先，Ohio有历史状态剪枝不要盲反复（T497 N/N-1历史balance已报不可用）。只自家端点，最多48 logical RPC/≤2rps/单2MiB/总64MiB本单自限，超停；节点执行层age>30s或sync!=false暂停，60s复核连续2正常恢复，15min终止。0官方RPC/feed。用已有SSH入口(实盘ubuntu@18.188.1.151只路径~/.ssh/aws-rh.pem；AMD既有alias自行读非敏感SSH主机配置不得扫秘密/全环境)，复用ControlMaster。不在节点跑代码，重计算Mac外置或AMD/data2 nice10≤4G。
2. UTC日边界用canonical块号钉（当日首块前nonce/balance），本EOA实际tx按所在块timestamp归日；从真实raw输入算，不手工填fee/nonce/前日累计为便利值。原程序仍0改动，所有requiredlegacy/source文件按真实SHA封，不补空0、UNKNOWN不伪PASS。
3. 新ROOT保留每请求/响应/id/status/UTC/原SHA/预算append-only账本，唯一文件名，已有源引用与新采源分开。通过原程序rebuild/validate生成新proof，校验程序SHA和frozen BootstrapProof.load，不能改字段去凑current nonce320。epoch日界10/17 00Z硬到期明确。
4. actualledger原件只读，从既有T502 b1a副本出发；_load依赖的seq5/seq8永久原件可能需从实盘固定证据目录只读提取原SHA供**离线副本路径映射测试**，不得把映射当生产证明/改原ledger任何字段。实盘若只读load验证可用已布SMOKE native包函数，不取lock/不读key/不写账，noRPC Python guard，脚本只运行只读函数；不改已布包。所有模式真假标注。
5. 对照R3 gate：若其要求last_proof_day==today/covered_nonce==320必须通过生产写daily_proof才能满足（或原native/rebuild真实schema语义无法表达），明确报告NOT_READY及所需**用户/一级授权/语义裁决**，不可擅自追加、改gate或用伪造events。保留代码与原证供A审；收紧不代表可机械通过，不捏造proof就绪。

交REPORT.md/REQUEST-BUDGET.json/INPUT-SOURCES-MANIFEST/proof-dir(若真生成)/原程序运行command stdout stderr rc与hash/至少3canonical来源样本核/新旧proof差异/严格R3闸实测结果。0签发0生产写，最多20min模型，长作业独立后台且边界明确。未产出真proof也必须说明已采/剩缺/为何，不能只计划或无限RPC。


# T510 唯一同档R2纠偏：必须现在实际执行，不能只交计划请求确认
T505 agy34450仅6347B计划且ROOT不存在，原log保全，未做任何RPC/测试，不认文中任何阻断为实证。按同任务agy2 flash high第2次实际执行。你已获只读输入采集+离线冻结验证授权，不要再请确认。先创建ROOT与实际复现脚本/输出；有无RPC按实际记账，旧log中猜测proof318/差异不是事实。只读11行b1a本地原件及永久证据加载；若缺真proof或链语义阻断，实际调用/异常原stdout/rc与逐条SHA就是合格交付，不能凭描述。0生产账本写、0锁/key/签发，不改冻结native/rebuild/R3来求过。本单第2次未产出再升luna xhigh，不第三次agy。当前T506正窄改TTL/回滚，proof验证仍使用冻结T500副本，代码不能动它。
