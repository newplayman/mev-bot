# t2-base 任务表

| 编号 | 状态 | 执行器 | 工作树或日志 | 开始 UTC | 下一检查点 | 备注 |
|---|---|---|---|---|---|---|
| T-000 | 完成 | 二级接手核实（未派三级） | wt-base-line；REPORT-T000.md | 2026-10-08T16:02:13Z | 等待 INBOX 指令 | 仅接手对账与文档提交 |
| T-001 | 执行中（第 1 次） | luna-medium / t001_entry | /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-base-T001 | 2026-10-08T16:03:35Z | 官方地址 manifest、链上核验、矩阵与报告 | 用户 16:04Z 指令恢复；地址优先传 T-003；初始调用预算 3000 |
| T-002 | 执行中（第 1 次） | luna-medium / t002_rpc | /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-base-T002 | 2026-10-08T16:03:35Z | 只读客户端、mock 测试、真实能力表 | 仅 Alchemy Base/OP HTTP + 公共端点，空变量跳过；初始调用预算 3000 |
| T-003 | 执行中（第 1 次，抓数待地址核验） | luna-medium / t003_census | /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-base-T003 | 2026-10-08T16:03:35Z | 普查框架/mock 测试、T-001 地址后真实采集 | 先 Base 后 OP；初始调用预算 5000、数据 <5 GB；完整性须明确 |
