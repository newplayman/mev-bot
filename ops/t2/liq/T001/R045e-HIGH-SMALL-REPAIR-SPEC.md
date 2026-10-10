unattended, do not ask Proceed. Execute the full task now; a plan alone is a failed delivery.
R045e-high原档一次小返修，gemini-3.8-flash-high，原绝对截止22:27:46Z不延长；仅liq/r045e-high本树。本轮根14tests、真实40183去重/3104完整块/175反向模式/173exactmatches复算一致，raw3 gas核过。旧175的staticfee证据仍未核实，不可称VERIFIED。根review T001/R045e-HIGH-REVIEW.json已复制。
先读本树ops/t2/liq/T001/R045e-HIGH-SPEC.md的全部硬线。继续离线零RPC零网络，不花预算搜新资料，不扩大到Ohio/secret/env/key3/feed/真钱，不删除、不改他人树或共享INBOXTASKS，不spawn。
仅最小收尾，不要求找到新的已验证fee，只要正确缺证降级并有效交付：
1. metadata整数与venue标签不是staticfee primary证据。增加明确fee_proof gate（primary_source原始字节SHA/path、exact池/fee/静态语义映射一致），没有已冻结可核证据的175默认CANDIDATE_CROSS_FEE_METADATA_UNVERIFIED。不要自造proof/拿registrySHA冒充官方Initialize proof。本轮可严格VERIFIED=0；保留候选175/金额对消173作为受限模式研究，并把元数据fee与exec_fee各列raw值及证据UNKNOWN，不丢真实候选。若实现提供可注入proof，只作为测试fixture且不得进入真数据；无时间可以严格样本全UNKNOWN。report严分candidate/verified/economicDEGENERATE，三个数不能混。三个真实案例仍列候选、完整txhash/池ID/可信logs/gas_wei/Transfer raw_units；不声称收益。
2. parse warnings必须进入failclosed：有可识别Swap主题但ABI/manager/Algebra错误、log_conflict就整tx严格 UNKNOWN_PARSE，不能忽略第三条坏swap然后剩余两条冒充完整两池。即使只有两正常+一坏日志，VERIFIED与候选都不应假称整tx两池；可保留UNKNOWN明细。receipt source conflict必须隔离受影响hash，不只记录count然后first/last-wins继续分析。log重复相同去重、冲突UNKNOWN。run_pipeline要传递loader的conflict hash，productionhelper/测试确认真实路径生效，不只测警告list。
3. load_receipts_from_rpc_cache只有成功list blockReceipts才算complete（空list成功算0事件完整），非list error/null不能因key可解析就加入complete_blocks；partial/malformedreceipt不冒充完整。失败原始响应数/parsewarn明确。加counterexample：eth_getBlockReceipts["0x123"]返回error dict，complete=0；emptylist complete=1。真实3104原成功blocks应该不变。
4. 报告首行真正[DONE]开头，不能# [DONE]；≤30行，全部n/top1从变量。缺证候选需LOW_COST_STANDBY+已验证n0经济DEGENERATE，绝不放弃。缺decimals用raw_units不把所有token叫wei；fee/static/source UNKNOWN具体说明。三档与DEGENERATE分开，不从候选n大推经济有效样本n。一个token正净流不是全交易利润；native/pricing/cost UNKNOWN保持。之前报告3rd样例金额不对消仅graph方向模式，这个限制写清。
5. 所有本轮产物/tmp/tests默认E2E只 /Volumes/My Passport/Local-Migrations/codex-t2/r045/R045e-high-small-repair/data。不覆写medium out/r045e或high/data/root-review，保留43a166fd旧报告/history。再跑14tests+以上counterexamples，完整pipeline真数据新dir，交manifest/coverage/gaps/候选CSV/严格CSV（可以空）/summary/commands实际输出。仅提交code/tests动态ops/t2/liq/REPORT-R045e.md，data不用整包git。commit/status/SHA后退出待根。原预算一次小修，完成未知也交，不接下一任务。

1. **脚本里禁止预先写死任何结论性句子。** 所有结论句必须由判据变量拼装、能随数据翻转。
   明确告知「结论为负是可接受、甚至预期的结果，不要粉饰」。
2. **禁止用形容词替代计算。** 任何「一致 / 印证 / 接近 / 优于 / 充裕 / 稳健」必须紧跟数值与差值；
   做不出换算就写「无法折算，原因是 X」。
3. **判据退化要自己发现并报告。** 分母接近 0、某档 n 过小时显式标 DEGENERATE 并排除出总判，
   不得混入总裁决。

