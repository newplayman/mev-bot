unattended, do not ask Proceed. Execute the full task now; a plan alone is a failed delivery.
Do NOT use run_in_background / background shells; run everything in the foreground and finish.
三级agy gemini-3.8-flash-medium，独立新实现scope默认档，不派下级。截止2026-10-13T23:00Z。
WT=/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-gen-g1-hf-evaluation-20261013@b2a0df4bc408a8fd63b05704a193ef26db1731f2
ART=/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/onchain-arbitrage-research-b5afe3
DATA=/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/g1-hf-evaluation-20261013
执行修订：G1流诊断R2收口腾出槽位，本地独立WT的评估ledger实现不依赖S0生产恢复，故先推进；合入/生产验证必须等S0当前high97766退出并验收，不部署、不修改其WT。之前WAIT_S0_FIX适用于整合部署，不限制本轮独立实现。请直接写码与测试，不停在计划。
只允许tools/base_liq/research下必要s0_candidate_loop/opportunity_generator/new g1_hf_evaluation helper与相关test，禁止watchlist_precompute.py/host_rpc_guard.py/S1 sender/当前运行manifest变更。新HF记录不得改变候选/可发送/利润/名义阈值，只增观测；当前S0同candidate文件另一独立WT有watch_worker诊修，最终合并由二级处理，交确切最小hook位置，避免全重构/包装整个loop。
原上下文规格如下，其中“下一空槽”现在已满足；本地实现已授权、部署另由二级在S0验收后处理。
# G1④ S0全部HF<1评估记录（准备稿，WAIT_S0_FIX/WAIT_SLOT）

接在S0 watch worker恢复验收之后，另独立WT派agy默认medium；不是改sender/nonce/资金，不占R5冻结manifest，不因准备稿启动代码任务。总资格截止10/16。

目标：对每条实际进入observer→S0的HF<1记录，在dust/minProfit/白名单/route/费/预算过滤前有持久评估记录，含低于minProfit的；不能把候选输出或0候选当全量。记录market/borrower/observer block与输入文件line/offset/SHA、HF及状态读取块、repay/深度/原费用估计或UNKNOWN、估计净利、策略阈值、全部排除原因、quote状态/预算请求/最终sendable标记。低利润也有明确FILTERED行；缺数据/坏schema/超预算写UNKNOWN，不签发、不重算为0。

输入范围按实际已观察记录；需要241市场全监控时依B0同批在smoke收口后启用，不偷扩执行白名单。输出覆盖表区分“全部所观察HF<1”与“241市场全状态覆盖”，历史observer缺口/未索引借款人未知不补0。重复input可幂等以market+borrower+stateblock+sourceSHA/offset识别；同位置不同时块重新评估不能被去重吞掉。

集成须与原offset/checkpoint一致，输出失败fail closed不推进；崩溃恢复不得漏已判/重复装可发送。无需新增RPC，仅记录原评估所用输入与预算；保120/450/2400、1rps/429暂停600s、不改sharedguard/策略参数/S1源码。fixture持久外置、不删除/安装/联网/SSH/部署/钱包/key2。

必要实际run_loop/统一pipeline入口mock：HF<1低利润、有route/无route/许可拒/坏字段/quote超时/budgetstop、重复/跨block/重启、ledger写失败，输入漏斗计数可逐行对上；非可发送行不能进签名器。出真实stdout/exit/SHA、持久样例ledger/coverage，后验独立反例/相关S0回归。二级合前处理S0当前在途源码冲突，预授权仅S0已验管线，不动S1/observer。

具体验收补充：必须在丢HF<1 row的过滤之前记录intent并在本次评估退出前记录结果，不只包成功候选；记录时序区分observer hf_at_b0（历史观察块）与当前state HF，不能旧B0当当前仓位不健康。缺当前HF写UNKNOWN/source block，对待评估输入仍留审计痕迹。HF未知/坏JSON schema不能吞成0或跳过覆盖分母，需要diagnostic计数。
冲突/coverage边界：本批不扩241扫描（B0仅真实smoke收口后t2），只能证明当前输入流所观察HF<1都有记录；未索引/未观察/observer缺口不是0。低minProfit样本必须实际run_loop/generator入口mock有FILTERED原因，no_route/dust/token许可/budgetstop/RPC失败都留reason；将logging bypass符号字段或fixture补字段失败不能宣全面资格。
存储持久化failclosed：ledger写失败时不能推进input offset/发候选/签名器；先已有ledger后offset可恢复幂等，重启/跨块/重复/WAL错误实际模拟。禁止重置原预算/offset，checkpoint corruptionUNKNOWN停止。结果累加体现真实0 vs UNKNOWN，接口字段schema版本清楚，不用硬编码路径或局部fake计数当运行证据。日报覆盖统计只对已核记录；不要以syntheticfixture代替未来生产全量PASS。
全部仅local/mock，禁止RPC/WS/SSH/联网/安装/钱包私钥/key2/签发/真实签名/生产/删任何file或dir/git提交/reset/其他分支；RSS<300MiB/cache/temp/raw持久外置，旧tests用KeepDir/Path.unlink转存，别执行TemporaryDirectory自动删。交<=40行REPORT、manifestSHA/blob/diff、专题+相关P0回归完整stdout/exit及真实入口ledger/coverage/offsetcounter，代码不提交不合ART。二级两质量轮纪律照旧。
