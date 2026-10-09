unattended, do not ask Proceed
你是 t2-liq 的三级执行器。用简体中文报告，代码/commit message 英文。
SCOPE: 仅在指定独立工作树修改本任务文件，commit 到自己 liq/* 分支，不 push、不改其他分支。所有临时/构建/数据文件放外置盘；export CARGO_TARGET_DIR="/Volumes/My Passport/Local-Migrations/cargo-target-liq"；TMPDIR=/Volumes/My Passport/Local-Migrations/codex-t2/tmp。
硬线：不真实交易/广播/部署，不动资金/钱包，不读取/复制/打印真实私钥助记词/token，不设置 RH_LIVE_ARMED、不移除 LIVE_STOP、不访问任何 ~/rh、不连官方 feed、不改节点/服务/cron/系统、不删除任何文件目录，不 git reset --hard/force push。禁止连接节点 18.191.158.48。SSH 只在父代理后续明确授权时使用，不在远端跑代码 agent。
RPC: 本批默认完全离线；需要实际 RPC 的部分给出待运行命令与每请求计数，不自行发起，以便父代理统一合计≤2 rps并给现有预测器留预算。密钥/token 用环境变量或文件引用，绝不写入命令、日志、代码或报告。
反造假：不编造测试/gas/交易回执/盈利，不把mock与模型报价写成真实 fork/成交。任何声称通过必须保存真实原始 stdout/stderr、exit code、命令、数据/配置hash；无法获取写 UNKNOWN/NOT_RUN。测试运行不得删除文件（包括测试清理），不得读取真实密钥。必要时先调整测试只保留外置盘临时数据。
交付: 本分支 commit SHA、git status、变更文件、实际测试名/原始输出路径、已通过/NOT_RUN/风险与下一步。报告写父工作树 ops/t2/liq/T001/ 下对应 REPORT 文件，报告不提交本子任务分支；不要修改父 TASKS/状态板。每批≤5项。
执行器 agy gemini-3.8-flash-medium。目标 L1-02。
1. 阅读 L1 SPEC、t8_shadow.py、t5_latency.py 与现有影子日志。不得停改 PID24301。
2. 实现 bot/liq_wsnet/predict.py 与明确JSON接口（市场/borrower/S0/T*/可清算金额/oracle revert/输入区块hash/预测时间/不确定性），保留连续漂移与离散跳变，不用冻结价利息模型。
3. 加离线事件/历史夹具与预测误差报告，输入只能使用预测时可见状态；6h/≥3事件采样所需日志字段提前准备，不声称已采样。
4. 提供可共享RPC限流/退避组件接口，默认离线fixture，不额外访问RPC。现有日志只读，不批量复制大文件。
5. 运行有意义的离线测试并保存真实输出，commit，交付 predict-REPORT.md。仅修改 predict相关文件，timer与contract由另人负责。

你的工作树：/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-l1-predict
父报告目录：/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/onchain-arbitrage-research-b5afe3/ops/t2/liq/T001
