unattended, do not ask Proceed. Execute the full task now; a plan alone is a failed delivery.
禁止 rm/unlink/shutil.rmtree/os.remove/TemporaryDirectory/TempDir 自动清理/覆盖重建/Delete File；产物只追加到唯一新路径，测试 tempfile.mkdtemp() 只建不删。禁止宽 ps/args/cmdline/environ/pgrep-f，仅按已知PID查安全字段。0真实key读取/签名/发送/部署，禁止生产wallet锁/账本/LIVE/STOP/AGENTS/~/rh/nitro/节点机执行；禁止新official或relay feed。worker 0真实RPC/SSH/联网，项目测试强socket拦截，不将其注入AGY控制面。不自派子代理、不后台任务、不commit或改root报告。
1. **脚本里禁止预先写死任何结论性句子。** 所有结论句必须由判据变量拼装、能随数据翻转。明确告知「结论为负是可接受、甚至预期的结果，不要粉饰」。
2. **禁止用形容词替代计算。** 任何「一致 / 印证 / 接近 / 优于 / 充裕 / 稳健」必须紧跟数值与差值；做不出换算就写「无法折算，原因是 X」。
3. **判据退化要自己发现并报告。** 分母接近 0、某档 n 过小时显式标 DEGENERATE 并排除出总判，不得混入总裁决。覆盖完整零事件日仍保留全日分母，不因小样本删掉。

RH-T148-TWO-FILE-DIRECTED-NONAUTHOR-HIGH，一级09:52指定唯一非作者high定向复核，不是新一轮全审。
CWD=/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-t148-directed-high-20261015T095401Z
OUT=/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-t148-directed-high-20261015T095401Z/evidence-20261015T095401Z
ROOT_REPO=/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/onchain-arbitrage-research-b5afe3
BASELINE=/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/onchain-arbitrage-research-b5afe3/ops/c2/liq/rh-t036-abi-completion-20261015T083020Z
CANDIDATE=/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/onchain-arbitrage-research-b5afe3/ops/c2/liq/rh-t148-gasplan-qualification-20261015T093941Z
FREEZE=/Volumes/My Passport/Local-Migrations/codex-t2/c2liq/t148-directed-high-20261015T095401Z/root-source-freeze.json
DIFFS=/Volumes/My Passport/Local-Migrations/codex-t2/c2liq/t148-directed-high-20261015T095401Z/early_smoke.py.diff 与 create_entrypoint.py.diff
18min有限，前5min落具体findings；仅审这两文件相对baseline diff及最少调用上下文，不改任何资金source/配置/manifest，不尝试修复；0RPC/SSH/真实key/生产锁账/签发/部署/预飞，只有root后真正readonly。不得向t2发指令。本次结束汇总一次报一级，不分散多次报修，不自动第四轮。
用户本人09:39已在t2-liq授权两处代码+测试，不含真实预飞；真实只读预飞权限来自一级09:52的审后安排和原46帽。baseline组件(ABI/selector/164B/日志4路/300ms15s+15/46共享/全部wei)照收不重审；仅验证两diff未破坏继承不变量。作者T037报告ROOT_REPO/ops/t2/liq/REPORT-T037.md；源early0243d98c/create302089db已rootSHA核。
定向1 GasPlan只钉source/rule/calldata/runtime/upper/formula/caps，dynamic现取同SHA核与proof写盘必须在signerfactory前；检查nonce latest=pending=prepared、native余额floor+成本、maxFee<=3basefee、gas用已审upper(不是当前estimate偷换)、BAD_LEG_COUNT、proof无法写/未知即停；wei帽不放松，新增day/envelopecost帽属收紧。校旧runtime-config/manifest是否仍旧SHA导致真实入口不可达要单列具体原因，不静默编辑/把mock unit_test_only当真实PASS。
定向2 移除signature_verified改真实ART git commit blobSHA+reviewer!=author+dispatch/output里的PID溯源。一级已发现verify_review_provenance os.kill(pid,0)仍要求进程存活：执行器自然退会REVIEW_EXECUTOR_PID_UNAVAILABLE，PID重用反可能误放行。独立重现已退出PID拒/复用其他进程非identity不可证明、原output/dispatchSHA钉定相较检查存活差别，给最小建议diff(文本提案，不应用)。同时查SELF Git路径/提交可信边界/empty输出/篡改SHA/作者=reviewer是否闭合，不能只不查PID就失去来源证明。
交付：review.json含candidate两SHA/baseline两SHA/diffSHA、reviewer独立身份(本执行器UUID若不可核明确PID+派单标识不要杜撰)、AUTHOR_UUID原常量、各check证据file:line/原counter stdout/exit、verdict。单份<=30行REPORT+SHA manifest；所有问题一次汇总，并给READONLY-PREFLIGHT-PLAN.json(仅计划不执行)：当前候选是否能用原真实只读harness在实际sender到signer前运行、缺冻结配置/manifest还是PID gate、预期blocker次序、全局最多46逻辑、<=2rps、无key/锁/账/签发/取放生产flock、无节点机执行/新feed。若已知资格必拒，不伪造review ACCEPT或替换config去凑真PF，通过前也不要求root耗无效RPC。
测试隔离显式PYTHONPATH=/Volumes/My Passport/Local-Migrations/codex-t2/c2liq/rh-historical-rebuild-narrow-20261015T074244Z/socket-guard PYTHONDONTWRITEBYTECODE=1，TMPDIR仅外盘OUT新路径，tempfile.mkdtemp留存。可用独立TEST_ONLY Git fixture验证blob与PID分支，不改ART源码/不伪真审查原件/不commit共享repo；若需toy Git commit仅在新retained fixture，清楚TEST_ONLY。原则是对两diff给能复现的事实，不泛审全仓、不跑研究大数据。
