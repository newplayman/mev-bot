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
OUT=/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/agy-r9-paid-review-20261014T111327Z-5d808359/g1g3-reconciliation-audit
DATA=/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112
新增资格收口核对，不重做缺state研究/第三质量轮。只读 ops/c2/gen/REPORT-G1-2-R2-PARTIAL-CLOSE.md、REPORT-G3-PARTIAL-EXIT-R2-CLOSE.md、REPORT-G3-NEVM-PARTIAL-ACCEPT.md、TASKS/STATUS_BOARD最新，核已报告数字对真实RESULT/CSV/SHA是否一致，G1②③⑤/B5G3哪些还有UNKNOWN，不能把“完整工程资格PASS”或state缺失当策略证伪。G1raw DATA/g1-2-r2-network-fallback-d3fb4f62/preflight-20261014T094238Z summarySHA978236c4d0014e417923370585f941a731ff066faa62a18ffbfad6fc32e51cae/406trace STATE_MISS无causalprice，G3 partial DATA/g3-partial-residual-table-20261014T074355Z-fc0f2e30/out/partial_residual_table.csv SHA604c5d.../2472rows2221positions85multi336pairs median1165.5 blocks changed213/336，277distincttx而421positionevents不能谎称perlog；30EXEC2pairs991857/987399blk。G3Exit DATA/g3-exit-r2-f47a3646/30+241tables：仅addr/id事实接受，18ERC4626/12PT/21RWA无interface证不采、82unsupported收益/即时/0资本拒；nevm两表241授权UNKNOWN。核所有数实际读表可变重算产JSON，不抄结论。交新资格余额表每条fact/sourceSHA/rawcolumn/UNKNOWN理由/下个有意义证据（不派新任务），可供一级审LIVE第6条池factory与逐资产核要求仍待实际S1收口后改。0RPC/HTTP/SSH/环境调整/生产，产物仅新OUT，不碰S1代码。