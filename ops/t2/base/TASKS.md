# t2-base 任务表

| 编号 | 状态 | 执行器 | 工作树或日志 | 开始 UTC | 下一检查点 | 备注 |
|---|---|---|---|---|---|---|
| T-000 | 完成 | 二级接手核实（未派三级） | wt-base-line；REPORT-T000.md | 2026-10-08T16:02:13Z | 等待 INBOX 指令 | 仅接手对账与文档提交 |
| T-001 | 首轮成果已合并；30 天统计阻塞 | luna-medium / t001_entry | /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-base-T001 | 2026-10-08T16:03:35Z | 一级安排 30 天覆盖与正确 OP RPC | HEAD b80d7806；二级独立核验 chainId 8453 / code 4369 bytes；首轮预算非永久硬限 |
| T-002 | [DONE] 验收通过已合并 | luna-medium / t002_rpc | /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-base-T002 | 2026-10-08T16:03:35Z | 等待一级后续指令 | 客户端 HEAD d00a4d98；11 mock；二级跨日/月 2 项通过，修复有效失败 1 次；最终区间汇总 HEAD 6dda7e9c |
| T-003 | [ESCALATE] 两次用量验收不通过；数据已保留合并 | luna-medium / t003_census | /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-base-T003 | 2026-10-08T16:03:35Z | 一级裁决累计计数缺口与后续历史覆盖 | HEAD 5f201700；91/91 pair、1 笔清算；11 mock；零计数与早期 17 请求去重来源缺失，累计仅 225–242 |
