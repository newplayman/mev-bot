unattended, do not ask Proceed
你是 t2-liq 的三级执行器。用简体中文报告，代码/commit message 英文。
SCOPE: 仅在指定独立工作树修改本任务文件，commit 到自己 liq/* 分支，不 push、不改其他分支。所有临时/构建/数据文件放外置盘；export CARGO_TARGET_DIR="/Volumes/My Passport/Local-Migrations/cargo-target-liq"；TMPDIR=/Volumes/My Passport/Local-Migrations/codex-t2/tmp。
硬线：不真实交易/广播/部署，不动资金/钱包，不读取/复制/打印真实私钥助记词/token，不设置 RH_LIVE_ARMED、不移除 LIVE_STOP、不访问任何 ~/rh、不连官方 feed、不改节点/服务/cron/系统、不删除任何文件目录，不 git reset --hard/force push。禁止连接节点 18.191.158.48。SSH 只在父代理后续明确授权时使用，不在远端跑代码 agent。
RPC: 本批默认完全离线；需要实际 RPC 的部分给出待运行命令与每请求计数，不自行发起，以便父代理统一合计≤2 rps并给现有预测器留预算。密钥/token 用环境变量或文件引用，绝不写入命令、日志、代码或报告。
反造假：不编造测试/gas/交易回执/盈利，不把mock与模型报价写成真实 fork/成交。任何声称通过必须保存真实原始 stdout/stderr、exit code、命令、数据/配置hash；无法获取写 UNKNOWN/NOT_RUN。测试运行不得删除文件（包括测试清理），不得读取真实密钥。必要时先调整测试只保留外置盘临时数据。
交付: 本分支 commit SHA、git status、变更文件、实际测试名/原始输出路径、已通过/NOT_RUN/风险与下一步。报告写父工作树 ops/t2/liq/T001/ 下对应 REPORT 文件，报告不提交本子任务分支；不要修改父 TASKS/状态板。每批≤5项。
执行器 luna medium。目标 L1-04（与合约并行）。
1. 阅读 L1 SPEC 与 T8 §7，实施 bot/liq_wsnet/timer.py / safety.py 及零发送CLI，使用预测JSON接口，具体predict模块由他人实现不得改。
2. 实现事件K上限、每日gas预算默认$2、连续失败停机、LIVE_STOP fail-closed、nonce轮换与时间偏移参数、RPC总预算配置、事件日志（T*、ns时刻、模拟与真实标签、tx_index、对手及费用字段）。不生成任何真钱启动放行状态。
3. dry-run只用进程内随机一次性测试密钥，禁止读取真实密钥；完整构造/签名/预发送二次校验/intent后在网络广播前停止。广播端点必须结构性拦截并有测试证明；不要打印随机密钥。真实模式仅接受密钥文件引用接口，运行留用户授权，不自行执行。
4. 准备Ohio aarch64独立目录的6h观察命令/心跳与≥3事件验收脚本、首日现金流对账脚本。无需chrony系统改动，以现有时钟读偏移；不SSH、不部署或启动远端。
5. 保存真实离线测试命令输出/exit，commit；交付 timer-REPORT.md，C2/C3未运行写NOT_RUN。部署/充值命令未经零发送彩排只能草案，不能作为可执行交付。

你的工作树：/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-l1-timer
父报告目录：/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/onchain-arbitrage-research-b5afe3/ops/t2/liq/T001
