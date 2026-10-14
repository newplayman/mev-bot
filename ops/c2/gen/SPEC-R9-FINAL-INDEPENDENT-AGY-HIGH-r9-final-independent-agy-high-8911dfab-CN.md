unattended, do not ask Proceed. Execute the full task now; a plan alone is a failed delivery.
禁止 rm/unlink/shutil.rmtree/os.remove/TempDir 自动清理/覆盖重建，产物只追加到新路径；验收先 grep 交付脚本与 diff 中这些调用，命中先停止执行该版本并让执行器机械替换后复跑；实质内容按原证据保留，不因此否掉实质内容。
临时目录用 tempfile.mkdtemp() 或 Rust tempfile.keep()/into_path() 只建不删、留给系统清理；禁 TemporaryDirectory/TempDir Drop 自动删。
1. **脚本里禁止预先写死任何结论性句子。** 所有结论句必须由判据变量拼装、能随数据翻转。
   明确告知「结论为负是可接受、甚至预期的结果，不要粉饰」。
2. **禁止用形容词替代计算。** 任何「一致 / 印证 / 接近 / 优于 / 充裕 / 稳健」必须紧跟数值与差值；
   做不出换算就写「无法折算，原因是 X」。
3. **判据退化要自己发现并报告。** 分母接近 0、某档 n 过小时显式标 DEGENERATE 并排除出总判，
   不得混入总裁决。
一级11:10执行器纠偏，明确派你 agy gemini-3.8-flash-high；新OUT唯一产物，仅该OUT写入。只读源/交付，不改源/测试/branch/生产，不SSH/RPC/HTTP/key/sign/send，不spawn后台、不管理生产PID、不git提交。每case<=60秒/内存300MiB，前台脚本实际stdout/exit，先AST/rg防删。任何钱包keyfixture内容不得打印。最终未commit不可冒终验PASS，草稿发现写PRE_REVIEW；root后续提供finalSHA再执行最终验收，11:35交本轮结果。
CWD=/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/onchain-arbitrage-research-b5afe3
OUT=/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/r9-final-independent-agy-high-8911dfab
R9独立第2质量轮：首medium预审报告文字与JSON矛盾（JSON白名单已A实现却写未改）；main spy没提供所有真实fixture就BLOCKED，不能据此真判断break；stage packager硬只2files/testR7替换旧testSender且fixed16pins事实上旧16包含2testfiles，会17失败，校验最终3源文件不同。一级规则质量fail一次high，执行gemini-3.8-flash-high，仅只读审查/离线counter，不改作者/R9配置/生产/钱包/SSH/RPC、不提交。
作者唯一WT=/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-c112-r9-fnCWSC。当前作者6定向测过/CLI实际调用readonly _submit_fast，mock32RPC rem195，在跑冻结5298矩阵+原artifact全套。root将在 OUT/FINAL_READY.json写最终commit/SHA和raw evidence，未收到final仅PRE_REVIEW不得最终ACCEPT。先准备只读审查，不等静态headmockPASS掩缺。既有作者baseline2fc/5917但可能多commits，要求祖先不是强硬directparent；核base2fc..final整体code变更只有sender.py/test_sender.py/test_smoke_r7.py（自有REPORT.md可有不影响source），全代码SHA一致，worktree相关code clean/其余未追踪report如实列，不清理。
必须真main CLI --smoke --stop-before-sign→预飞signal自取(当前latest位置/market/calldatafc4健康selector)→只读mode真实_submit_fast→late smoke_current_position_signal(codehash/owner/latestpendingNonce/balance/GPO/minimal refresh max3)→final shared prepare/time ≤5→sign前STOP。不loadKey/Account/sign/send；publicowner identity允许注入但keyloader不能stub成PASS，原live路径不能无授权去private。预飞也physical1.05且最后物理边界sleep-after-dispatch .1/.4/1.5必须有效，不只Sender函数；header-age墙钟/mono actuallatest8s delay不可双计或漏canonical，cached旧head+慢canonical拒绝。固定headfixture仅功能，需实际推进2秒区块动态response4phase*2delay原529SHA只码mockHTTP不真实请求。proto constructorreadonlyTrue不绕budget/STOP/fee/registry，aliasRPC选择与未来real相同，nonce/fees UNKNOWN不得PASS。
root userA级budgetstart142/postdry164/sign82/R5300不reset。固定registry588bb46c/dry op b196ca91/currentroot账73，把真实73 raw不含position/market部分明确synthetic。新请求phasebounds原60+82若实际改超60要列userapprovedlimit，不偷降余量。三policy反例内白名单pausable/外拒/大小写，源码<=10line改变已有函数使用不新增allowlist/registry。source/fees/nonce签前all trace seq/raw/block PASS关联，源constant0key不算证据，独立audithooks实际零key/sign/send。
不要自行重复全部170suite168s若作者最终同SHA已全raw有；抽跑实际main陈旧模板→dynamichead全path正例(具备完整raw fixturesartifact)以及STOP/预算/空仓/健康非selector/feeUNKNOWN/reorg/时间等负例所必要的测试，程序并不拿constructor容易False作为测试替代。stageprep同时只读核dryrunner r16与finalCLI结构，实际17pins/测试校验支持合理新增tests，不删除旧pin，最终冻结数报告可17而非硬16；生产runtime14原文件sha无漂。
新的独立结果报告<120行，数字必须脚本变量/JSON一一一致，不能说工程资格或发真交易已PASS。最终尚无SHA时回已证/缺证条，不为了截止制造ACCEPT。需要proof/artifactfreeze路径参考root原DATA/s1-smoke-r7-stage-prep-bbde511e0af543b6bf2a6b7c68093bf2/mirror/tools/base_liq/out/MorphoLiquidator.sol/MorphoLiquidator.json，不能重新Forge换同名artifact。head/cached/data来源都是假chain明确，不RPC。11:58独立验收目标，root最终真stage干跑与原文必须自己完成。
