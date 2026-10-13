[DONE] 一级11:32Z趋势例外：新机observer已恢复；P1两项在跑（2026-10-13T11:43:45.273869+00:00）
- 438283→2684789，c158 blob/SHA远端核一致，--no-key2；S0 2133741/908277仍原PID。
- 前HB11:31:23 cursor52526187→后HB11:37:16 cursor52551036/lag0/fresh=true；11:42:19实时cursor52551180继续推进、已96事件。后续HBfresh=false，独立30min<150仍待证，不称性能PASS。
- 24838块gap52526188–52551025显式UNBACKFILLED；backup保留；TERM60s后核旧PID退出才继续替换，未KILL。
- 归档前无条件跳链头保证现版不具备，已ESCALATE；P1以真实lag4000主动gap/head-5+stalehead测试修复，监测3500预警。
- 89806报告部分接受纠正Base2s/块/.5块/s、MC3样本合包、旧链状态保护，拒绝空事件省HF查询。
- 新P1 agy medium：code65416/65734、diag65429/65737；deadline10/14 00Z最终两机连续30min稳定<150；本轮code交13:00、监测交12:30，<=200免费HTTP独立预算、禁key2。
- 详细REPORT-OBS-NEW-MACHINE-DEPLOY.md、REPORT-OBS-PERF-REPLAN-ACCEPT.md及两份SPEC。S1真实预飞/新范围预算仍待一级；不追加旧超额预算、不签发。
