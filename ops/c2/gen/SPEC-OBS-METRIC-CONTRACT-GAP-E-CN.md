unattended, do not ask Proceed. Execute the full task now; a plan alone is a failed delivery.
禁止 rm/unlink/shutil.rmtree/os.remove/TempDir 自动清理/覆盖重建，产物只追加到新路径；验收先 grep 交付脚本与 diff 中这些调用，命中先停止执行该版本并让执行器机械替换后复跑；实质内容按原证据保留，不因此否掉实质内容。
临时目录用 tempfile.mkdtemp() 或 Rust tempfile.keep()/into_path() 只建不删、留给系统清理；禁 TemporaryDirectory/TempDir Drop 自动删。
1. **脚本里禁止预先写死任何结论性句子。** 所有结论句必须由判据变量拼装、能随数据翻转。
   明确告知「结论为负是可接受、甚至预期的结果，不要粉饰」。
2. **禁止用形容词替代计算。** 任何「一致 / 印证 / 接近 / 优于 / 充裕 / 稳健」必须紧跟数值与差值；
   做不出换算就写「无法折算，原因是 X」。
3. **判据退化要自己发现并报告。** 分母接近 0、某档 n 过小时显式标 DEGENERATE 并排除出总判，
   不得混入总裁决。
执行器codex gpt-6-luna high（paid transport/部署代码例外），新窄任务不是旧helper同规格第三轮。一级14:10已批准<=20行telemetry契约补丁+gapE一次重试；你只写码/测试/离线准备，不真实部署/SSH/RPC/key。
先读本task根spec和ops/c2/gen/REPORT-T102.md，不import root cwd未追踪lite源！所有exec显式workdir你的新独立WT，apply_patch绝对路径；可基ffa39e26e9d0dc818ffbfd51b466c40d95054147新branch/WT，OUT新唯一，原e5源/141旧metric不覆盖删。
真实阻断root0RPC复现：gapD newobserver162306/monitor162307在13:59:37被monitor误停。141个实际transport metric全没有method字段，safealias=drpc_paid/is429bool/各httpstatus可用；controller read_metrics要求3method报RuntimeError paid_metric_method_unknown。stop_run先SIGTERM162306成功，然后再读同坏metric又异常，未落watch-failure.json，最终stdout仅RuntimeError。已停止，cursor52598483/gaps7，D [52595089,52598361)3272blocks保，S0 3696337/908277活，U26D599177不动。
核心新源码修复<=20增删行（transport producer+stop_run）：transport真实finally落metric加method原始白名单入参，所有成功/http429/body429/408/异常都带method，禁止造默认eth_call掩盖head/log；stop_run无论metric畸形/坏行都先保存停止证据(PID/原reason/精确raw校验error/成功TERM/样本数/UNKNOWN metrics，不记0)，不可二次异常吞stop证据。函数所有坏metric分支是真实反例测试，核心超过20拒/报不擅扩大。
之后离线gapE deployment常量/metadata需同步完整diff列明（这属于14:10已准本次新E与PID现场更新，不借其改预算/权利）：OLD_PID162306 dead/OLD_CURSOR52598483/OLD_GAP_COUNT7/前module gen SHA525444bd...810d58/新transportSHA实际冻/canonical仍5ead。gap验证末D from52595089 to_exclusive52598361/count7；newE head-20标签UNOBSERVED_STOPPED_20261014E，停机区间追加gapE，不删任何旧状态；RUN_ID新唯一不可复用D。新active快照仍由root现场核后新建，profile从前D保存deployment载入；CU账原ledger起始prefix一直续，动态新anchor，不重置任何账/跨key，core107/1.9M$.57/月当前10/余额2/50-80alerts/3.4-1.4 caps/公共22head/整机pause不变，S1R5不动。
保rev3有界startup readiness+完整600s从ready开始（不能误用oldHB）；原68加producer集成反例跑同SHA。必须测实际Drpc transport生成head/getLogs/eth_call三种rows直接交实际controller read_metrics，每种成功/body429/http429/408/timeout包含method且泄漏0真实URL，fixtures不能自己给fake metric手填method骗过；坏metric引stop的record总存在，UNKNOWN字段非0。有stop结果也不能自己重启，用户14:10只准root复验后E一次，失败只停保报一级。
代码commit/clean/SHA/fullstdout/exit+ROOT-REVIEW+全bundle/controller/commands（不运行）的自包含交付，14:30Z目标。R2lite仍最高不占用该worker，读only/metadataprep不要钱路径越界，300MB/只新OUT，不后台。
