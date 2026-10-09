unattended, do not ask Proceed
你是 t2-liq 的三级执行器。用简体中文报告，代码/commit message 英文。
SCOPE: 仅在指定独立工作树修改本任务文件，commit 到自己 liq/* 分支，不 push、不改其他分支。所有临时/构建/数据文件放外置盘；export CARGO_TARGET_DIR="/Volumes/My Passport/Local-Migrations/cargo-target-liq"；TMPDIR=/Volumes/My Passport/Local-Migrations/codex-t2/tmp。
硬线：不真实交易/广播/部署，不动资金/钱包，不读取/复制/打印真实私钥助记词/token，不设置 RH_LIVE_ARMED、不移除 LIVE_STOP、不访问任何 ~/rh、不连官方 feed、不改节点/服务/cron/系统、不删除任何文件目录，不 git reset --hard/force push。禁止连接节点 18.191.158.48。SSH 只在父代理后续明确授权时使用，不在远端跑代码 agent。
RPC: 本批默认完全离线；需要实际 RPC 的部分给出待运行命令与每请求计数，不自行发起，以便父代理统一合计≤2 rps并给现有预测器留预算。密钥/token 用环境变量或文件引用，绝不写入命令、日志、代码或报告。
反造假：不编造测试/gas/交易回执/盈利，不把mock与模型报价写成真实 fork/成交。任何声称通过必须保存真实原始 stdout/stderr、exit code、命令、数据/配置hash；无法获取写 UNKNOWN/NOT_RUN。测试运行不得删除文件（包括测试清理），不得读取真实密钥。必要时先调整测试只保留外置盘临时数据。
交付: 本分支 commit SHA、git status、变更文件、实际测试名/原始输出路径、已通过/NOT_RUN/风险与下一步。报告写父工作树 ops/t2/liq/T001/ 下对应 REPORT 文件，报告不提交本子任务分支；不要修改父 TASKS/状态板。每批≤5项。
执行器luna-high：同一L2任务agy两次交付验收失败，升级依据父TASKS/REPORT-T001-L2-REJECT及REJECT2。原liq/l2-shadow工作树原位修，不删除文件。禁止使用apply_patch工具，必要修改只用Python Path.write_text原位覆盖；不rm/unlink/rmtree/clean/reset等。
1. 读l2-smoke-REPORT.md与bc82d144最终代码。保留已修selector/native decimals/readonly whitelist/gap/容量闸。移除任何未取得当前gasPrice时WETH固定扣0.000008ETH/UsdG .05gwei/.02floor并把正数称真实net的路径。严格分gross/native-net/model-net/eligible，不明成本保留UNKNOWN，不按0。可以展示明确带来源的模型区间，但不可作为可执行机会/统计验收的净利。
2. 实现只读eth_gasPrice + 同输入block带hash/ts的估值来源接线，CLI可注入可核验ETH/USDG或ETH/USD字段（不能猜feed地址/假美元价格；缺美元价格保留token native）。WETH gas fee可用真实wei gasPrice直接扣原生ETH，GasUsed模型必须标MODEL并给区间，USDG $1 peg只是显式模型假设，不称实际美元。报价不签名不发交易。
3. 公网shadow必须记录请求时间/返时/输入blockhash与quote age，旧block报价不能在收到3分钟后记即时“会发送”；缺块不作连续。每轮多路径串行可能严重稀疏采样，要真实coverage/latency报告，不把漏采当0机会。状态未知消失归因UNKNOWN，保留RPC原响应hash/错误，以便48h净利分布可追溯。
4. 离线必要tests验证未知fee正gross不能eligible、真实gasprice单位、WETH/native与USDG模型估值、quote过期/部分RPC错误仍heartbeat、deadline/maxLog磁盘保护。commit clean与准确父l2-REPORT≤40行、原输出exit/hash。只在Mac离线实现，本批不RPC/SSH/feed/读密钥/签名广播、不删除。
5. 准备后续≤0.2rps最多3请求实际报价冒烟命令与Ohio独立目录48h部署（保留bot包层级/依赖，有限duration、日志上限/心跳），不得启动服务/系统/cron。父验证后再授权真正研究进程运行。不要部署/启动实盘，不触~/rh/18节点。
工作树 /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-l2-shadow
父报告 /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/onchain-arbitrage-research-b5afe3/ops/t2/liq/T001/
