[ESCALATE] T128：费用双边界窄修组件接受，生产发送资格保持阻断。

- 31420独审已退出，原25测试exit0；40counter exit0仅表示脚本跑完，不表示断言全通过。29SOURCE/39DELIVERY同4091bb0c…候选，配置4派生SHA变动/35leaf不变。
- 根按原JSON重算：helper20/20、有效费用协调器8/8、其他风控8/8符合预期；baseFee超固定maxFee +1及翻倍拒绝，maxFee>3latestBF也拒绝。
- 原另4失败为评审夹具污染：run_counterexamples.py第188/249行把None/bool替换为100M正常baseFee。不能据此声称生产缺值放行。
- 根只补该4项：原始None/True分别送两实际协调器，经真实read_latest_snapshot后均在第1次RPC返回FRESH_BASE_FEE_UNKNOWN；原stdout/exit0留新路径，无真实网络/签名/submit。
- 36原有效+4纠正输入case支持窄费用组件接受；不采review自写REJECT/DEGENERATE等判词，也不以25单测数量推断生产成功率。
- 本轮无资金code修改。SOURCE4091bb0ce98c2b6d3e984c1443e45fd0f62842347cba23ab7cc28b9043c44563冻结，授权5358不变。
- 缺口：发送机同SHA真实只读未做，命令仍ROOT/INPUTS占位；正式qualification/一级trust链缺，不能凭本组件审查自造生产接受文书。CREATE/早退与ARB/NI/L1其他未证项分阶段列UNKNOWN，不合并假PASS。
- 已将组件核验与缺口报一级，未向t2下批次指令，未要求用户重贴授权。本轮0真实RPC/SSH/key/生产锁账/签发。
- 证据：/Volumes/My Passport/Local-Migrations/codex-t2/c2liq/root-fee-review-intake-20261015T0430Z/{root-reconcile.json,corrected.stdout,corrected.exit,review-frozen-sha.json}；16个独审原件已另冻结。
- T127回声去重；普查提速38145/离线分析38851与AMD实际采集/编译继续，G1仍1/20。
