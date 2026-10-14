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
OUT=/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/agy-r9-paid-review-20261014T111327Z-5d808359/r9-stageprep-review
DATA=/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112
接续 DATA/r9-stage-prep-44e94089-8522-4994-b12b-fd43b404a648/REPORT.md 与latest local-source-bundle-draft-r2.py/remote-stage-builder-draft.py/dryrun-audit-runner-draft-r15.py（按目录实际文件名定位）；root已审缺deploy receipt/tx方法、parser完整URL、source actualfixedN2publicnode/drpc、structuredJSON而非字串、63pre-reserve边界、remote无authorgit、start142/post164。作者只sender.py和test_smoke_r7.py改，不是old test_sender.py，所以新的stage16pins须测试pin集合按final实际diff；不要写历史/复制key。准备新OUT修正草稿，保旧版本；rootSSH执行前review你草稿，不你部署。冻结从rootMETA ops/c2/gen/S1-R8-FINAL-FROZEN-ACTIVE.json定位原stage16pins(7206)/cfgad9/registry588b/firstproofec0，所有14/15未变物理bytes保留，newstage open x。git final对象本地核后嵌入byte SHA bundle，remote不用git且旧stage/R5ledger/work空不动。仅审计脚本无签路径，HTTP methodallowlist/gettx+receipt/两publichost，key-open/Account.sign/fromkey硬拒，R5本体rawledger共享529合法write白名单，work/STOP禁止write；audit AST先scan。runtime realdryrun全部stepPASS并structsignedFalse广播false/stop boundary，physical1.05时刻记录可观测真实HTTP不可偷偷补sleep伪造作者PASS；看服务器venv stdlib subprocess file-b import依赖是否先离线预热，audit hook别误拒正常stdlib导入（旧0RPCselfcheck曾合法file-b）。dryrun真实由root计R5最多63，start>=142/post>=164，userA裁已固定。给脚本命令、离线负例tests实际 stdout/exit，不只是设计。