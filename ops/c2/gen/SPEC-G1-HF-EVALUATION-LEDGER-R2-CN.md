unattended, do not ask Proceed. Execute the full task now; a plan alone is a failed delivery.
Do NOT use run_in_background / background shells; run everything in the foreground and finish.
三级agy gemini-3.8-flash-high，同任务首medium831质量失败1次，第二质量轮。不派下级，不第三。截止2026-10-13T23:00Z。
WT=/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-gen-g1-hf-evaluation-r2-20261013@a1fd3663
ART=/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/onchain-arbitrage-research-b5afe3
DATA=/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/g1-hf-evaluation-20261013/r2
PARENT=/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/g1-hf-evaluation-20261013
现base是二级刚独立验收部署的S0新watch/candidate（S0源码566045ca+API GateTimeout root1行a1fd3663）。旧HF WT@b2a0保留不改，旧proposal candidate已拷DATA/r1-reference-s0_candidate_loop.py，仅参考、不要整体覆盖新candidate/watch。helper/test首版复制到新WT供修复；其中测试cleanup是违规代码，运行前必须修，不能先跑旧tests。
必读ART/SPEC-G1-HF-EVALUATION-LEDGER-CN.md；PARENT/REPORT.md与parent-review/counterexamples.py/json、counter_candidate_invariance.py/candidate-invariance.json、safe-suite-audit.json。首专题10 tests 2.6s全过(根用KeepDir.clean禁删替身)，但actual反例：enabled=False真candidate_loop 1候选，enabled=True同输入同minprofit0→0候选/registry_unapproved；read_registry返回wrapper markets list，不是按mid索引map，registry.get(mid)恒None。新ledger不得改变候选/策略/可发送判定，只观察。
质量修正范围：
1 删除新增策略过滤/独立gate的作用，不把hf_tracker.sendable当发candidate条件。候选数量/字节字段/原筛选逐项与关闭ledger对比不变，仅ledger持久化失败按授权failclosed不推进offset/候选；不新增min_profit_usd CLI策略参数改变S0，审计阈值可作为record metadata，未在原策略使用则标审计非实际。低profit作为现判定结果记录，而不是擅改变判断。读取真实registry按markets索引，未知oracle None与明确非法分开，不偷加“approved才能S0 shadow”/repay cap/P7规则。
2 HFEvaluationLedger现读取坏JSON/权限失败吞错继而继续append，父坏'{broken'文件构造被接受；必须validate schema/WAL完整性/read_error failclosed，不能略损行当全面覆盖。append失败不会将seen标记true；fsync成功后崩溃、未推进offset的完整恢复/幂等须实际入口演练。IN_PROGRESS暂态与后续同stateblock最终EVALUATED须版本/状态升级，不能record_id已存在就永远保留UNKNOWN。先记录intent应真实持久，在原过滤前，UNKNOWN不填0。
3 compute_current_state_hf缺collateral默认0→HF0实证；当前helper还用不带virtual shares/assets且math.ceil浮点的独立公式，不是既有Morpho计算。请复用已核pb原checkpoint schema/计算结果，必需字段缺、状态块/market/borrower/params不匹配UNKNOWN；禁止借旧B0同HF当current。数据NaN/Inf/bool/负值严格UNKNOWN，数字分母本来为0和未提供分开。不写新“符合利润就健康”的替代规则。已有checkpointHF来源字段精确，缺少就是UNKNOWN，不为10tests补假值。
4 测试KeepDir.clean实际含p.unlink/shutil.rmtree，禁止执行！改为唯一UUID每次fixture或rename整旧fixture目录保留；彻底无删，不TemporaryDirectory/rmtree/unlink/remove。原“测试已通过”没有独立stdout/exit文件，补实际完整原输出，不只报告内打印摘要。代码缓存临时全部外置，RSS<300MiB/零联网/RPC/SSH/key2/签名/广播/生产/安装/提交，其他硬线依首spec。
5 对齐最新candidate的watch_worker_thread/watch_ret_codes/HB/终态功能，不退回旧silent code；不改watchlist_precompute/hostguard/S1/source冻结manifest。只必要candidate hooks+helper/test，勿复制整helper gates重构。CLI有真实--hf-ledger接线才有观测资格，production启动未带先只交配置候选不自动部署；全部所观察HF<1与未索引/241覆盖分开，样例5/5是synthetic不称生产全量。
实际counter覆盖：旧1→0翻转为1→1，低profit/无route/许可拒/坏输入/预算stop/429暂态重复后成功同block留最终记录、跨block、ledger读取坏/写失败/崩溃与候选offset一致，shadow可见许可pending不被logger新过滤。全相关S0回归含新watch75+新专题，实际rawstdout/exit/SHA/blob/diff/manifest和demo样例，在生产收尾之前不声称G1④PASS。
交REPORT<=40行，两轮后不足按已证部分接受/残余UNKNOWN，不第三，不部署。若候选不可观察前置来源不足写明缺口，不假补观测量。
