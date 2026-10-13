[ESCALATE] U26D30min监视部分接受；新机仍未更换（2026-10-13T08:16:21Z）
- 三级5680退出，无最终REPORT，日志显示harness终止后台task；二级只接受实存raw61样本，不凭DONE通知判完成。
- 07:40:37→08:10:38Z1801.31秒，599177全程alive、推进847块；外部lag20–119全<150，gap1未增且UNBACKFILLED[52526121,52543427]完整，key2/journal无新增。
- fresh仅6/61，heartbeat年龄最大124.63s；07:54新增一次drpc eth_call408（83019bytes）；publicnode无新增错误，RSS47504–55688KiB。
- 08:12Z二级SSH另核原部署SHA保持c15806a9，599177存活/处理块52544835，data_fresh仍false，日志累计2次408。
- 一级明确lag/gap条件已满足；二级monitor spec对“正常”的解释还含fresh/无新增错误。该差异已ESCALATE请一级裁决，不能冒称用户增加硬门槛或自行放行异常窗口。
- 原始报告/证据：ops/c2/gen/REPORT-OBS-U26D-MONITOR.md；DATA/observer-u26d-monitor-20261013/raw_samples.jsonl、parent-summary.json、parent-after.log。
- 已派agy medium只读离线OBS-BATCH-DIAG33758/守护34156，不改代码/生产、不再发RPC、不重跑长监视；分析catchup/HB与85k multicall408，并交≤30行建议。
- 新机438283及S02133741/908277不动；Mac同步2976/退出守护2981仍绑U26D599177。
- S1-SMOKE-EXEC-V1 luna11498/守护12420仍在跑，实际签名广播未授权；两个独立待办在跑，交付后继续验收。
