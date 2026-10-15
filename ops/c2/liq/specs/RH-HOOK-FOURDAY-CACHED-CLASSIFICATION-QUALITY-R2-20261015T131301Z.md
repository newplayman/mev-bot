unattended, do not ask Proceed or confirmation. Execute the full authorized task now. A plan or checklist alone is a failed delivery. 实际写代码并运行离线测试；不要等待用户确认。本任务high因同任务medium首轮仅方案0产物，唯一质量R2。
禁止 rm/unlink/shutil.rmtree/os.remove/TempDir自动清理/覆盖重建，产物只追加到新路径；临时目录只建不删。禁止宽ps/args/cmdline/environ查询，只按已知PID查安全字段。禁读取/复制/搜索凭据，禁资金/钱包/锁/签发/部署/feed/服务操作，禁改AGENTS。仅修改下述唯一OUT，其他输入只读，禁止原路径写/提交git。应用测试socket拦截，绝不把PYTHONPATH/socket拦截注入AGY控制平面。
你是三级agy gemini-3.8-flash-high，离线研究；本单<=18min，Mac单进程<300MB，0 SSH/0联网/0RPC，所有产物新路径保存，不改其他任务。
1. **脚本里禁止预先写死任何结论性句子。** 所有结论句必须由判据变量拼装、能随数据翻转。明确告知「结论为负是可接受、甚至预期的结果，不要粉饰」。
2. **禁止用形容词替代计算。** 任何「一致 / 印证 / 接近 / 优于 / 充裕 / 稳健」必须紧跟数值与差值；做不出换算就写「无法折算，原因是 X」。
3. **判据退化要自己发现并报告。** 分母接近 0、某档 n 过小时显式标 DEGENERATE 并排除出总判，不得混入总裁决。
目标：补一级12:52所需HOOK四天地址表，用已验收K1净流分类，不重算金融口径。基准已有18地址128样本$620.17/天，只是4天最高日，不能当常态。
OUT=/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-rh-hook-fourday-cached-classification-quality-r2-20261015T131301Z/evidence-20261015T131301Z
主树ROOT=/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/onchain-arbitrage-research-b5afe3
输入：
A. /Volumes/My Passport/Local-Migrations/codex-t2/c2liq/root-hook-address-final-20261015T1259Z/multiday-k1-cached.jsonl：431条K1候选，d1/d2/d3分别120/139/172；每条含stage1c净流分类与金额、stage1元数据、已保存receipt/trace原文SHA与请求id。request行是实际requests原件，end行862responses/23874620B/new_rpc0。先核每条raw SHA/id及对应request method/params(txhash)，不连节点补读。
B. /Volumes/My Passport/Local-Migrations/codex-t2/c2liq/root-hook-address-final-20261015T1259Z/multiday/SUMMARY.json（一级12:52已验收）。各日W_MID从summary人口/样本导出；d1=914/200,d2=1541/200,d3=780/200。各日窗口86400s；基准按ROOT-T183内精确days。
C. /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/onchain-arbitrage-research-b5afe3/ops/c2/liq/ROOT-T183-HOOK-ADDRESS-COVERAGE-20261015.json：基准全128tx的hook集合/权重/金额与18runtime SHA，已根核；报告REPORT-RH-HOOK-ADDRESS-COVERAGE-20261015.md。
D. 旧冻结快照解析器：/Volumes/My Passport/Local-Migrations/codex-t2/c2liq/t1-fastline-accepted-snapshot-20261015T104826Z/pkg/stage2.py, stage3.py, classify.py 等。可只读借鉴纯函数解析，不运行任何RPC/有import side effect模块。multiday/pkg/classify.py也在/Volumes/My Passport/Local-Migrations/codex-t2/c2liq/root-hook-address-final-20261015T1259Z。
E. /Volumes/My Passport/Local-Migrations/codex-t2/c2liq/root-hook-address-final-20261015T1259Z/runtime/result.json + request-index.json + 39 raw req/resp：18历史runtime，无源码。不要宣称权限位或selector扫描等于行为安全证明。
任务：
①离线从缓存callTracer V4 swap调用PoolKey解出hook并重建闭环ring，优先复用已验收classify纯函数（原始receipt_swaplogs与legs须对应；金额连续/PM/2–4腿约束不放宽）。无法解析/缺token identity保持UNKNOWN并列其样本权重和竞品毛利，不默认为无hook。禁packed竞品calldata逆向，解析V4 PM swap ABI可用。
②每个日对K1全人口分类：已知hook集合/无hook/UNKNOWN；给Top10地址的n、加权n、竞品毛利、四天逐日金额、有效覆盖比例；按基准固定Top1/3/5集合算完整hook闭包覆盖（组合多hook不可累加）。另三天数据如不能证明closed ring，则只列'交易触及hook'，不得混入已证明闭包覆盖。
③前3地址给字节码静态证据（runtime长度/SHA、可确认外调或selectors/代理性线索），具体fee/白名单/权限行为不能从字节码确证则UNKNOWN，不许编造函数。给达到模型/fork可验还缺哪些最小原件，不新增RPC。
④至少3样本逐一展示trace调用+receipt日志+hooks/ring证据；测试包含多hook闭包、未知解析不能当0、各日独立权重。复核只算本单首轮，失败不自循环。
交付：可复跑脚本、result.json、逐日地址表、至少3raw审计sample、stdout+exit、源清单SHA、<=30行REPORT；所有输出只写OUT内全新路径。停止时如实写剩余UNKNOWN。不要删任何文件、不要启动后台任务、不要通知其他人。

本次唯一允许写目录(优先于上文任何路径示例)=/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-rh-hook-fourday-cached-classification-quality-r2-20261015T131301Z/evidence-20261015T131301Z；其余所有路径只读。本轮18min内至少交可执行脚本+真实stdout/exit+源SHA；没有实际结果如实报，禁止宣称完成。上一轮medium只方案，所有原候选/证据保留，不改原路径；若此轮仍失败由二级报告，不再自动第3轮。
