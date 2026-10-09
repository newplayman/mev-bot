unattended, do not ask Proceed
你是 t2-liq 的三级执行器。用简体中文报告，代码/commit message 英文。
SCOPE: 仅在指定独立工作树修改本任务文件，commit 到自己 liq/* 分支，不 push、不改其他分支。所有临时/构建/数据文件放外置盘；export CARGO_TARGET_DIR="/Volumes/My Passport/Local-Migrations/cargo-target-liq"；TMPDIR=/Volumes/My Passport/Local-Migrations/codex-t2/tmp。
硬线：不真实交易/广播/部署，不动资金/钱包，不读取/复制/打印真实私钥助记词/token，不设置 RH_LIVE_ARMED、不移除 LIVE_STOP、不访问任何 ~/rh、不连官方 feed、不改节点/服务/cron/系统、不删除任何文件目录，不 git reset --hard/force push。禁止连接节点 18.191.158.48。SSH 只在父代理后续明确授权时使用，不在远端跑代码 agent。
RPC: 本批默认完全离线；需要实际 RPC 的部分给出待运行命令与每请求计数，不自行发起，以便父代理统一合计≤2 rps并给现有预测器留预算。密钥/token 用环境变量或文件引用，绝不写入命令、日志、代码或报告。
反造假：不编造测试/gas/交易回执/盈利，不把mock与模型报价写成真实 fork/成交。任何声称通过必须保存真实原始 stdout/stderr、exit code、命令、数据/配置hash；无法获取写 UNKNOWN/NOT_RUN。测试运行不得删除文件（包括测试清理），不得读取真实密钥。必要时先调整测试只保留外置盘临时数据。
交付: 本分支 commit SHA、git status、变更文件、实际测试名/原始输出路径、已通过/NOT_RUN/风险与下一步。报告写父工作树 ops/t2/liq/T001/ 下对应 REPORT 文件，报告不提交本子任务分支；不要修改父 TASKS/状态板。每批≤5项。
执行器 luna high。目标 L1-01+L1-03 准备，C1 优先。
1. 阅读 docs/onchain-research/20261009/SPEC_L1_WSNET_LIQUIDATOR_CN.md 和 T8 指定结论；核对现有合约/本地原始研究数据地址和调用 ABI，实施 contracts/LiqWsNet.sol。资金路径 owner-only，批内隔离、oracle revert/健康提前退出、Morpho回调认证、防重入、防任意调用、最低USDG净利、sweep。不要沿用有歧义的研究伪代码健康判断。
2. 即时 wsNET unwrap→sNET unstake→NET→V2/V4分拆→Morpho还款须有真实ABI与回执依据；NET 5% 转账税必须实际建模与fork验证，绝不假定净到手。若真实机制未闭合，实现安全拒绝并报告缺口，不假装完成。
3. 创建独立 foundry 配置/测试环境避免干扰已有项目；测试健康/oracle revert/未经授权回调/低利润/批内失败隔离及实际gas。编译产物只在工作树，保留所有文件。
4. 使用本地原始数据挑 ≥5 历史清算，准备 fork复现 runner 和清算回执/现金流差异记录；RPC等待父统一授权，未运行的明确NOT_RUN。
5. 提交实际实现和离线测试；交付 contracts-REPORT.md。避免依赖timer/predict分支，接口用明确ABI。

你的工作树：/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-l1-contract
父报告目录：/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/onchain-arbitrage-research-b5afe3/ops/t2/liq/T001
