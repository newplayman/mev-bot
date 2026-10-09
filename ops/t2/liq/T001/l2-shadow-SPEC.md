unattended, do not ask Proceed
你是 t2-liq 的三级执行器。用简体中文报告，代码/commit message 英文。
SCOPE: 仅在指定独立工作树修改本任务文件，commit 到自己 liq/* 分支，不 push、不改其他分支。所有临时/构建/数据文件放外置盘；export CARGO_TARGET_DIR="/Volumes/My Passport/Local-Migrations/cargo-target-liq"；TMPDIR=/Volumes/My Passport/Local-Migrations/codex-t2/tmp。
硬线：不真实交易/广播/部署，不动资金/钱包，不读取/复制/打印真实私钥助记词/token，不设置 RH_LIVE_ARMED、不移除 LIVE_STOP、不访问任何 ~/rh、不连官方 feed、不改节点/服务/cron/系统、不删除任何文件目录，不 git reset --hard/force push。禁止连接节点 18.191.158.48。SSH 只在父代理后续明确授权时使用，不在远端跑代码 agent。
RPC: 本批默认完全离线；需要实际 RPC 的部分给出待运行命令与每请求计数，不自行发起，以便父代理统一合计≤2 rps并给现有预测器留预算。密钥/token 用环境变量或文件引用，绝不写入命令、日志、代码或报告。
反造假：不编造测试/gas/交易回执/盈利，不把mock与模型报价写成真实 fork/成交。任何声称通过必须保存真实原始 stdout/stderr、exit code、命令、数据/配置hash；无法获取写 UNKNOWN/NOT_RUN。测试运行不得删除文件（包括测试清理），不得读取真实密钥。必要时先调整测试只保留外置盘临时数据。
交付: 本分支 commit SHA、git status、变更文件、实际测试名/原始输出路径、已通过/NOT_RUN/风险与下一步。报告写父工作树 ops/t2/liq/T001/ 下对应 REPORT 文件，报告不提交本子任务分支；不要修改父 TASKS/状态板。每批≤5项。
执行器 agy gemini-3.8-flash-medium。目标 L2-01/02离线准备（优先级低于L1）。
1. 阅读 L2 SPEC、T9 Part B/T6 Q2、本地引用HANDOFF与状态板（外置盘 artifacts路径）；仅使用现有证据核对合约地址/池型，禁止SSH或访问~/rh。未知地址写UNKNOWN，不推定现合约支持V4。
2. 从本地T9原始精确报价与转账探针构造REAL白名单，排除NET税及STALE，OK_CACHE_ONLY须标证据不足；实现 bot/slow_arb/ 独立目录只读轮询与eth_call/state override，报价需有原始证据，不能伪造净利。
3. 心跳、连续正报价块数、规模/gas成本、后来被吃/自然消失/UNKNOWN归因、429退避与可共享总RPC预算≤2rps。绝不签名广播，不调用发送端点。离线测试允许fake transport，报告明确标签。
4. 给Ohio独立研究目录部署/48h运行方案与容量/保留上限，先离线交父验收，父再决定远端只读运行；不启动服务，不改系统/cron。
5. 运行必要离线测试，保存真实原始输出，commit并交付 l2-REPORT.md。L2不得占用L1编译与RPC预算，有冲突先暂停L2。

你的工作树：/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-l2-shadow
父报告目录：/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/onchain-arbitrage-research-b5afe3/ops/t2/liq/T001
