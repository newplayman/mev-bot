# t2-base 任务表

| 编号 | 状态 | 执行器 | 工作树或日志 | 开始 UTC | 下一检查点 | 备注 |
|---|---|---|---|---|---|---|
| T-000 | 完成 | 二级接手核实（未派三级） | wt-base-line；REPORT-T000.md | 2026-10-08T16:02:13Z | 等待 INBOX 指令 | 仅接手对账与文档提交 |
| T-001 | 首轮交付，统计阻塞待合并 | luna-medium / t001_entry | /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-base-T001 | 2026-10-08T16:03:35Z | 二级复核 SHA 06ab784f、证据与合并 | Base 地址/code/raw log 已交接；30 天计数缺口，OP 配置错链 |
| T-002 | 修复验收问题（有效失败 1 次） | luna-medium / t002_rpc | /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-base-T002 | 2026-10-08T16:03:35Z | 修复同月跨日重启清月累计及运行中 rollover；补测试 | b4e7be7 首轮：8 mock 通过，二级关键抽跑通过；额度跨日缺陷未合并 |
| T-003 | 执行中（第 1 次，抓数待地址核验） | luna-medium / t003_census | /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-base-T003 | 2026-10-08T16:03:35Z | 普查框架/mock 测试、T-001 地址后真实采集 | 先 Base 后 OP；初始调用预算 5000、数据 <5 GB；完整性须明确 |
