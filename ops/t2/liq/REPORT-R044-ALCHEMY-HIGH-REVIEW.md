[ESCALATE] R044 Alchemy覆盖率验收口径需一级澄清；原档原预算小返修继续，尚未部署/未启动真实RPC。
flash-high提交68f10b51c2b6196033350722064de567bbd34966，tracked clean，worker52498正常exit0。
根实跑acceptance15项+controller4项PASS；真实13/3409=>13/3422=0.003798948，字段与窗口裁剪修正。
独立反例jobs_ok13但缺jobs_failed，仍被当failed0/COMPLETE；原执行器原预算内返修一次。
返修PID53736，wrapper53735，独立守护53737；截止仍2026-10-10T18:32:17.912262+00:00，不增预算。
关键口径：现engine canonical_head_subscription=false，只处理NodeFullLog；corpus/decision没有空块ACK。
因此日志有事件块数/全链块数≠全链已处理覆盖率；按现口径无法证明≥95%，不能伪称PASS。
可裁决方案A：coverage指bridge逐块完整交付≥95%，另核引擎接收watchlist事件完整性。
可裁决方案B：保持engine实际处理全链≥95%，另批准canonical head ACK代码/构建补丁，现d343二进制不具证据。
本线未自行换口径，保留failclosed；此处为spec/现引擎接口不匹配，不计模型失败升级。
12rps/12000与100000限额、env引用与原包保留；真实冒烟待可核验判据闭合后启动，不越过PASS跑2h。
证据T001/R044-ALCHEMY-HIGH-REVIEW.json及小返修spec；已通知一级。
