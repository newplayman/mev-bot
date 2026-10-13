unattended, do not ask Proceed. Execute the full task now; a plan alone is a failed delivery.
Do NOT use run_in_background / background shells; run everything in the foreground and finish.
你是c2-gen三级agy gemini-3.8-flash-medium。本单是C-OBS-STALL R2，修receipt真正触发点并统一冒烟只读RPC/配置选型。首版已验收退回，一级05:45Z指定下一轮medium，05:55Z新裁决明确receipt方案；不得自行升档或用codex，不派下级。
先读DATA_R1/REPORT-OBS-STALL.md（三级首稿，仅参考，首个根因判定已被纠正）、DATA_R1/new_host_first_stall.txt、u26d_first_stall.txt、源码与测试；C2_REPORTS/REPORT-OBS-STALL.md（真正验收结论），REPORT-C112-SMOKE-PREP-R1.md。不要通读仓库或列全机文件。
一级05:55Z裁决：publicnode最新块eth_getTransactionReceipt也403；eth_getBlockReceipts(latest)200；base.drpc.org单笔receipt200。原首稿仅测getLogs深度，跳链头仍会卡，所以绝不能部署首版。
任务与验收：
A. 保留源码现有cursor/gaps/心跳改进，receipt取数改publicnode eth_getBlockReceipts(<固定blockNumber>)，按txHash索引，每块缓存且核返回blockNumber/hash与txHash正确；失败才回退https://base.drpc.org单笔eth_getTransactionReceipt。验证非latest近端块、约5k历史窗口；最新getLogs可用不代表receipt可用。单笔receipt403应按方法禁用publicnode该方法，不毒化head/getLogs/getBlockReceipts。getLogs深度403另记归档缺口，不泛化成所有方法的archive范围失败。不凭空给缺失receipt/gasUsed/effectiveGasPrice/L1Fee置0；缺证据需显式UNKNOWN或不完成该事件。403真实响应体从R1原始日志提取为夹具。
B. 代码显式端点限速≤1rps、主机合计≤2rps（包括重试/轮转/GraphQL）。用统一跨进程锁/状态文件或等价机制约束candidate相关进程，别只口头宣称全局；现有生产旧observer约150req/h计入余量。串行1个candidate，不跑多个observer同时放量；不要换IP/代理/用户身份绕限制，不使用llamarpc已知不可用端点，不读/用key2秘密。--no-key2必须实际生效且有mock证明不调用read_secret_key2与Alchemy，即使gate.json含历史key2计数也不能加载secret或计费。
C. 测试：真实403夹具在链头receipt出现后改方法处理原块且不跳该块；getBlockReceipts缺失/错误txHash/错误block/返回null等回退并fail closed；drpc失败不假记0gas；超窗口getLogs才记录gap。正常处理不跳，429暂态恢复，head失败不盲跳，cursor/gap重启/写入中断恢复（先写gap后写cursor不得掉缺口或回退重处理已记gap），历史状态不当0。mock测试只生成外置TMPDIR临时文件，不删除既有数据。
D. 在U26D新建研究staging目录（/home/u00/mev-research/gen/c112_base_shadow/obs-stall-r2-stage-<UTC>/），只上传本候选代码/必要依赖，不能覆盖/修改现有observer脚本、run_7d、gate.json、journal或PID1463113/438283；新机仅小量只读探针，不跑重任务。候选运行前说明资源预算nice10、≤3GB、≤1个observer、总时长≤20min（bootstrap时间另记），使用--no-key2、独立out/runtime目录，日志全保留。正式链头实跑窗口≥10min，连续采样head_block/last_processed_block/lag_blocks要求全窗口lag<150；至少完整处理1个含Morpho事件的块，保存实际日志/事件/receipt证据。若10min无事件，可在总≤20min窗口延长或将固定近端事件回放另存，但不能把单独回放假当实时含事件条件。达不到=BLOCKED，不部署。不要通过把cursor反复跳head伪造lag合格，标显式gap/每次跳块/各成功块计数。
E. 测试RPC预算：方法可行性/历史窗口探针≤30次，串行≤0.2rps；真实链头10min流水受B中代码限速，单轮≤2000requests，所有尝试计数，包括bootstrap/失败。免费归档可行性另≤20次，不阻塞部署条件；找不到=UNKNOWN。影子RPC不调用任何签名/广播/place/cancel。归档403方法/深度界限只给实际测得区间。
F. U26D历史key2计数6/CU401按timestamp与启动前后溯源：只读既有budgetjournal的timestamp、run_id、method、cu（按允许字段过滤输出，不能输出秘密URL）；查出是在--no-key2重启前还是后，历史累计与本轮新增分开，查不到写UNKNOWN。
G. 冒烟只读RPC/配置结论并入本报告：二级05:47:48Z核得~/base/c112-s1/config.json不存在；~/base/c112/repo/tools/base_liq/sender/s1_config.live.json存在，SHA25695628b0c7512412c2b77b43386a330371532b44d77e60e05e226451c53f6c756、合约0x67d8300Eb619e2199D1b1FF3B90E3bbc19f78DaF、live=false、daily_gas_limit_usd4、work_dir~/base/c112-s1；另一份~/base/c112-s1/repo/tools/base_liq/sender/s1_config.live.json合约零地址，不能用。仅核读取路径/脚本引用与允许公开字段，不读私钥内容、不修改配置/live/stop/账本。
冒烟首次403日志仅urllibHTTPError，无响应体，方法mainnet.base.org eth_chainId，不是publicnode receipt，不能武断同源。新机原source-IP小量只读探针（合计≤12、≤0.2rps，算入E探针预算）验证普通latest读数eth_chainId/blockNumber/nonce/balance/owner/code等适用方法在publicnode/drpc是否可用；保存脱敏响应类型/UTC/HTTPbody与SDK请求headers摘要。不能把候选文件说成已投产配置，live=false须保留，钱包仅读公开链上数，不读取key内容。不修改任何sender签名/nonce/广播路径代码（协议例外交codex，当前只诊断与observer修复）。
H. 本单只修本地observer并做U26D研究staging验证，不实际部署生产。一级05:55Z已条件预授权后续部署：满足D后由二级核日志并先U26D1463113，正常观察30min再新机438283；只observer，不碰S0管线2133741/908277。请交付具体可复核部署/验证步骤（包含备份/新PID/心跳/cursor缺口起点与同步守护处理），不执行步骤。U26D缺口从52526121，新机缺口从52526188至各自恢复块，UNBACKFILLED_GAP不可漏或假填0事件。
交付：独立worktree ops/c2/gen/REPORT-OBS-STALL-R2.md ≤40行，副本DATA；原始测试log、运行log、每次RPC计数/UTC、端点选择、真实10min窗口指标与事件证据、key2时间结论、生产配置路径、代码blob SHA、git status、完整source文件和change.patch（新增untracked文件须显式纳入）。只做真实发生的结论，不伪造PASS/数字；没有实际10min事件证据不得给出DEPLOY_READY。可用[DONE]或[BLOCKED]/[ESCALATE]，t2-notify不含秘密。
硬线：所有本地原始数据/临时/构建在外置DATA/TMPDIR；Mac轻量<300MB；生产不改、不启停、不重启；禁node18.191.158.48、~/rh、官方feed、家庭路由、钱包私钥/真实交易/桥；无任何删除权限，禁止rm/git reset/forcepush/改其他分支。源码git不提交，由二级验收提交。最多90min交付，遇AGY服务403/429/断连保存证据上报，不换执行器。

WORKTREE: /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-gen-c112-observer-stall-20261013
DATA: /Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/observer-stall-r2-20261013
DATA_R1: /Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/observer-stall-20261013
C2_REPORTS: /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/onchain-arbitrage-research-b5afe3/ops/c2/gen
SMOKE_DATA: /Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/s1-smoke-prep-luna-20261013
TMPDIR: /Volumes/My Passport/Local-Migrations/codex-t2/tmp
