[DONE] T-003 指令与转交状态核对；启动准备由 t2-p4 完成并获一级验收

本轮按提醒读取 T-003 及其后续更正。`ops/t2/node/INBOX.md:37` 的最新指令为：

> T-003 已转交新指挥 t2-p4，本线不要做 T-003，继续 T-002（B′）。

因此本线没有重复部署、节点构建或修改 int4 文档。该任务在 t2-p4 被编号为 T-001；其 `ops/t2/p4/REPORT-T001.md` 首行 `[DONE] T-001 7bc6a80e7af8fa26467e7b918441f6d3be742340`，明确列出文档、节点 release+live 构建、build-info、未武装校验、税缓存正负断言、bridge 部署与 help 结果。

更直接的验收依据：`ops/t2/p4/INBOX.md:42` 一级 13:05Z 已标 T-001 ACCEPT，记录独立节点核实二进制三处hash一致、features=[live]、test_bypasses_compiled=false、PREFLIGHT=PASS、不武装仅剩RH_LIVE_ARMED错误、税缓存正负断言通过，文档7bc6a80e已推送。这里只核对已有报告与一级回执，不宣称本线重新运行这些节点命令。

现有启动文档：`ops/rusthot/P4_LAUNCH_COMMANDS_CN.md`。t2-p4 后续正式输入及用户执行包也由其负责，状态板已有该线独立条目；本线不改其文件、分支或状态行。

t2-node 继续保持 T-002 待批状态：55ba672a已推送、全部本地验收完成；新节点目录缺失，源码包和不覆盖准备脚本已就绪，上传/解包待一级批准，见 REPORT-T002.md。未碰~/rh、武装变量、资金或服务。停止等待 INBOX。

核对时间：2026-10-07 13:27:54Z
