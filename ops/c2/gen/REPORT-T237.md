[DONE] T237 dRPC 改用本地预付累计口径；提供商查询关闭，离线实现继续

时间：2026-10-15T18:11:17.083853+00:00。依据：INBOX 2026-10-15T18:03Z 及本会话一级新令。

已关闭 T236 的 provider 查询待办：不再查后台、不生成/读取 Stats Bearer、不动账号。原 BLOCKED 报告与证据原样保留，后续以本条更新为准。

预付基准 $10（10/14），本地原账累计支出 ≥$7 报一级，≥$8 停付费。日 1.9M CU/$0.57、日 50%/80% 告警、429 共享暂停、发出即记、失败/重试计账、坏账 disabled 均不动；不以月预算为停实现或缩范围理由。不通过重置账本消除累计。

实核：18:06Z 只读生产账本副本 seq1109/SHA 1ba808fc44b10f1074ecded61c03d026e214e837a8752b214d6b6433bd012852；首笔 paid 为 2026-10-14T12:00:50.308471Z，自预付起累计 11900 CU/$0.003570；本日 4580 CU/$0.001374。这是本地权威支出口径，不声称 provider 真实余额。

冻结 observer_paid_min.py SHA 8451481e26eb13eaf3c02eba9959477364ac5ef95b664668a816c2732f77ce4b 未改。_read_ledger 的 totalpaid 跨日/月累计，call_paid 在读 key/dispatch 前拒绝累计或下一次最坏费用触及 $8；现有硬闸已覆盖新停止阈值。

新只读工具 ops/c2/gen/drpc_local_prepaid_watch.py 对已钉 SHA 的账本副本复用冻结账本解析器，给出 $7 告警/$8 停付费判据，不写原账、不调用 provider/RPC、不启停进程。6 个边界与冻结 _within_budget 一致，NaN/Infinity/负值 3/3 拒绝。当前 recharge_alert=false、stop_paid=false。此工具为 root 自写小型只读核实工具，尚未声称非作者复核或上线。

运行接线状态：当前无新付费运行。$8 原有硬闸已存在；$7 检查器仅已备，未安装在线告警守护。下一份试跑/运行包须列明周期检查与独立告警回执，达到 $7 直接报一级；告警不向冻结原账写不兼容事件，坏账/未知按 disabled。仍按原流程单独报批运行，不以本报告作为运行授权。

实际证据目录：/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/drpc-local-prepaid-t237-lxttz1gn
- CURRENT-LOCAL-REPORT.json：CLI 实跑结果。
- BOUNDARY-CHECKS.json：6 边界+3 坏值实际断言，冻结模块 SHA。
- ORIGIN.json / PRODUCTION-LEDGER-SNAPSHOT.jsonl：只读来源及原件。

本任务 provider 请求0、生产RPC0、付费0、原账写入0、生产启停0。T235 agy flash-high6057 实现继续，18:10Z 进程活，未因费用问题中断；交付与验收另报。
