unattended, do not ask Proceed. Execute the full task now; a plan alone is a failed delivery.
禁止 rm/unlink/shutil.rmtree/os.remove/TempDir 自动清理/覆盖重建，产物只追加到新路径；验收先 grep 交付脚本与 diff 中这些调用，命中先停止执行该版本并让执行器机械替换后复跑；实质内容按原证据保留，不因此否掉实质内容。
临时目录用 tempfile.mkdtemp() 或 Rust tempfile.keep()/into_path() 只建不删、留给系统清理；禁 TemporaryDirectory/TempDir Drop 自动删。
1. **脚本里禁止预先写死任何结论性句子。** 所有结论句必须由判据变量拼装、能随数据翻转。
   明确告知「结论为负是可接受、甚至预期的结果，不要粉饰」。
2. **禁止用形容词替代计算。** 任何「一致 / 印证 / 接近 / 优于 / 充裕 / 稳健」必须紧跟数值与差值；
   做不出换算就写「无法折算，原因是 X」。
3. **判据退化要自己发现并报告。** 分母接近 0、某档 n 过小时显式标 DEGENERATE 并排除出总判，
   不得混入总裁决。
默认agy gemini-3.8-flash-medium，只读baseline/离线fixture/新stageprep方案，不写资金或gas初始化/签名/发送码。OUT=/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/probe-lite-baseline-stageprep-a27cfc7f，仅此OUT open x，禁止SSH/HTTP/RPC/API/key/生产/git/source修改，<300MB/15min。独立lite完整runtime将由luna编，不重复写sender；只做能改变准入闸的证据。
先读root新money spec /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/onchain-arbitrage-research-b5afe3/ops/c2/gen/SPEC-S1-PROBE-LITE-MONEY-COMPLETE-CN.md及最新user13:40（R5 work空不用gas账；新唯一gas目录，链上nonce等R4baseline1后初始化0，dry不写）；旧gas账缺失不作0，只有nonce相同证明的基线方案。RPC原R5limit300 used87余213不能reset/加额，原529guard/native1rps/physical1.15，dry后>=164/start142/sign82。
本地证据：/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/r10-final-root-stage-85646534（真实trace/ROOTsummary/17pin d569/source062/原87budget）。读取mirror/firstproof-r3/initial_state_proof.json（具体目录在money spec）SHA ec0...，latest/pending1/deploymentNonce0。R10 raw CLI trace实际最新nonce读数需从其rpc raw SHA映射本地已归档ledger/raw，不要新网络；缺actual值则UNKNOWN请root提取原raw。别把claimnonce1当独立实测。确认所有R4-R10报告均未发送与baseline关系、gas帐初始化0证据前提分清。R5 work STOP/哨兵从root13:21/13:32snapshot为空，只读审查此不代表其他production_STOP缺失无视。
产LITE-BASELINE-REVIEW.md/RESULT.json，逐证据file/SHA；冻结目标calldata来源opportunities.r3模板/批准固定hashfc430，仅提供安全不带key的离线fixture(JSON健康RPCError/正常call/nonce1vs2/feeUNKNOWN/stop等)和新stage build/0RPC加载/dry audit适配建议，任何script先rg/AST无删除且只OUT建文件不改源，不要脚本写死PASS/zeroevent。ready之前只PREP，不finalreview，不做180s全套、不mock结论替真dry。剩余请求213，提出lite全path数值budget上界而不是空说够用。14:00Z交。
