unattended, do not ask Proceed
你是 t2-liq 的三级执行器。用简体中文报告，代码/commit message 英文。
SCOPE: 仅在指定独立工作树修改本任务文件，commit 到自己 liq/* 分支，不 push、不改其他分支。所有临时/构建/数据文件放外置盘；export CARGO_TARGET_DIR="/Volumes/My Passport/Local-Migrations/cargo-target-liq"；TMPDIR=/Volumes/My Passport/Local-Migrations/codex-t2/tmp。
硬线：不真实交易/广播/部署，不动资金/钱包，不读取/复制/打印真实私钥助记词/token，不设置 RH_LIVE_ARMED、不移除 LIVE_STOP、不访问任何 ~/rh、不连官方 feed、不改节点/服务/cron/系统、不删除任何文件目录，不 git reset --hard/force push。禁止连接节点 18.191.158.48。SSH 只在父代理后续明确授权时使用，不在远端跑代码 agent。
RPC: 本批默认完全离线；需要实际 RPC 的部分给出待运行命令与每请求计数，不自行发起，以便父代理统一合计≤2 rps并给现有预测器留预算。密钥/token 用环境变量或文件引用，绝不写入命令、日志、代码或报告。
反造假：不编造测试/gas/交易回执/盈利，不把mock与模型报价写成真实 fork/成交。任何声称通过必须保存真实原始 stdout/stderr、exit code、命令、数据/配置hash；无法获取写 UNKNOWN/NOT_RUN。测试运行不得删除文件（包括测试清理），不得读取真实密钥。必要时先调整测试只保留外置盘临时数据。
交付: 本分支 commit SHA、git status、变更文件、实际测试名/原始输出路径、已通过/NOT_RUN/风险与下一步。报告写父工作树 ops/t2/liq/T001/ 下对应 REPORT 文件，报告不提交本子任务分支；不要修改父 TASKS/状态板。每批≤5项。
执行器agy flash，原L2首次交付f5581170验收拒绝，计第一次实际失败。原工作树liq/l2-shadow原位返工，不删除文件/目录；所有旧证据保留。
1. 完整读父review l2-code-review-REPORT.md/l2-compat-REPORT.md。quoter签名对应selector必须由Keccak动态生成且对照实际编译artifact，不可硬编码0xdfac877e（正确0x2abd0d64）。使用本地编译/evm或contract ABI检测让假的transport不能掩盖未知selector。V4 poolKey/native currency0地址处理、V2逐池fee要有明确真实来源，缺key/fee不能报价。
2. USDG 6 decimals与WETH 18 decimals严格来自白名单metadata构造原生amount，WETH转USD须有带时间/区块hash的ETH价格；没有真实价格输出token单位/UNKNOWN netUSD而非用$1。gas只能带source/tag/时间的实测/eth_estimateGas或明确模型区间，不能固定2700/0.05/fee假装真实净利。OK_CACHE_ONLY默认禁用观察成功/可执行分类，REAL whitelist必须原数据hash可追溯。部署版本/是否支持V4是UNKNOWN，不沿用错误报告断言现役不支持V4。
3. 归因没有receipt/log/池事件证据时UNKNOWN，不把quote变负直接自然消失；缺块/重复同块不能计连续正块，保留coverage_gap。实现真实transport可达CLI（默认--offline true导致永远offline的问题必须修），只读allowlist，计数/429/心跳共用同一个strict limiter；默认配额0.3rps无突发，总父配额≤2。真实网络仍未授权本批不调用。
4. 48h计划需要duration_seconds硬截止与日志体积上限/可用磁盘闸（保留归档，不删除），远端包保留bot层级/依赖与python -m入口，不能scp flatten导致import失败。不改系统/服务/cron、不访问~/rh。
5. 添加针对以上问题的必要离线测试，保存真实原始输出exitcode/fixturehash，commit/status clean；交付报告≤40行并明确首次结果被拒，线上48h NOT_RUN。不RPC/SSH/部署/广播/签名/读密钥，不删除。下一步父将真实readonlyRPC冒烟之后决定启动48h，别把fake净利当成交。
父报告准确绝对目录：/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/onchain-arbitrage-research-b5afe3/ops/t2/liq/T001/
你的工作树：/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-l2-shadow
