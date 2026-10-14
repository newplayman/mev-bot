unattended, do not ask Proceed. Execute the full task now; a plan alone is a failed delivery.
禁止 rm/unlink/shutil.rmtree/os.remove/TempDir 自动清理/覆盖重建，产物只追加到新路径；验收先 grep 交付脚本与 diff 中这些调用，命中先停止执行该版本并让执行器机械替换后复跑；实质内容按原证据保留，不因此否掉实质内容。
临时目录用 tempfile.mkdtemp() 或 Rust tempfile.keep()/into_path() 只建不删、留给系统清理；禁 TemporaryDirectory/TempDir Drop 自动删。
1. **脚本里禁止预先写死任何结论性句子。** 所有结论句必须由判据变量拼装、能随数据翻转。
   明确告知「结论为负是可接受、甚至预期的结果，不要粉饰」。
2. **禁止用形容词替代计算。** 任何「一致 / 印证 / 接近 / 优于 / 充裕 / 稳健」必须紧跟数值与差值；
   做不出换算就写「无法折算，原因是 X」。
3. **判据退化要自己发现并报告。** 分母接近 0、某档 n 过小时显式标 DEGENERATE 并排除出总判，
   不得混入总裁决。
一级11:10执行器纠偏，明确派你 agy gemini-3.8-flash-medium；新OUT唯一产物，仅该OUT写入。只读源/交付，不改源/测试/branch/生产，不SSH/RPC/HTTP/key/sign/send，不spawn后台、不管理生产PID、不git提交。每case<=60秒/内存300MiB，前台脚本实际stdout/exit，先AST/rg防删。任何钱包keyfixture内容不得打印。最终未commit不可冒终验PASS，草稿发现写PRE_REVIEW；root后续提供finalSHA再执行最终验收，11:35交本轮结果。
CWD=/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/onchain-arbitrage-research-b5afe3
OUT=/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/agy-gates-next-20261014T113216Z-d9a352/probe-lite-readonly-draft/network-retry1-2a1e28
DATA=/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112
一级11:14+用户授权独立冒烟<=150行预备（备而不用，R9/R10最后harness机会），这是全新任务非第三同spec轮。你只agy写readonly部分/设计完整<=150行core的接口，禁止签名/钱包key读取/广播/真实RPC/SSH/生产部署。签名/发送代码将另交codex luna high（已在paid部署码finish后接，不你代写）。readonly core段建议<=70行，以便签/feeledger/收尾段80行合成完整<=150，不能偷偷外调4500行旧harness逃linebudget。只引用stdlib/eth_abi/eth_utils/rlp等基础库，不import旧sender/paid gate。固定Base8453公开owner0xA66a5FF884Cd651145dd0297CF61D77024C38Fa3/contract0x67d8300Eb619e2199D1b1FF3B90E3bbc19f78DaF/market9103c3b4e834476c9a62ea009ba2c884ee42e94e6e314a26f04d312434191836/borrower085f06b314c71849288b9636ea73fe570d5dde2f。现data_sha fc430afa155960fb685e7d8202e50173981c8de42325cb9ae08c75b953e62893，现固定calldata可从本地原R5proof raw提取unsigned.summary（不读钱包fixture，不打印大量整hex）。fixed gas200000/minProfit链上1、预期healthy早退0xddeb79ba；只4护栏minProfit链上校验/gas上限/日预算/停止file，但仍不是授权降低现S1原封的限额：草稿要明确需要新spec/新auth决定最终目标/<=3/strict<.1/window/费/nonce/receipt/资产收尾保留哪些，由一级审，不自行执行。原R5300仍禁reset或混keyed paid，public HTTP1.05/no key2；只读干跑allPASS才可AUTH无钱包读取。提供readonly模块函数prepare(public_identity, pinned_constants, rpc_fn,stop_paths,day_budget_readonly)→unsigned tx/trace，返回symboltrace当前position+market+健康eth_call nonce最新/pending费用余额codehash/owner/时间块必须全部实读而非模板snapshot；起草阶段用mockresponse标synthetic。不硬编码PASS，unknown STOP；关键输入/参数全部scope说明。交接口/完整core行数预算表与未来luna需要的签名边界schema、最少6离线反例实际stdout/exit、rawfixtures标签。不生成可执行真钱授权，不实际RPC，只新OUT文件。12:00草稿目标。
首轮medium4769因SSL UNEXPECTED_EOF/grpc2无代码退出；本轮同medium唯一网络重试，0真实RPC/key/签广播/SSH不变。只从固定R5 opportunity/calldata和代码常量读取你需要的信息，不整段展开旧2800+行sender。≤70行readonly段、接口prepare供luna签边界，最少6真实离线反例就交，不扩工作。报告新OUT，旧log保。
