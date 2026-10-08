# t2-base 任务表

| 编号 | 状态 | 执行器 | 工作树或日志 | 开始 UTC | 下一检查点 | 备注 |
|---|---|---|---|---|---|---|
| T-000 | 完成 | 二级接手核实（未派三级） | wt-base-line；REPORT-T000.md | 2026-10-08T16:02:13Z | 等待 INBOX 指令 | 仅接手对账与文档提交 |
| T-001 | R-001 部分验收关闭，已合并 | luna-medium / t001_entry | /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-base-T001 | 2026-10-08T16:03:35Z | 30 天统计移交 T-003b / 后续 T-004，不在 T-001 补 | HEAD b80d7806；入口矩阵/manifest/uint64 topic 已抽查；OP 等用户更正 |
| T-002 | [DONE] 验收通过已合并 | luna-medium / t002_rpc | /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-base-T002 | 2026-10-08T16:03:35Z | 等待一级后续指令 | 客户端 HEAD d00a4d98；11 mock；二级跨日/月 2 项通过，修复有效失败 1 次；最终区间汇总 HEAD 6dda7e9c |
| T-003 | R-004 按现状关闭；记账缺口不计 luna 失败 | luna-medium / t003_census | /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-base-T003 | 2026-10-08T16:03:35Z | 不再返工旧台账；后续 T-003b 使用统一 RpcPool | HEAD 5f201700；91/91 pair、1 笔清算；旧 225–242 区间保留，不升级模型 |
| T-005 / T-002b | [DONE] 已验收合并 | luna-medium / t005_pool | /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-base-T005 | 2026-10-08T16:37:37Z | 现有公共池供普查使用，未测能力保持 unknown | HEAD 1b1ce2b4；22 tests；二级共享台账/争议两项通过；legacy 直连被 lint 阻断；OP 零请求 |
| T-003b | 正式抓数已放行 | luna-medium / t003b_blockscout | /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-base-T003b | 2026-10-08T16:37:37Z | R-005 一天内第一版真实竞争者画像/净利证据；旧 factory、91 pair 历史覆盖 | 公共池+Blockscout；禁止 Alchemy 十块遍历；缺同块价/费用保持 unpriced |
| T-003c | 真实双来源核验已放行 | luna-medium / t003c_audit | /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-base-T003c | 2026-10-08T16:37:37Z | 同 pair/同冻结窗口日志条数/hash；优先真实采样 | 不取并集；Blockscout TLS EOF如实留证，可先公共两端点对账；OP 等更正 |
