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
一级11:14Z已授权R9/R10为harness最后机会；c2自验R9真实新机dry-run发现预飞物理HTTP间隔闸缺口，现开R10独立窄scope。执行器codex gpt-6-luna high，仅发送码路径例外；只写码+offline测试，不SSH/RPC/key/sign/broadcast，不自行复核/派codex只读。优先最高，最终码12:30Z/一级原文目标12:40Z。
唯一父R9=389b6777c600332431aaf423c16012d22aa92255/sender6481e0d521f2deae86613375e8d03dc98e9960ede8b49b57e7295c1f642777bc。从它开独立新WT/分支，不改R9/R8/生产stage。保原三代码结果，不重做未证缺陷；只有sender.py/test_sender.py/test_smoke_r7.py所必要窄补。
实证OUT=/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/r9-final-root-stage-8fe26c56，real-trace.stdout包含真实审计trace/CLI JSON；real-dryrun-r19.stdout/stderr/exit。2个公共base.drpc.org真实HTTP200，第3 eth_getCode在urlopen物理边界被审计器拒，原账73→76，现224余量。故不是RPC403/429，不得改审计阈值或让wrapper补睡掩源码缺口。第一r18 /dev/null框架问题0RPC已机械纠正，非钱code不需你修。
根因sender.SmokeReadOnlyRPC._call_guarded仅529guard min1.05+_shared_host_dispatch(native排队戳)；guard/nativestamp到actualurlopen可能有延迟，下一次native间隔足但HTTP实际gap不足。Sender._budgeted_rpc已有共享_SMOKE_PHYSICAL_HTTP_LOCK/_LAST_START与sleep到>=1.05物理边界，readOnly预飞目前没走它。
只补真实SmokeReadOnlyRPC网络分支最终urllib.request.urlopen前同一个全局物理锁/上次发出mono+sleep循环，实际urlopen开始作为戳，锁至少包physicalopen调用；与预算/529/nativeguard不冲突。优先复用现成全局锁，不另起重复状态；不要改fake transport时间/掩期望，测试标synthetic。生产代码新增<=20行，超过报c2，不扩scope。无需变manifest的旧14、registry/P7/target/collateralpolicy/fees/STOP/142-164-82/300/最大3健康刷新等。
测试必须实际SmokeReadOnlyRPC.call通到urllib.request.urlopen mock物理开始点，两次请求(native dispatch之后额外.1/.4/1.5s延迟)记录actual start，各间隔>=1.05，无guard时间戳冒充。复用冻结529原文件SHA，不编造定时fallback；加readonly预飞→Sender._budgeted_rpc交界共用最后physical戳至少1反例；0网络/0key/0sign/broadcast，temp mkdtemp只建不删。实请求由c2下次冻结stage干跑，不由你做。
冻结artifact=/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/s1-smoke-r7-stage-prep-bbde511e0af543b6bf2a6b7c68093bf2/mirror/tools/base_liq/out/MorphoLiquidator.sol/MorphoLiquidator.json，SHA df62ebaf4ed02bd0189ae030162fb1e7f9394a87aaf0cc731221c556f415aa5b；复制缺项到新路径，绝不重编覆盖。全R9 179+新增测试、4phase×2delay8矩阵、原R8sender物理延迟3cases仍通过，实际stdout/exit/SHA，diffcheck，提交only相关3源，保自有report不清理。最终代码冻结后提供finalcommit/3SHA/raw179+N及8trace，便于agy独立审查和rootstage。
不掩R9真CLI下游UNKNOWN：都是早RPC第三次失败后未达到，不擅扩修费用/owner/round。若下次真stage又harness失败，本line不做R11，转<=150行lite草稿+新授权，且同样真实fullreadonly先PASS。真实交易仍用户本人在t2-c112当轮贴，不开批、不催。
