unattended, do not ask Proceed. Execute the full task now; a plan alone is a failed delivery.
你是三级luna medium，自己本地执行，不再委派/MCP/Gemini/agy/其他模型/子agent；原预算一次小返修，截止2026-10-11T03:21:26.089915Z不变，不升级不加预算。原spec0网络/RPC/SSH/key3/env/secret/钱包/节点/真钱/删除/reset/他人branch等硬线继续。
根首验8c84b1a6：unittest实跑8OK(0.000s)，但全是executor_flows/helper常量，未运行analyze/run生产现金流判据。当前8SURPLUS/7NONPOSITIVE不能作为验收数据。发现需小修：
1 receipt自身bn/index/from/to必须与候选一致，全部Transfer及Swap log transactionHash/blockNumber/blockHash/transactionIndex逐项与receipt一致，缺失UNKNOWN，坏数字捕获不崩溃。c来自L，错误from/to不能捏造executor。fulltx conflicts隔离，txvalue blockHash也匹配（未完全证UNKNOWN）；负gas/price拒绝非负计算，txvalue不可负。
2 当前union空时all(otherassets==0) vacuous把无执行地址cashflow标LOG_ONLY_SAME_TOKEN_ZERO_DUST：改closure判据要求明确的主资产入/出观测、执行地址可归因和所有相关asset已观测，空日志/只有内部转移/第三方收款不能当闭环/资本0。受益地址未识别就是ATTRIBUTION_UNKNOWN。仅有日志正值还是OBSERVED_LOG_SURPLUS，不VERIFIED_PROFIT。
3 provenance和candidate input/source expectedSHA需在真实分析前比固定manifest验，任何mismatch STOP/FAIL_CLOSED不可照样写SURPLUS。当前source_hash_audit只事后记不阻断，须修；流式读所需行而非每条readlines整份100MB多次。code/test/source/output都核SHA，旧产物保留，新repair目录。
4 加至少真实production analyze()/run()端到端fixture（合成完整receipt缓存/候选/SHA，产出CSV/summary断言）：合法四swap+两个执行地址内部流抵消；from==to一次；只有pool或第三方收入/无executorTransfer不能shape closed；missing字段/blockHash冲突/receiptbn或from错/removed/malformed/failed/conflicting隔离；负gas；跨币gas分列；另一asset负流不能closed；tamper sourceSHA必须停止且不产成功报告。原test同名helper可保留，但至少核心pipeline被实际运行。允许增加参数注入fixture输入；不要更改其他研究文件。
5 三实际样本选SURPLUS/非正或UNKNOWN类别，raw完整tx hash bn idxTransfer/log/topics/data来源路径行SHA，根可逐字核；不足类别如实标未观测。report≤30需要由summary逐项给实际count8等不能泛述，重新跑15并manifestSHA；source frozen unchanged。
6 economic_verified_count当前economic_profit全部硬UNKNOWN，无balance/trace实际proof也要明示固定未评估、不是可验证正负profit分类器。schema允许给missingproof原因，不创造balance/trace证明。完整raw流不用人为假0/nativeUSD。完成commit/status退出守护通知根，不自己notify一级或再派。
1. **脚本里禁止预先写死任何结论性句子。** 所有结论句必须由判据变量拼装、能随数据翻转。
   明确告知「结论为负是可接受、甚至预期的结果，不要粉饰」。
2. **禁止用形容词替代计算。** 任何「一致 / 印证 / 接近 / 优于 / 充裕 / 稳健」必须紧跟数值与差值；
   做不出换算就写「无法折算，原因是 X」。
3. **判据退化要自己发现并报告。** 分母接近 0、某档 n 过小时显式标 DEGENERATE 并排除出总判，
   不得混入总裁决。

