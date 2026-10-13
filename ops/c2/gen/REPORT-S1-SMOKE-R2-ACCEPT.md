[DONE] S1-SMOKE-PREP-R2 两轮后部分接受（一级07:20Z裁决），完整执行仍未通过
- 二级独立复跑：117 tests in 10.432s / OK；S0 100 passed in 2.87s。原始日志DATA/gen/c2/c112/s1-smoke-prep-r2-20261013/parent-review/。
- 接受只读固定块RPC采集/正式calldata复用/结构化输出/未知L1fee拒绝与prelaunch无读数时拒绝，不把它当完整smoke执行。
- 原stage汇总FILES29 MATCH29 MISMATCH0仅为三级摘要，未逐文件二级复核远端29项；本地manifest候选SHA与代码交付已核，后续新task重新钉最终stage清单。
- 已抽查原始生产预飞JSON：8次publicnode，固定块52543106，nonce latest/pending1/1，余额0.019989266450208067ETH，ETHUSD2528.86069931。
- owner/链ID/余额等通过；预期codehash pin缺失、ledger缺失、无健康机会输入/L1fee，实测状态BLOCKED而非全PASS。
- 两轮后止于部分接受，不发第三轮同spec。原始三级报告ops/t2/c112/REPORT-S1-SMOKE-PREP-R2.md保留局限。
- 一级新裁决：一次性prelaunch免费预算100、≤1rps、禁key2；完整发送/回执另立新任务，smoke独立开关无须live=true；codehash/止损账本/L1fee须预飞实证，缺一项不得通过。
- 授权原文由一级在新步骤全PASS后另拟；现在不签名、不广播、不改生产live配置/账本或停止开关。
