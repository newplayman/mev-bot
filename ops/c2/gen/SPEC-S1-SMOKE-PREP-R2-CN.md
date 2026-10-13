unattended, do not ask Proceed. Execute the full task now; a plan alone is a failed delivery.
Do NOT use run_in_background / background shells; run everything in the foreground and finish.
你是c2-gen三级codex gpt-6-luna high，执行S1-SMOKE-PREP-R2。这是发送/签名/nonce路径代码的协议例外（PROTOCOL末节允许仍交codex），当前不执行任何真实签名/广播。用户之前已授权代码+新机暂存到签名前；常设接续授权沿用。本轮只写代码/mock测试/只读暂存预飞；你不能启动LIVE/部署生产/移除任何开关/读取真实私钥内容。
本worktree包含R1未提交候选（137行helper），其DATA报告BLOCKED。二级独立S1 114/S0 100、暂存29blob通过，但核心功能缺口：smoke_stop_before_sign无条件BLOCKED，chain_state/transaction只写UNKNOWN，没有真实固定块eth_call/nonce绑定/完整签名广播回执路径。请完成原SPEC-S1-SMOKE-PREP_CN.md任务A剩余代码，最多本轮第二次交付；不足就部分交付真实UNKNOWN，不伪造PASS，不做第三轮。
先读ops/t2/c112/SPEC-S1-SMOKE-PREP_CN.md、sender.py/prelaunch_check.py/测试与DATA_R1/REPORT-S1-SMOKE-PREP.md。不要通读仓库，不派下级，不git commit。
新证据与修订边界：
1. 正确配置候选是新机~/base/c112/repo/tools/base_liq/sender/s1_config.live.json，SHA25695628b0c7512412c2b77b43386a330371532b44d77e60e05e226451c53f6c756；contract0x67d8300Eb619e2199D1b1FF3B90E3bbc19f78DaF、chainId8453、live=false、daily_gas_limit_usd4、work_dir~/base/c112-s1。~/base/c112-s1/config.json不存在；c112-s1/repo/...live配置为零合约不可用。候选实际运行用途未证，不写“已投产”。只读这些生产配置与账本，不改变live/gas/stop，不打印整份配置（端点可能含token），只按允许字段输出。
2. 冒烟R1 mainnet.base.org首个eth_chainId HTTP403无响应体；OBS修订探针新机普通方法在https://base-rpc.publicnode.com与https://base.drpc.org共12/12 HTTP200。publicnode eth_getTransactionReceipt对最新也archive403，应用getBlockReceipts(固定block)+drpc回退读取未来收据；historical getLogs公共节点有窗口，禁止key2/Alchemy/付费RPC。RPC选型并入OBS报告，但不说已“证明两个403不同源”。
3. 首先实现可以完整取证的--smoke --stop-before-sign：所有发送前闸明确PASS/FAIL/UNKNOWN，实际固定块读取chainId/owner/codehash/nonce latest与pending/balance/实时ETHUSD/健康仓位和exact eth_call revert0xddeb79ba/费用含Base L1数据费。复用正式calldata构造、nonce和费用/账本校验函数；不另造绕过发送闸的stub。可以将读数据与签名/广播拆为明确阶段，停止模式不得实例化任何会先读key的旧构造器，也不得读真实key内容或调用签名函数。真实生产账本只读，空/缺账本的初始状态需有可核验“sender未启用”证据，不能自行空账本全PASS；未知=UNKNOWN。
4. 实现未来--smoke完整路径代码，与正式发送共用签名/nonce/广播/回执与fees/attempts/results/日闸/止损核算函数，仅跳过利润/minProfit/深度三类收益闸。必须保留发行方地址安全策略、approved30market、chainId、nonce连续、owner/codehash/LIVE_STOP/余额≥$40/累计−$10止损/日闸及明确单轮用户授权闸。未有真实当轮冒烟审批，不得仅--smoke就能签发；stop-before-sign可以采集所有只读证据，但审批/LIVE=false应标NOT_ARMED或真实FAIL，区分只读预飞通过与实际发送未放行。当前任务绝不带任何真实发送审批参数运行，仅mock测试覆盖未来路径。
5. 硬限常量每轮3笔（跨重启同一轮也不能绕）、tip0.001gwei、maxFee≤0.05gwei、gasLimit200000、单笔≤$0.03/累计≤$0.10，含L1data fee；UNKNOWN价格/费率不能置0；nonce/balance/fee/quote state均固定块和当前pending一致，签名前重新核预验证，不假定健康一直不变。status0/gasUsed<130k/预期revert才早退OK；receipt没有selector原生字段，明确可靠同块/txindex重放或trace核验，取不到即停，不能用latest回放假证明。status1/其他selector/超费/超时/账不平立即停止，未来异常可以写已配置stop路径，但本任务不得真实触发生产写入。
6. 若配置提供更低gas预算，不得悄悄按常量调高（普通有效上限min(config,$20)，崩盘≤$30合计≤$50）；不得修改生产$4为$20。与初始P7v5常量上限一致，$40/−$10保持不变。写明现有资金与live=false/下限配置的真实限制。
7. Mock测试覆盖所有关键闸通过/失败、selector三种结果、未知L1fee/价格、nonce不一致、错误codehash/owner/chainId、LIVE_STOP/余额/止损/日闸/3笔限与授权、意外status1/回执或replay失败、账目不平；证明停止模式不读私钥且无签名/广播，缺配置错误返回结构化FAIL，不能用traceback充当PASS。全量unittest与S0pytest忽略G4/G5，-p no:cacheprovider，原106/114不得削弱；本地构建产物复用DATA_R1/foundry-out（不复制大量缓存/重构建），TMPDIR外置。
8. 新机只创建~/base/c112-s1-stage-r2-<UTC>/，上传候选文件及依赖/manifest，比对blob；不能覆盖~/base/c112-s1、~/base/c112/repo，不动PIDs438283/2133741/908277，不读key内容，只stat权限。只读演练请求≤50（含重试/prelaunch/定价/receipt）串行≤1rps，无需重做已证固定源码编译；先核prelaunch成本请求数，预算超了就部分取证，不砍闸造PASS。RPC只用上述免费端点；无eth_send*/签名RPC/付费，遇403保存脱敏方法和响应体分类，不换IP/代理/身份。主机上其他observer/S0负荷不能被你压住。
9. 交工作树ops/t2/c112/REPORT-S1-SMOKE-PREP-R2.md ≤40行及DATA副本、授权原文草稿（未审/不得执行；有FAIL/UNKNOWN不能给可直接开批版本），附完整blob/测试尾行/raw日志/真实交易字段和闸输出/生产nonce余额pricecodehash/configSHA/请求计数；change.patch、gitstatus、changedfiles包含新增文件。不提交、不改ART，二级验收合入后重钉最终blob。不能把候选stage称生产部署。
10. 硬线：不碰18.191.158.48节点或~/rh/官方feed/路由，真钱/私钥内容/桥/生产服务/开关均禁止；不删除文件目录、不rm/reset/forcepush/改其他分支。Mac≤300MB，临时原始数据只外置DATA/TMPDIR。最多90min完整执行，最终用[DONE]/[BLOCKED]并区分代码完成与只读预飞/真实发送授权；不足两轮后部分接受，不无限返修。

WORKTREE: /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-gen-s1-smoke-prep-luna-20261013
DATA: /Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/s1-smoke-prep-r2-20261013
DATA_R1: /Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/s1-smoke-prep-luna-20261013
注册表固定快照: /Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/p7v3/collateral_registry.live_snapshot.json
OBS探针证据: /Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/observer-stall-r2-20261013/new_host_smoke_probe.jsonl
TMPDIR: /Volumes/My Passport/Local-Migrations/codex-t2/tmp
