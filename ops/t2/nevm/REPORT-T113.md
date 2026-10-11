[DONE] T113 — NC迁移准备部分验收，安全接棒控制器high一次实派
UTC 2026-10-11T13:10:31.835778+00:00；medium7ca84877 rc0，tracked clean；迁移尚未完成，远端collector未起。
- 3个稳定Gnosis raw文件SHA独立核实，success receipt/tx sender/failed receipt字段已抽；两项mapping/ledger pytest实际PASS。
- 预同步目录仍不完整，不当一致快照；旧累计request ledger与manifest活跃值不拿冻结SHA证明。
- handover实际SIGSTOP launcher后用kill-0等child消失；child自然结束却可Z未reap，脚本会超时无法接棒。
- 脚本还缺EXIT/INT/TERM恢复launcher保障；首轮控制代码拒收，未发signal，不硬杀当前window。
- 本题high第二档一次45min，修Z/race/身份/恢复、稳定final snapshot、SHA/路径映射、原budget/deadline续接。
- 原accepted numeric requests_used完整继承，缺逐请求字段只报告UNKNOWN，不增collector重写/捏造历史账本。
- 只小写ssh u26d，本题目录/nice10/RAM3GiB/nevm合计3GiB，数据预算NC8GiB/全机10GiB。
- 原截止2026-10-12T06:50:21.650437Z不变，remote续采按实际剩余hours，不重置300k共享额度。
- worker仅准备/测试/只读同步，不signal真实NC/启动long；二级验后执行安全接棒。
- high executor55441/runner55438/watcher55439实际ps已核，截止2026-10-11T13:55:01.014941+00:00。
- 旧run97716/97719仍运行，当前child需执行前重新pin；既有ND与Sui count-only watcher照计划。
- FROZEN_T113/T2_AUDIT_T113留首轮证据；TASKS/状态板/EXECUTOR_STATE更新，派完结束不轮询。
