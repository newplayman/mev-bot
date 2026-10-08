# t2-base 任务表

| 编号 | 状态 | 执行器 | 工作树或日志 | 开始 UTC | 下一检查点 | 备注 |
|---|---|---|---|---|---|---|
| T-000 | 完成 | 二级接手核实（未派三级） | wt-base-line；REPORT-T000.md | 2026-10-08T16:02:13Z | 等待 INBOX 指令 | 仅接手对账与文档提交 |
| T-001 | R-001 部分验收关闭，已合并 | luna-medium / t001_entry | /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-base-T001 | 2026-10-08T16:03:35Z | 30 天统计移交 T-003b / 后续 T-004，不在 T-001 补 | HEAD b80d7806；入口矩阵/manifest/uint64 topic 已抽查；OP 等用户更正 |
| T-002 | [DONE] 验收通过已合并 | luna-medium / t002_rpc | /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-base-T002 | 2026-10-08T16:03:35Z | 等待一级后续指令 | 客户端 HEAD d00a4d98；11 mock；二级跨日/月 2 项通过，修复有效失败 1 次；最终区间汇总 HEAD 6dda7e9c |
| T-003 | R-004 按现状关闭；记账缺口不计 luna 失败 | luna-medium / t003_census | /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-base-T003 | 2026-10-08T16:03:35Z | 不再返工旧台账；后续 T-003b 使用统一 RpcPool | HEAD 5f201700；91/91 pair、1 笔清算；旧 225–242 区间保留，不升级模型 |
| T-005 / T-002b | 执行中（第 1 次） | luna-medium / t005_pool | /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-base-T005 | 2026-10-08T16:37:37Z | 固定 UA、公共优先/Alchemy 兜底、Blockscout、统一计数与 mock 验收 | R-003/R-004 优先；OP 本轮按用户指令等待，不探测；公共请求/REST/WS 同源账本 |
| T-003b | 框架并行准备；正式抓数等待 T-005 验收 | luna-medium / t003b_blockscout | /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-base-T003b | 2026-10-08T16:37:37Z | 地址级分页/覆盖/历史 factory 核验；统一客户端就绪后 91 pair 历史清算 | 禁止 Alchemy 十块遍历；批量执行画像、价格/完整费用缺失标 unpriced |
| T-003c | 来源对账并行准备；API 等待 T-005 验收 | luna-medium / t003c_audit | /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-base-T003c | 2026-10-08T16:37:37Z | 同 pair/同窗口 Blockscout 与公共 RPC 条数及 hash 对账 | 不取并集声称全量；subgraph 仅交叉核对；免费 key 若需要再攒批申请 |
