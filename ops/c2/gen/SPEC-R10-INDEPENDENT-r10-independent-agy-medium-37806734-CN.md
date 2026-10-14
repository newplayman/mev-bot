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
R10独立审查，默认agy gemini-3.8-flash-medium，只读码/测试/原始证据，不改源/生产/SSH/RPC/key/sign/send/git。不后台，只新OUT实测前台。最终finalReady未到只PRE_REVIEW，码未冻结不得ACCEPT，12:33Z。
WT=/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-c112-r10-readonly-physical-boundary，精确父389b6777c600332431aaf423c16012d22aa92255。目标只SmokeReadOnlyRPC真实网络分支复用现有_SMOKE_PHYSICAL_HTTP_LOCK/_LAST_START，并同Sender._budgeted_rpc分享发送边界时戳；真实urlopen开始戳不是HOST guard/native排队戳。生产变更<=20行，其他179tests+8矩阵/fees/14216482/R5300/最大3轮/codehash/registry/calldata/noLIVE不动。
R9实际阻断证据=/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/r9-final-root-stage-8fe26c56/real-trace.stdout：2公共HTTP200，第3物理gap<1.05socket前审计拒；R5used76余224。这是真的预飞物理间隔缺口，不能改wrapper补sleep冒翻转。
core固定artifactSHA df62ebaf...实际文件=/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/s1-smoke-r7-stage-prep-bbde511e0af543b6bf2a6b7c68093bf2/mirror/tools/base_liq/out/MorphoLiquidator.sol/MorphoLiquidator.json；原529守卫SHA 529614648d479ca024a9276910effbe8a06cea4df7cccd1467790f7b30827a0b，新stage保R8的14runtime。不要拿authorWT无关guard3f60当stage漂移。本次stage可以reuse已审builder17pin，manifest/runtime都必须实际核。
必须跑actual SmokeReadOnlyRPC.call urllib.urlopen mock的物理start，guard/nativedispatch后delay.1/.4/1.5实反例均>=1.05，readonly→Sender._budgeted_rpc交界同戳保护，在source branch spy断言同物理函数/锁，不把transport假request或仅原Sender测试当覆盖。将延迟stub注入生产realopen之前，0真RPC/key/sign/send。测试case每<=60s，报告数值/traceactualstdout/exit/SHA，AST禁清理。
验证readonly健康RPCError body0xddeb79ba正确保持源处理，反例stop/预算/nonce仍不需重复180s全矩阵若作者最终SHA原始全量+8trace已到；自行抽跑必要3delay/交界/main budget tests。严禁硬编码key/sign/send零当实际测试；真实tests断言或root的审计events才证据。
root将OUT/FINAL_READY.json给最终commit/三SHA/完整suite/raw8矩阵证据，未到不得终验ACCEPT。root对最终SHA全diff+baseline389新范围清晰，源工作区代码clean/报告未追踪列不删。若只是脚本写好不能判code已冻/全飞PASS。可出counter PRE_REVIEW后等待ready小次数低成本，勿每秒poll。

OUT=/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/r10-independent-agy-medium-37806734
