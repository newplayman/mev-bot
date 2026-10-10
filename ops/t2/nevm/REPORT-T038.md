[DONE] N015 MultiversX high拒收；luna medium冻结数据接续

- T037部分是通知回流，不重复派；实际处理MultiversX high退出。
- 源f634346b38c46557140bd0bb768cd1dd378472ce；git status为空、runner rc0。
- 实跑n015_multiversx_verify.py --self-test exit0，6合成测试及三真实排除例输出。
- 二级独立三冻结tx hash/owner/status/fee/SHA与原始缓存匹配，费用687106840000000/407303230000000/429185000000000 attoEGLD。
- 高档不可用：distinct函数直接len(events)无去重；SCR完整性无失败结果即True，无真实跨shard/缺节点闭合证明。
- 实际显式合成反例：senderShard0/receiverShard1、results空、两个完全相同POOL事件，strict=True/scr_complete=True/swaps2；误判复现。
- worker缺SCR负例仅自设missing_scr旗标，不检真实空树；6测试通过不能证通用判据。
- HIGH/T2-HIGH-FAIL.json与T2-COUNTEREXAMPLE.json保存代码与输入证据；旧0/921与全量strict宣称不采。
- 全链严格/日毛利/日净额/可达/执行成本覆盖比UNKNOWN，原始局部账本可保留，分类待证。
- v2两agy档各失败1次，实派codex gpt-6-luna medium一次45min，仅冻结缓存、网络请求禁用，允许raw-only+UNKNOWN有限交付。
- 独立wt-nevm-n015-multiversx-luna/nevm/n015-multiversx-luna；runner10968/watcher10969；截止UTC 2026-10-10T22:37:09.075907+00:00。
- 2026-10-10T21:52:36.670180+00:00 一次kill0/ENDED核实5运行>=3；模型/PID/名单见T2-RUNNING-AFTER-T038.json。
- N003/TASKS/中文报告/状态板更新；不合未证通用代码，无第三独立审/模型监督/轮询，watcher通知后续。
