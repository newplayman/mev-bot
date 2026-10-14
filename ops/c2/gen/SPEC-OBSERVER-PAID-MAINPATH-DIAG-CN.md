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
一级12:10Z只读要求：paid主取块仍publicnode、自报head陈旧；重启前必须先查根因。默认agy gemini-3.8-flash-medium，只读源码和本地原始证据，不改代码/生产/SSH/RPC/HTTP/key/钱包/签发/服务/PID。仅OUT新文件，前台，不清理、不背景；单case<=60s/300MiB。12:35Z交。
OUT=/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/observer-paid-mainpath-diag-d5a7e5eb
证据snapshot.stdout为一次0RPC/0key SSH采回的真实最后状态：paid observer55624被既有监视器600s失败停，21点/601.403s lag21→157/+136，paid165 calls429/4080，paused0/gap6不增；tail停前最后有166paid metrics。不能自动重启，不再真实请求。
冻结WT=/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-observer-paid-drpc-10usd-20261014T1057Z，commit d16a62e1bc54834b204f4b861188dd3aa1a4de1f。源码tools/onchain_research/{gen_c112_base_shadow.py,drpc_free_keyed_transport.py,observer_paid_min.py}，sourceSHA afa07f31eed308f7c29e5b129fae3c373dcf275ae85df0b224ef67d46f26e6e5。deployment/root smallhelper路径=/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/observer-paid-drpc-10usd-20261014T1057Z/deploy-r2/root-init-fix-73886b60，samples final-window.stdout、initial-state.stdout真实始末/源码未改变。
回答4题：①head实际method/端点选择（主循环preferred drpc公共，initial active由持久状态，heartbeat head可能整轮处理间陈旧；不要active_endpoint名称即全部调用同端点）②getLogs/blockReceipts/txReceipt/eth_call每类实际走公共还是paid，rpc_call仅eth_call有free_router是授权范围，不是配错paidkey③空块/普通Morpho/清算每块请求构成，静态精确行号+必要小mockspy调用生产process_block记录methods，fake不同case数需动态翻转，缺完整trace实测无法精确写UNKNOWN不拿静态猜测当真实HTTP计数④最小修订方案（batchgetLogs+onlyreceiptforLiquidation异步、不阻塞cursor/移paid主方法等）：先按≤1.4稳态/3.4追平、日1.9M/$0.57、本月10/月17/余额<=2本地限制算可行性，用已知官方methodCU/未知写UNKNOWN；不改上限，不部署、不再跳头。
重算真实21样本首尾/OLS/推进blocks-per-s/实际head增长/paid429分母，gate累计跨旧runs不能误作本轮计数；除headrequests22+metrics166，其它方法缺本轮完整HTTP日志就明确无法实测。保护两S0 alive、key2累计0如有真实字段可报。把heartbeat stale head与真实监视器head逐样本对照，模型不得被HB自报lag误导。
仅分析或接口草案；可能futureCODE任务需一级审批生产部署。报告<=100行，dynamic JSON numbers+source SHA/file:line+原始stdout/exit，一样例spy无完整环境不能冒PASS，结论负接受。不给R9换公共预算和keyed，S1独立原300/public1rps不动。
