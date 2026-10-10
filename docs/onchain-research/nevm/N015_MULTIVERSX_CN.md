# N015 MultiversX 高档验收状态

- [DONE] high严格普查拒收；源f634346b，原自测6合成+3real输出exit0。
- 三冻结tx hash/owner/status/fee/SHA与原始缓存匹配；局部原始费用证据保留。
- distinct swap仅取event长度无真正去重；SCR缺失/跨shard未闭合默认True。
- 显式反例：不同shard、空SCR树、两个同一POOL同一内容事件，仍strict=True，已实际复现。
- 旧0/921与严格全覆盖不采；全链严格/日净额/可达/成本覆盖比UNKNOWN，三档待证。
- medium与high各实际失败1次，v2 luna medium45min冻结缓存接续，0网络、可交raw-only+UNKNOWN。
- 证据：MULTIVERSX/HIGH/T2-HIGH-FAIL.json、T2-COUNTEREXAMPLE.json、T2-RAW3-VERIFY.json、LUNA_MEDIUM/STARTED.json。
