T1K-GAS-SHAPE-ADDENDUM：本轮原文资金条件，非优化，立即纳入T566六项收口。
1. T551 exec_sim.gas_used来自REVM，gas_cost=1.3*used*baseFee，不能把它标gas_includes_l1=true冒实际RH estimateGas含L1证据。正式readonly/签前必须走已审自建节点读取来源对最终实际字节shape核真实gas（owner/from、to、value0、N_obs+1/deadline/minProfit等最终字段一致）并绑定原raw/区块/来源/SHA。未有真实证据即不具生产ready；缺失/回滚/shape不一致即拒。单测可合成明确标记，不冒真实RPC证据；本代码离线阶段仍0真实key/签发，实际发送机readonly后续独立阶段执行，不预读真实key。
2. 真实纯V3 golden source130原minProfit=14373384492287，低于现固定非零margin2e13，只作纯V3与exactBOUND正例，完整金额闸应拒。原字节/原SHA98caa9b4/minProfit完整保留，不为通过伪改真实golden或降低地板。整条send_once/CLI正控用标清synthetic且金额合格的数据或真正满足原地板的真实候选，二者分报。
3. 增反例：REVM模型值无真实含L1 raw不能给gas证；估gas对cd0或N+8旧shape、签名shape新N+1不匹配拒；source130原字节金额拒（但BOUND/纯V3过）；合成正控不冒实盘收益。所有六冻结pin与其它资金闸不动。
本提示是给已在途T566原作者的补充，不起第二作者/不修改旧specSHA，不发生产动作。
