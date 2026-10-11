[ESCALATE] R046两路已验收：A局部通过但未READY；B high仍有误阳性，未合入，已notify一级。
A返修8981d64d，新aarch64 SHA2b4a8c0af0cd4703b910e18993a8ddd3ce8eba2a30228f4cafa113cffe17b705，根复算一致。
R029执行器离线日志82818/82818哈希相同、178 type4恢复；仍有1个0x4e UNKNOWN，不能视为全量PASS。
A根抽测unsupported metadata/sender recovery failure：2 passed0.16s；执行器31 passed2skipped/cargo15。
A实时Unix fanout只有设计、未实现；新SHA及0x4e处理待一级裁决，不自行重启。
原Ohio run08:23:15Z仅13.35s，102messages/1039tx，exit2 trailing RLP data；UNKNOWN已停，probes0/gas$0，原产物保留。
B代码1727faf4/最终855e2b1c，执行器18PASS；根V2/V3/V4+原反例4PASS0.03s。
B根新反例：亏损闭环100入/80出，额外mint100→executor，错误n_eligible_arbs1/start_gain80/delta0.0001ms，期望0。
B高档已试完，整包不收口不合入；套利利润归因需排除外来mint/捐赠，交一级，不用sol、不第三轮自派。
探针离线medium worker39442/guard39443，截止09:25:34Z；R041复用、25official25BR、随机swap及只读fanout适配，默认UNARMED。
录制未连续满1h，探针运行闸门不满足；当前禁止重连/发交易，无需重复询问既有授权。
验收json见T001/R046A-ROOT-REVIEW-0841.json、R046B-ROOT-REVIEW-0841.json；diff在外置R046-root-review-20261011T0841Z。
真实对手Delta/我方基准/可赢性均NOT_MEASURED，不能推导收益或付费价值。
LB真实key2五分钟PASS392HTTP/3016CU/116poolOK；夜间23:50Z–02:00Z已排controller37137/guard37135，不重复启动。
