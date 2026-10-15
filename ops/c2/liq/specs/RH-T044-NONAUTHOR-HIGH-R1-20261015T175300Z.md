unattended, do not ask Proceed. Execute the full task now; a plan alone is a failed delivery.
禁止 rm/unlink/shutil.rmtree/os.remove/TempDir 自动清理/覆盖重建；产物只追加到新路径；禁宽ps/args/cmdline/environ，已知PID只查安全字段；禁止读取key/secrets。临时目录仅mkdtemp只建不删。

T233：一级17:51要求生产慢线sender四验之第一验，非作者gemini-3.8-flash-high独审+离线golden接口准备。CWD=/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-rh-t044-nonauthor-high-r1-20261015T175436Z，唯一可写OUT=/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-rh-t044-nonauthor-high-r1-20261015T175436Z/evidence-20261015T175436Z；18min短单。不得修改发送/签名/nonce/资金代码，源只读；0SSH/0联网/真实RPC/生产锁账/签发，不指令t2。先禁删AST/diff扫描，再复制必要代码到OUT阻网测试，保留输出。
ROOT=/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/onchain-arbitrage-research-b5afe3
候选 ROOT/ops/c2/liq/rh-slow-arb-sender-T044-20261016T173500Z，最新交付REPORT-SOL-SENDER-DELIVERY.md（旧REPORT-T044称缺sender已过时，不据旧报告定失败），production_arb_sender.py当前有源码。source/依赖/root_manifest.json须自己逐项核，冻结SHA以实际采样为准且核读前后无变。
T045共用候选 ROOT/ops/c2/liq/rh-t045-rh-early-smoke-r8-second-fix-20261016T000000Z（native_wei预期78646f76bdc9127dd74efd32f809895712ec1370c7bf101a237d15d51dcce4e5）；但T044目前文件可能仍91660c72…/BASE路径R8。一级明确“native新78646f76必须审”——同时审这两个版本及实际import/module resolution，分清只是审了某文件、实际用哪份。若有版本/授权/行数漂移一次明确报，不擅自同步/修源。
规格ROOT/ops/c2/liq/rh-production-arb-sender-spec-20261015T164412Z（SPEC、R2对照表、c3b4用户代码授权/T217/T224解释）；用户t2窗口原话按ROOT/ops/t2/liq/MSGLOG.md近期段只读核。R2常设信封5358cf6c…/value0/零本金闪电贷+minProfit、日1e15/累计2e15/余额底4e14，所有既有停止条件不动；行数放宽只认本人原话，不凭作者自述。

核验重点：native_wei的arb _load/evaluate两点例外与T045对账改动是否兼容；只用审过R2FileSigner/AuditedOfficialSubmit原语，不重写或调用CREATE高层；incomplete/slack/route身份全来自原件，不能信producer布尔；N−2/N−1/N独立块原件而非采样跨度；receipt链/canonical≥15/本地钱包flock单nonce/C006真journal/STOP/day+168h预算/unknown reserved/ETH+WETH与每跳币余额及allowance不变量/费用min双边界/submit一次无fallback无重试。签名tx字节不能写日志或落盘；key只安全引用。前台cache后台来源/250ms原子epoch不应因异步变成绕新鲜度；第三方依赖SHA需真实解释器可验证。

真实录制输入已在 ROOT/ops/c2/liq/r4-first-positive-three-blocks-20261015T174500Z（6条模拟raw，候选slack0/incomplete，本应拒绝慢线发送，不能补成slack2）。给真实golden接口离线喂原件，验证从候选到实际拒绝/假signer边界每段mono计时；不能为得到成功把资格/来源/容量缺字段填0/True。若缺三连续块正例，只能报告正向golden PENDING；合成用例通过不是四验完成。无需用CREATE15raw。审查测试作者45用例与原R8的90回归区分，保持真实计数，针对关键风险增≥3有效反例。逐段真实/合成/网络延迟分列，目标≤10ms不能拿5条fake<50ms充数。

交付review.json+source hashes+manifest闭包验证+实际raw stdout/stderr/exit+file:line一次性缺口；off-line golden结果（拒例也可）与实盘同CLI readonly到签前输入/命令/隔离/依赖准备稿，供root后续执行。非作者身份来自派单SHA/模型可核证，不要求活PID；不造level1/用户授权、不发真钱。每项四验独立状态如实PENDING，禁止整体假ACCEPT。

1. **脚本里禁止预先写死任何结论性句子。** 所有结论句必须由判据变量拼装、能随数据翻转。
   明确告知「结论为负是可接受、甚至预期的结果，不要粉饰」。
2. **禁止用形容词替代计算。** 任何「一致 / 印证 / 接近 / 优于 / 充裕 / 稳健」必须紧跟数值与差值；
   做不出换算就写「无法折算，原因是 X」。
3. **判据退化要自己发现并报告。** 分母接近 0、某档 n 过小时显式标 DEGENERATE 并排除出总判，
   不得混入总裁决。
