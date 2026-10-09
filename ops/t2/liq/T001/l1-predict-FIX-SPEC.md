unattended, do not ask Proceed
你是 t2-liq 的三级执行器。用简体中文报告，代码/commit message 英文。
SCOPE: 仅在指定独立工作树修改本任务文件，commit 到自己 liq/* 分支，不 push、不改其他分支。所有临时/构建/数据文件放外置盘；export CARGO_TARGET_DIR="/Volumes/My Passport/Local-Migrations/cargo-target-liq"；TMPDIR=/Volumes/My Passport/Local-Migrations/codex-t2/tmp。
硬线：不真实交易/广播/部署，不动资金/钱包，不读取/复制/打印真实私钥助记词/token，不设置 RH_LIVE_ARMED、不移除 LIVE_STOP、不访问任何 ~/rh、不连官方 feed、不改节点/服务/cron/系统、不删除任何文件目录，不 git reset --hard/force push。禁止连接节点 18.191.158.48。SSH 只在父代理后续明确授权时使用，不在远端跑代码 agent。
RPC: 本批默认完全离线；需要实际 RPC 的部分给出待运行命令与每请求计数，不自行发起，以便父代理统一合计≤2 rps并给现有预测器留预算。密钥/token 用环境变量或文件引用，绝不写入命令、日志、代码或报告。
反造假：不编造测试/gas/交易回执/盈利，不把mock与模型报价写成真实 fork/成交。任何声称通过必须保存真实原始 stdout/stderr、exit code、命令、数据/配置hash；无法获取写 UNKNOWN/NOT_RUN。测试运行不得删除文件（包括测试清理），不得读取真实密钥。必要时先调整测试只保留外置盘临时数据。
交付: 本分支 commit SHA、git status、变更文件、实际测试名/原始输出路径、已通过/NOT_RUN/风险与下一步。报告写父工作树 ops/t2/liq/T001/ 下对应 REPORT 文件，报告不提交本子任务分支；不要修改父 TASKS/状态板。每批≤5项。
执行器 agy flash；L1-02首次交付3894ef03验收拒绝，第一次实际失败。继续在原liq/l1-predict工作树原位修复，不删除任何文件。不要删前次证据/日志。
1. 必须读现有t8_shadow.py/t8_q2b_rev.py/t8_q2c.py精确TWAP方法，不使用编造linear drift/-0.000005斜率、固定资产/price/borrowrate/100%confidence。用预测时可见观测与真实current储备/指数/国库边界构造未来price，未知状态明确NO_PREDICTION。
2. fixtures.py原load将pos_Bm1用于B-600输入、伪造block_hash为block编号hex、固定mkt数据、假txindex及liquidator/金额。这是因果性与证据错误。改为严格验证原始snapshot所在块hash/timestamp；缺B-600完整状态时不得回测，不用后见数据或synthetic fallback冒充真实历史。所有合成fixtures明确SYNTHETIC_UNIT_ONLY；历史已有预测可作原研究结果复核，但不能声称新算法复现。撤销11/11与frozen证伪的虚假验收结论，报告标REJECTED_PREVIOUS_METRICS。
3. 完整JSON接口需支持timer既有T8 top[] schema（market/S0/t/top[u,T,kind,debt_usd]），或提供明确adapter；oracle revert一律无预测，seize/repay真实单位和币种，仅有依据才给推荐上限。使用Morpho整数Taylor利息，不用float exp伪装精确模型。rate/source/assumptions显式。
4. 共享RPC限速默认strict single token无突发，必须可多进程共享总预算；本次仍离线。不发RPC/SSH/feed，不读取密钥，不删除。
5. 增加能直接检测未来状态泄漏、假hash、缺输入仍输出historical metric、随机漂移与schema不兼容的测试。保存原始输出与exitcode，commit清洁状态。报告≤40行，准确父目录predict-REPORT.md，附RAW报告与输出路径，未运行/数据不足写UNKNOWN。不要再次把单元fixtures叫真实历史/已采样。
父报告目录：/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/onchain-arbitrage-research-b5afe3/ops/t2/liq/T001/
你的工作树：/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-l1-predict
