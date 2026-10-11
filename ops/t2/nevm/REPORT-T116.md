[DONE] T116 — N-C停止源已验断点，最终同步与U26D续采控制实启
UTC 2026-10-11T14:11:50.051837+00:00；同时落实用户14:30 amd-mi50进程读取/新鲜度新规则。
- T114 controller rc20报launcher PID复用；实际是退出僵尸command变化导致false-positive。
- 原Mac runner97716/launcher97719/child58983现已全部退出，无需再停机，无新signal。
- campaign rc2，summary_rc0；manifest已保存9完成/70待处理，共27,355请求；未耗尽300k预算。
- 完成Gnosis10/08 h00–h07与Base一个分层窗口；三链整体/全日覆盖/利润仍未终验，Arc待采。
- manifest/request_ledger两读SHA稳定；原始SHA见T2_AUDIT_T116，不把活目录预同步当断点。
- 二级必要小修source-already-stopped路径要求三PID全部不存在，否则拒绝；实际active-PID反例PASS。
- controller跳过已结束handover，继续新final snapshot/全raw SHA/原字节ledger/路径ID验证及remote guard。
- 实际U26D MemAvailable9748920KiB/盘剩30598888KiB；其它nevm659620B；snapshot_final不存在通过。
- 新controller94956/runner94955实际ps核；有限结束通知已挂，当前进入验证/同步，远端collector尚未核PID。
- 原Oct12 06:50:21.650437Z/300k/8GiB与public RPC rates不变；不重置账本/不新增模型。
- 自动summary仅部分产物，不采信未核经济判词；原raw保留，最终同步后再核远端PID/计数续接。
- 14:30 amd-mi50禁止无过滤ps/ps aux/cmdline；只自有pgrep -f或ps -o pid,comm。
- amd新鲜度改eth_syncing=false且最新块距今≤10s，取代旧>50块暂停口径；nice10/≤16线程不变。
- 本线无amd作业，不连接家庭节点/触nitro；U26D外部API不适用RH新鲜度闸门。
- EXECUTOR_STATE移除已停旧NC PID，TASKS/状态板更新；结束不轮询，等控制完成通知。
