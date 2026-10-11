[DONE] T112 — Sui触发器两轮部分验收，必要小修后计数观察实际启动
UTC 2026-10-11T12:58:55.070747+00:00；high rc0，worker tracked未commit；原交付冻结ACCEPTED_PARTIAL_T112，不伪报新sourcecommit。
- high旧smoke13响应SHA核实，但NAVI用了旧部署地址而非已证事件origin；0/COMPLETE裁决拒收作废。
- NF既有raw可证NAVI事件origin1e4a13a0…，2242历史事件；Suilend originf95b0614…366历史事件。
- scheduler用slot当天而非前日：小修--date为前UTC日；checkpoint排他边界扩1后按timestamp精筛。
- 二级保留原版，RUNTIME_T112显式注明修复；早停>200保部分下界、错误notify主worktree。
- 小修后U26D nice10/RAM512MiB/public free，bounded180s/30attempt smoke正常退出。
- 新smoke12原文响应SHA/bytes已核；10/10 NAVI36event/36tx、Suilend0所查类型；三NAVI新raw字段核。
- 当前所查已知类型游标终止不等于未来新类型全集；不声称全协议/未来完全覆盖。
- 根测试count>200与price未知、前日窗口、>200早停partial三逻辑PASS；合成测试不是实际交易。
- 最终early-stop补丁已双端SHA核及离线测试；live smoke使用此前修正版本，限制明确保留。
- 三远端文件SHA与本地一致；无私钥/key/交易/账号/绕IP/cron/生产修改。
- count-only scheduler53542/watch53543实际ps/RSS核；首次10/12 07Z、末次11/10 07Z，每次前UTC日。
- bonus换算仍未实现，两协议恒UNKNOWN；完整count OR bonus触发器尚未就绪，仅计数下界>200可报警。
- 每次600attempt/.1rps/50共享页/30min/1GiB月/单响应8MiB；UNKNOWN有通知，不自动派模型重开研究。
- 二档后按常设规则接受可用计数范围，未证奖励不追加经济模型；NC迁移/ND照原计划。
- TASKS/状态板/closeout/状态更新，结束不轮询；证据T2_AUDIT_T112，runtime STARTED/PS_AUDIT。
- 通知工具代码核实需T2_NAME/nevm与已识别DONE标签，补齐后替换本题待机轻量PID；旧53201/53202已停，不影响collector/其他线。
