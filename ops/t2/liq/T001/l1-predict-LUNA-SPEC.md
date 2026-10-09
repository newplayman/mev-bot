unattended, do not ask Proceed
你是 t2-liq 的三级执行器。用简体中文报告，代码/commit message 英文。
SCOPE: 仅在指定独立工作树修改本任务文件，commit 到自己 liq/* 分支，不 push、不改其他分支。所有临时/构建/数据文件放外置盘；export CARGO_TARGET_DIR="/Volumes/My Passport/Local-Migrations/cargo-target-liq"；TMPDIR=/Volumes/My Passport/Local-Migrations/codex-t2/tmp。
硬线：不真实交易/广播/部署，不动资金/钱包，不读取/复制/打印真实私钥助记词/token，不设置 RH_LIVE_ARMED、不移除 LIVE_STOP、不访问任何 ~/rh、不连官方 feed、不改节点/服务/cron/系统、不删除任何文件目录，不 git reset --hard/force push。禁止连接节点 18.191.158.48。SSH 只在父代理后续明确授权时使用，不在远端跑代码 agent。
RPC: 本批默认完全离线；需要实际 RPC 的部分给出待运行命令与每请求计数，不自行发起，以便父代理统一合计≤2 rps并给现有预测器留预算。密钥/token 用环境变量或文件引用，绝不写入命令、日志、代码或报告。
反造假：不编造测试/gas/交易回执/盈利，不把mock与模型报价写成真实 fork/成交。任何声称通过必须保存真实原始 stdout/stderr、exit code、命令、数据/配置hash；无法获取写 UNKNOWN/NOT_RUN。测试运行不得删除文件（包括测试清理），不得读取真实密钥。必要时先调整测试只保留外置盘临时数据。
交付: 本分支 commit SHA、git status、变更文件、实际测试名/原始输出路径、已通过/NOT_RUN/风险与下一步。报告写父工作树 ops/t2/liq/T001/ 下对应 REPORT 文件，报告不提交本子任务分支；不要修改父 TASKS/状态板。每批≤5项。
执行器 codex luna high；同一预测任务agy两次验收失败，允许升级，失败记录在父TASKS/REPORT-T001-PREDICT-REJECT及REJECT2。继续原liq/l1-predict分支，原位修改，禁止删除任何文件。
1. 读父T001/predict-review-REPORT.md与现有T8脚本。c2569bb5的历史伪指标已撤销、integer Taylor与T8接口可保留；不要重写全部架构或新增泛化安全装饰。必须修curve覆盖：价格分段插值沿用原t8_shadow，在末点之后返回UNKNOWN，不持末价预测未来；预测horizon截断curve末点，按各段检查首次健康翻转（不能只检查大horizon终点）。缺未来点不能宣称safe_in_horizon/实际T*。
2. future_points只能来自固定input block状态下的price_at time override/可审计计算，不读未来链状态；保存input block hash/ts、method/request参数/provenance，与snapshot记录绑定。fixture hash语法不叫链上验证；m600字段齐全/非空/类型/时间/块号/引用来源要严格校验，否则拒绝历史回放。真实历史评估仍允许NOT_RUN，不虚造collector或数据。
3. 处理oracle任一必要点revert/None，预测必须明确标局部不确定/无预测而不是空top假健康。确认timer schema与原始amount/units，LLTV/LIF数学来源与推荐规模不得硬编码假池深。
4. 加能直接抓末点之外冻结价触发、非单调多segment翻转、缺future点、伪provenance/空m600的必要测试；运行真正输出保存exitcode，不删除临时或他人文件。
5. commit/status clean，报告准确父目录predict-REPORT.md≤40行，明确两个失败修复结果与当前剩余NOT_RUN。完全离线，不RPC/SSH/feed/签名广播，不读密钥。任务以最小可核实修复为先，不要编造历史预测准确率。
工作树 /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-l1-predict
父报告 /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/onchain-arbitrage-research-b5afe3/ops/t2/liq/T001/
