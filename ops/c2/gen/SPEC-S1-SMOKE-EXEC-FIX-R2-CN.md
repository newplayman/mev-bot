unattended, do not ask Proceed. Execute the full task now; a plan alone is a failed delivery.
Do NOT use run_in_background / background shells; run everything in the foreground and finish.
你是c2-gen三级codex gpt-6-luna high（发送/签名/nonce代码例外）。S1-SMOKE-EXEC-V1第二轮本地返修，不是旧SMOKE-PREP第三轮。只本地代码与mock/现存artifact核实；绝不网络/SSH/RPC/签名真实key/广播/生产写。60min，不能再花已耗尽100任务预算。
范围仅tools/base_liq/sender/sender.py、prelaunch_check.py与两个test文件，候选4M在本worktree，原baseline9f6d5eb9。先读DATA_REVIEW报告、原spec与本spec明确纠正，不通读仓库，不派下级。其他文件不改，不gitcommit。报告DATA/REPORT-S1-SMOKE-EXEC-FIX-R2.md<=35行+patch/blobSHA/测试raw；两轮仍不足就部分接受/UNKNOWN，不第三轮同spec。
二级已核的具体返修：
1) sender.py:510-515 statuses仅排除approval，但signing/broadcast设NOT_REACHED，导致技术预飞永远BLOCKED。区分技术闸与尚未执行的阶段，所有技术闸仍必须实测PASS；新增全技术PASS且NOT_ARMED的正例与每项UNKNOWN/FAIL的反例，stop-before-sign绝不loadkey/签名/广播。
2) :263 hard_filters无条件拒pausable_or_blacklist、proxy仅issuer非空，未共用P7v5 collateral_policy。按已批固定registry真实30市场/完整发行方地址共用静态安全policy；cbBTC/weETH已放宽，未知issuer/fee-on-transfer/rebasing/hooks仍拒。真实30数据做参数矩阵至少验证静态闸30/30，不构造假全部健康。
3) 两个RPC client每次计数从0，未共享一次性budget。新增可指定stage-local持久共享budget（含失败/重试，所有prelaunch+pin+健康+fee合计100，串行<=1rps）及只读审计counter，原budget已超过100则不得重启绕过/自动新建ID开额。当前原任务无RPC授权余额：本轮只mock独立测试路径，任何真实RPC调用都禁止。原报告152低报：worker.log原JSON4次12加ledgerfinal12+dRPC58，已证下限118，PublicNode58推算总176、精确完整账UNKNOWN。报告必须更正不写精确152。
4) 真实未来smoke与普通发送共用路径维持；同轮3笔跨重启、累计费用$0.10/单笔$0.03、生产cfg较低$4/余额40/止损-10/nonce冲突/stop仍保留。round ID随外部当轮授权钉死，已有同轮账本不可初始化为0；默认/换ID不能复用同一已锁定审批轮次。CLI approval flag只是操作者确认载体，真实用户当轮授权由二级纪律在外部验证；不要发明密码/签名审批系统或声称代码可鉴定聊天用户，不把该布尔参数本身当可证明漏洞。
5) 初始账本证明:484-504只信evidence_sha非空，需原本地证据路径/哈希内容一致与当前pinned nonce/deploy tx匹配。首次证明与已有真实账本状态分开；生产文件缺失不能fake0；已有可核ledger允许跨restart继续同轮，不要求永远nonce1或重新初始账本PASS。仅stage测试初始化，不能写生产。fake audit/空SHA/路径不符必须BLOCKED。真实链上初始audit证据不完整仍UNKNOWN，不增加RPC。
6) pinned preflight真实calldata/nonce/to/value/chain/gas/tip/maxFee和费用要与签名前最终交易一致，禁止只验证block然后签不同calldata；任何改字段须拒绝/重新有预算预飞（当前禁新预飞）。发送/receipt使用已选免费publicnode+drpc回退，publicnode单receipt403必须drpc或blockreceipts回退，不能重现OBS首触发死路；回执与pinned txindex trace真实性/必要字段保持fail-closed，无可靠trace=stop。
7) 全技术PASS不能因尚未签发被判FAIL，但status1/费用未知或超/nonce不一致/对账不平/未知selector/15块未收到receipt均future代码停后续。当前只mock，不load真实key；receipt l1Fee/effectiveGasPrice required保持，不默认0放行。明确15块等待与15确认区别，按原smoke规格15块未确认则停（不要无依据增加要求或误导）。
8) 无真实候选的事实是输入文件inputs.no-current-opportunity.jsonl为空，不证明30市场无健康仓位；本轮可实现本地候选选取（只存量已录observer/30registry，数据过期就UNKNOWN），不能伪造实际selector/L1实测PASS。codehash/L1 fee/ledger三项全PASS才可给一级拟原文，本轮没有实际RPC所以不得声称新预飞PASS。
9) 全量124覆盖不减+S0100，有意义新增complete技术PASS/30matrix/budget跨process失败也计/同round跨restart/初始化证明伪造/签前字段漂移拒/receipt publicnode403回退/nonce冲突与所有未知三项拒。轻量测试<300MB，所有缓存/raw外置。source/test SHA原5b167efd/1ce8bd25/afcee825/30416293，改后新SHA，报告明确生产与stage未再动，无可执行授权。
硬线：不真实交易资金钱包私钥/桥/key2/生产启停配置stop/删除resetforcepush/节点18.191.158.48或~/rh/路由器。只使用本地mock，不能调用部署/发送CLI。
WORKTREE: /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-gen-s1-smoke-execution-v1-20261013
DATA: /Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/s1-smoke-exec-fix-r2-20261013
DATA_SOURCE: /Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/s1-smoke-exec-v1-20261013
DATA_REVIEW: /Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/s1-smoke-exec-review-20261013
FIXED_REGISTRY: /Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/p7v3/collateral_registry.live_snapshot.json
