[DONE] T105 — Scallop high 两轮部分接受，观测top1未通过
UTC 2026-10-11T12:09:21.043065+00:00；high12:05:54Z rc0，source b346d4e6；tracked clean，旧空.tmp仍保留未删除。
- 新38response SHA/bytes实际逐份核，实际7 unittest OK；3真实digest原event字段抽核。
- 两canonicaltypes/19typeOrigins真实；V2发现956events，首轮v1=0不得推协议0，已纠正。
- 独立CSV/raw重算956events/405digest/23event liquidators，top1=668/956=69.874477%，超过60%。
- 60cursor链终页均核；30相邻区间afterCheckpoint/beforeCheckpoint共享端点，无重叠/补采证据。
- 排他语义下内部29checkpoint可能漏；未证明含边界，完整覆盖/全窗总数与份额不接受，仅已见下界/已见份额。
- 截止窗内时间过滤已核；未知边界缺口不能宣称全链收益为零，不开启第三轮。
- 部署反汇编有market::assert_whitelist_access，但成员配置/函数实现未核，权限结论有限。
- USD奖励/decimal/分配/净额UNKNOWN；观测集中度不通过，暂不接经济深挖。
- 重启需完整边界证据与新30天top1<60%、事件>0、actor>=3；不自行长采/影子。
- ACCEPTED_PARTIAL_T105与T2_AUDIT_T105冻结；本线doc纠正worker完整声明，未合入误判coverage工具。
- TASKS/状态板/EXECUTOR_STATE关闭本题；其他既定执行器/脚本照原计划，结束不轮询。
