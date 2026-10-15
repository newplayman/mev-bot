unattended, do not ask Proceed or confirmation. Execute the full authorized task now. A plan or checklist alone is a failed delivery. 实际写代码并运行离线测试；不要等待用户确认。本任务为用户/一级指定非作者high首轮定向独审，不是改码任务。
禁止 rm/unlink/shutil.rmtree/os.remove/TempDir自动清理/覆盖重建/Delete File，产物只追加新路径；临时目录mkdtemp只建不删。禁宽ps/args/cmdline/environ/pgrep-f、任何凭据读取/复制/打印，禁钱包锁/账本/STOP/LIVE/真实签名/发送/部署/服务/feed/AGENTS/节点~/rh。应用测试socket拦截，禁止注入AGY控制平面。0 SSH/0联网/0RPC。非作者独审不得改任何候选源码/配置/测试。
1. **脚本里禁止预先写死任何结论性句子。** 所有结论句必须由判据变量拼装、能随数据翻转。结论为负是可接受、甚至预期的结果，不要粉饰。
2. **禁止用形容词替代计算。** 任何「一致 / 印证 / 接近 / 优于 / 充裕 / 稳健」必须紧跟数值与差值；做不出换算就写「无法折算，原因是 X」。
3. **判据退化要自己发现并报告。** 分母接近 0、某档 n 过小时显式标 DEGENERATE 并排除出总判，不得混入总裁决。
你是独立非作者agy gemini-3.8-flash-high，只审T178/T179两类窄修改+相关pin，不扩大全包重审、不改钱代码。用户本人已t2授权只改码测试，一级13:16要求一次high+录制raw回放到签前PASS+bal单测；本单只离线，发送机31次RPC一律不动。<=18min实际执行，不能返回方案要确认。
根目录=/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/onchain-arbitrage-research-b5afe3
候选（t2已停止写）：根目录/ops/c2/liq/rh-t178-fee-reprice-20261015T131700Z
对照基线：根目录/ops/c2/liq/rh-t154-review-evidence-20261015T102631Z
交付报告：根目录/ops/t2/liq/REPORT-T039.md
真实T178根核索引：根目录/ops/c2/liq/rh-create-real-readonly-20261015T120555Z/root-verification.json
原始15raw：候选/test-fixtures/T178-recorded-rpc/（须与原始外置raw逐一hash对账）；外置根原件/Volumes/My Passport/Local-Migrations/codex-t2/c2liq/root-create-real-preflight-20261015T120555Z，先只读列文件定位raw目录，不联网补齐。
固定SHA：create_entrypoint.py 87b25113ad5d7f01af75bb9433b5e415fe0409d2efb60d6e8735110b059ddf3a；head_gate.py 5d04312f15b8bc3dc8f5e1f484601a80f4d84470544c8745897890d3707579ac；early_smoke.py 0ed4ace219bed4246c2519ae18b6af237a7b4414519fe28492c1509c3366f5d0；R7manifest f7506f946288effc6d2bb24fb0828b61aca710048693a68e7d557ab7ac7c9eff。
必核：
①diff只限费用min与bal修复及测试/pin；effective maxFee=min(prepared maxFee,3*latest baseFee)，仍>=latest baseFee；latest baseFee>prepared maxFee继续拒绝；CREATE和早退双方cost依effective值重算，所有阶段/CREATE/日/信封帽与prepare预留不放宽，prepared/effective两值入tx/proof。
②bal修复必须实用fresh.balance_wei或已定义合法余额；AST及正常nonce settlement原单测覆盖原NameError分支。不调用实际settlement/wallet，严格mock0RPC，审值是否正确而非仅避免NameError。
③不改R2信封5358cf6c/EOA/chain4663/wei帽/nonce+pending/确认15块/轮询预算/路由rh_official/key与日志边界。85清单各项SHA与source closure核，SmokeBundle.verify离线复跑，但全旧资格链重新绑定若缺必须如实区分'代码回放通过'和'完整生产资格'。
④15raw逐条id/method/params/response SHA一致（estimateGas原inputdata根据initcode SHA核）；真实20140000→20040000，准备60420000→签前60120000，预留cost251670205320000，新cost250420601520000（自行乘4165346*60120000校验，别抄），15次录制调用不得临时补响应/硬塞PASS。运行tests/test_t178_recorded_replay.py并确认实际生产read_preflight/_latest_pre_sign/apply_pre_sign_fee与待签tx关联。不能只改测试断言或另写不相关公式。若只能组件签前，明确范围与完整coordinator差异，不能伪称真预飞。
⑤再核baseFee上升/下降/帽边界拒例与bal单测，所有测试PYTHONDONTWRITEBYTECODE=1；可复制候选到OUT新副本跑但源码须逐字SHA不变，输出/临时路径仅OUT，socketguard只用于测试子进程。测试不得真实签名（包括测试key签名）、不得执行flock。
交付：review.json含非作者身份明示派生标识+actual PID+作者不同事实（别伪填UUID/签名布尔）、原始diff、安全扫描、manifest逐项核、raw核对JSON、命令stdout/stderr/exit、至少定向tests原件、<=30行REPORT。结论由检查项动态形成：ACCEPT/REJECT/UNKNOWN，问题一次汇总。原测试84通过不代表自审通过。候选不写，结束后源SHA再核。
本次唯一允许写目录(优先于上文任何路径示例)=/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-rh-t178-t179-nonauthor-high-recorded-replay-20261015T132910Z/evidence-20261015T132910Z；其余所有路径只读。本轮18min内至少交可执行脚本+真实stdout/exit+源SHA；没有实际结果如实报，禁止宣称完成。所有原候选/证据保留，不改原路径；独审失败汇总一次报一级，不改代码或自动循环。
