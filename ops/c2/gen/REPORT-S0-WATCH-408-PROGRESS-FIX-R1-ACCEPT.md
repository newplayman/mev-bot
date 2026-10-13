[DONE] 408实现首medium31554已验REJECT-1，升high第二质量轮，未合入/部署。

- 四源blob与报告一致，二级专题6tests/0.041s OK；原report120tests/3.12s没有完整全回归stdout/exit可核，仅接受真实6项，不当120真PASS。源码/测试SHA与blob在DATA/parent-review/manifest.json。
- 独立真实watch loop反例：precompute经真实消费者传3重复/quote_block1/no_route_quote/amountNone/routeNone行，watch_size1→coverage3.0，429下仍存正式cache。不是成功current quote，违反有界成功coverage/不以未知当成功；counterexamples.json留证。
- 状态异常fallback还可能在RpcTimeout后重跑pb.collect_state完整state，state子包已成功部分重复发送未证；报告caps450/120/2400专题实际cap5不等全证明；id1 payload估计未核实际serializer/id。正确保留真实部分，但不签READY。
- 候选路径新RpcTimeout继承RpcFailure可命中现UNKNOWN持久分支，不要从源码存在就声称line339实际已续走，须真实candidate run_loop mock。未擅修改candidate/hostguard/S1。
- 同任务high R2 PID71514/guard72119 PPID1、deadline19:50Z：严格成功行schema/当前块/去重/stop reason与覆盖0..1、边界物理预算/未重发成功state、候选408后下一行连续。首medium质量失败一次，第二质量轮不第三。
