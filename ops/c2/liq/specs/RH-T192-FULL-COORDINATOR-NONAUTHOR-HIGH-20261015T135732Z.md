unattended, do not ask Proceed or confirmation. Execute the full authorized task now. A plan or checklist alone is a failed delivery. 实际写代码并运行离线测试；不要等待用户确认。本任务为用户/一级指定非作者high首轮定向独审，不是改码任务。
禁止 rm/unlink/shutil.rmtree/os.remove/TemporaryDirectory/TempDir自动清理/覆盖重建/Delete File；产物只追加到OUT新路径，临时目录mkdtemp只建不删。禁宽ps/args/cmdline/environ/pgrep-f、秘密/凭据读写复制、生产wallet锁/账本/STOP/LIVE/服务/feed/AGENTS/节点~/rh、真实签名/发送/部署。0联网/0SSH/0真实RPC。socketguard仅测试子进程，不能AGY控制平面。原候选一字不改；测试仅在OUT新副本，PYTHONDONTWRITEBYTECODE=1。
1. **脚本里禁止预先写死任何结论性句子。** 所有结论句必须由判据变量拼装、能随数据翻转。结论为负是可接受、甚至预期的结果，不要粉饰。
2. **禁止用形容词替代计算。** 任何「一致 / 印证 / 接近 / 优于 / 充裕 / 稳健」必须紧跟数值与差值；做不出换算就写「无法折算，原因是 X」。
3. **判据退化要自己发现并报告。** 分母接近 0、某档 n 过小时显式标 DEGENERATE 并排除出总判，不得混入总裁决。
你是独立非作者agy gemini-3.8-flash-high。用户在t2授权T192 narrowfix，一级13:48/13:56要求一次非作者high审diff+完整15raw到签名器边界。独审不写钱代码，18min内实际运行，禁止只返回方案要确认；失败问题一次汇总，不自动循环。
根目录=/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/onchain-arbitrage-research-b5afe3
候选=根/ops/c2/liq/rh-t192-create-coordinator-20261015T131700Z （注意确实是131700Z，别用同前缀截断目录）
对照=根/ops/c2/liq/rh-t178-fee-reprice-20261015T131700Z
作者报告=根/ops/t2/liq/REPORT-T040.md。作者UUID=01a13b70-334d-7e31-b459-41195823c178（manifest记录）。你与作者不同，由本次唯一worktree/派单/actual AGY PID审计；脚本os.getpid不是模型执行器PID，别把脚本PID冒充AGY。reviewer UUID未知明示UNKNOWN，root可包装derived ID，不得伪填签名布尔或存活PID闸。
必须固定的SHA：create_entrypoint.py 8b93fa297feb66be144635a7e861f84d75da276512b11f5936c626bfa355b4ed；head_gate.py 5d04312f15b8bc3dc8f5e1f484601a80f4d84470544c8745897890d3707579ac；early_smoke.py 0ed4ace219bed4246c2519ae18b6af237a7b4414519fe28492c1509c3366f5d0；runtime-config9258b8de4440a1b6ee65de0b7ab08d778e297ff3268dad548c153e2d06758424；earlyconfigaac095dca565fe4e95708eaa0a0d6352686af4adadcbe38af64755337a7b9277；R7manifest61fa089d8803a3166e67727ded715675309e2bc119256b643f9b2b82758ef50d；作者完整边界日志6565dfc471e1e323d6a53b7c769f8d59d31850447d5e674deb95087867054e83。
任务：
1. 只审fresh.__dict__→dict(fresh)、同路径崩溃修复/新增完整coordinator测试、两个config仅createSHA pin、manifest重冻；比较T178与新候选。所有闸/wei帽/预算帽/EOA/4663/rh_official路由/nonce/余额/15confirm/300ms/15s轮询不变。native_wei/r2_sender/early_smoke/head_gate应逐字相同，不扩全包重审。
2. 原T178 15raw请求响应逐一与根核索引和外置原件校验SHA/id/method/params。根索引ops/c2/liq/rh-create-real-readonly-20261015T120555Z/root-verification.json；外置/Volumes/My Passport/Local-Migrations/codex-t2/c2liq/root-create-real-preflight-20261015T120555Z/fetched/results/transport-NN-request.raw|response.raw；候选test-fixtures/T178-recorded-rpc/NN-request.raw。estimateGas initcode SHA789a9f874035d837486b0b09e1d07a258f36046b5045e1f63161446ed4c7444d。
3. 复跑tests/test_t178_recorded_replay.py中的完整CreateCoordinator.run(mode='live',stage='create')，允许用户13:48指定临时测试WalletLock(test_only=True)/临时账本，但全部在OUT新copy中，禁止生产锁/账本。签名器替身无key、不生成签名字节，只记录tx字段即抛停止信号；submit factory/transport不应被触达。不能跳过coordinator、proof写入/重读SHA、nonce/baseFee/余额/stop/bundle闸。资格与bootstrap的fixture必须明示test-only，这验证代码路径，不冒充真实生产资格。
4. 真回放15/15，完整路径preproof->sign_transaction入口：nonce318，gas4165346，maxFee60120000，cost250420601520000，value0/to缺省/initcode789a9f87，proof fresh为dict且fee记录和待签tx一致；临时账本bootstrap/reserve/unknown是测试边界故意停止，禁止当实盘UNKNOWN。检查root在无实际生产状态改动下可复现。
5. 86项SHA/size+closure全核，FrozenBundle.verify/SmokeBundle.verify离线可跑；完整回归以unittest discover -s tests -v执行，不要直跑无__main__的test_native_ledger_rebuild.py后把exit0当9项测试。每项报告必须有Ran N/pytest实测计数，不能预写85；保留真实stdout/stderr/exit/命令。
6. 核bal正例与错误nonce/费用拒例继承有效；不增加真实结算RPC。若全部目标PASS，结论ACCEPT仅代码diff+录制完整边界范围；生产资格manifest/新level1绑定由root另组，不能因未提供新manifest就将此代码独审判REJECT，也不能写生产已授权。
交付review.json、diff.patch、安全扫描、源SHA清单、逐raw核、原始测试/完整边界回放日志+SHA、<=30行REPORT。报告结论由检查变量形成，逐项PASS/FAIL/UNKNOWN。原候选前后SHA核不变，reviewer标脚本PID与模型PID分开。不要把9264旧测试产物当9264源码，86清单为正式来源范围。无需联系t2或别人。

本次唯一允许写目录(优先于上文任何路径示例)=/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-rh-t192-full-coordinator-nonauthor-high-20261015T135732Z/evidence-20261015T135732Z；其余所有路径只读。本轮18min内至少交可执行脚本+真实stdout/exit+源SHA；没有实际结果如实报，禁止宣称完成。所有原候选/证据保留，不改原路径；独审失败汇总一次报一级，不改代码或自动循环。
