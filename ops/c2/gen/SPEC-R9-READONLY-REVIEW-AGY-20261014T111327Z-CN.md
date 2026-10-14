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
OUT=/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/agy-r9-paid-review-20261014T111327Z-5d808359/r9-readonly-review
DATA=/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112
R9真CLI预审与独立反例。读 ops/t2/c112/SPEC-S1-SMOKE-R9-PREFLIGHT-SIGNAL-FULL-DRYRUN-CN.md 和 ops/t2/cgen/R9-RULINGS-NEEDED.md末节。接续 DATA/r9-independent-b0cde066-c9e0-4d92-9880-015400e0cb0d/REPORT.md。候选 /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-c112-r9-fnCWSC，作者t2/r9_preflight_signal唯一，不要另写实现。基线2fcfc956/5917。当前共同prepare_submission仅final latest/canonical，CLI仍preflight开头自取signal后15请求，未走正式late smoke_current_position_signal的owner/code/nonce/balance/GPO准备，容易>5blk。当前SmokeReadOnlyRPC.call min1.0且物理urlopen无1.05最后锁，而Sender_budgeted才有1.05。优先准备并真离线跑真实main入口spy/trap+慢链头/旧模板counter，0真实RPC/key/sign/send，所有真实HTTP用Mockurlopen但逻辑Sender/prepare不stub PASS；用真实固定registry/op SHA+73raw响应(位置/market无原73、合成须标清)。DATA/s1-smoke-r5-budget-20261013/stage-check/r5-checks/preflight-20261013T2047Z/opportunity.jsonl SHA b196ca9191050a52b476a7c79d5300300ea3f4c5334717045120917184f2bfd7；registry DATA/s1-smoke-exec-r3-20261013/stage_payload/registry.json SHA588bb46c。profileR5300原73，启动142/干跑余164/签时82已一级A裁。三pausable反例已批准≤10行onlyexistingexactaddress issuer function，测试真实fixedrow不可改false掩bug。开发期反例与finaltest分开，不重复全量跑168s无必要；counter实际stdout+源码SHA/AST调用可达性。若作者final未知回精确缺陷和调用链不称PASS。