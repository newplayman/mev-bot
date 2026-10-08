# t2-base 任务表

| 编号 | 状态 | 执行器 | 工作树或日志 | 开始 UTC | 下一检查点 | 备注 |
|---|---|---|---|---|---|---|
| T-000 | 完成 | 二级接手核实（未派三级） | wt-base-line；REPORT-T000.md | 2026-10-08T16:02:13Z | 等待 INBOX 指令 | 仅接手对账与文档提交 |
| T-001 | R-001 部分验收关闭，已合并 | luna-medium / t001_entry | /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-base-T001 | 2026-10-08T16:03:35Z | 30 天统计移交 T-003b / 后续 T-004，不在 T-001 补 | HEAD b80d7806；入口矩阵/manifest/uint64 topic 已抽查；OP 等用户更正 |
| T-002 | [DONE] 验收通过已合并 | luna-medium / t002_rpc | /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-base-T002 | 2026-10-08T16:03:35Z | 等待一级后续指令 | 客户端 HEAD d00a4d98；11 mock；二级跨日/月 2 项通过，修复有效失败 1 次；最终区间汇总 HEAD 6dda7e9c |
| T-003 | R-004 按现状关闭；记账缺口不计 luna 失败 | luna-medium / t003_census | /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-base-T003 | 2026-10-08T16:03:35Z | 不再返工旧台账；后续 T-003b 使用统一 RpcPool | HEAD 5f201700；91/91 pair、1 笔清算；旧 225–242 区间保留，不升级模型 |
| T-005 / T-002b / R-007 / R-008 | 客户端已验收；OP解除阻塞；OP免费PRO可用 | luna-medium / t005_pool | /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-base-T005 | 2026-10-08T16:37:37Z | RPC公共优先/Alchemy兜底；OP历史免费PRO可用，Base402不付费 | OP74pairs，同币候选报价负毛差；PRO key已用，credits unknown，不再等待key |
| T-003b | 首版已合并；Base全历史缺口，OP并行采样 | luna-medium / t003b_blockscout | /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-base-T003b | 2026-10-08T16:37:37Z | Base断点52003937；OP已有单pair801tx，继续有界费用/资金流核验 | HEAD2ea52ecf；341,000块/411logs/373tx/38pair；receipt证实5-vault原子兑换；最终ETH净利未知 |
| T-003c | [BLOCKED] 有界实证已合并，完整双源覆盖不足 | luna-medium / t003c_audit | /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-base-T003c | 2026-10-08T16:37:37Z | 等可用独立来源；不重复已失败请求 | HEAD 07acb7d4；8 tests；旧Alchemy事件与Tenderly EVENT_MATCH，完整窗口未证；报告删除违规已如实记录 |
| T-004 | 首版[BLOCKED]已合并；有界近端采样运行 | luna-medium / t004_morpho | /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-base-T004 | 2026-10-08T18:10Z | PID1193，每5min/1k块；20独立tx/60累计轮/预算/3连续失败/01Z停止 | b75282c9；1tx3仓位≈139USDC代理毛差、实际净利unknown；guard抽核PASS |
| T-006 | [DONE]首轮采样已验收合并，有界后台运行 | luna-medium / t003b_blockscout | /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-base-T006 | 2026-10-08T18:12Z | PID81174，30秒一次；截止2026-10-09T01:00Z或预算/连续失败停止 | 07a52d1b；≤800GET/100MB；第5次首次100USDC开放订单，利润未证 |
| T-003b-OP / R-009 | 首版801tx已合并；R007费用/资金流补核已派发 | luna-medium / t005_pool | /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-base-T005 | 2026-10-08T19:10Z | 30分钟/100 PRO/20公共RPC/1Alchemy兜底/100MB/3连续失败停止 | Base402不批；先factory后pair，记录覆盖，不称全历史完成 |
| T-003b-OP / R-008 续采 | 已派发OP免费主源补factory与其他pair | luna-medium / t005_pool | /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-base-T005 | 2026-10-08T20:18Z | 30min/12PRO/4公共RPC/Alchemy0/20MB | Base402不付费；不重复已核tx，不将请求数当credits |
| T-003b Base / R009-R010 | 大跨度实测与历史补采已派发 | luna-medium / t003b_blockscout | /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-base-T003b | 2026-10-08T20:25Z | 01Z/500公共begin/500MB/3失败；probe先10000再100000 | BasePRO402不使用、Alchemy0，成功才记跨度 |
| T-003b OP / R010 | 801tx净利与保本余量分层采样已派发 | luna-medium / t005_pool | /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-base-T005 | 2026-10-08T20:25Z | 首50笔先交，再扩；01Z/2000PRO/200MB/3失败 | 费用/资产流/price/curve参数缺口分开，不以event差额当PnL |
| T-003b TPDA公式 / R010 | 官方公式零链请求核验已派发 | luna-medium / t004_morpho | /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-base-T004 | 2026-10-08T20:25Z | 20分钟/只官方源码和既有数据 | 不插值、不捏造历史参数；Base Morpho sampler保持 |
| T-003b Base / R011 | 已派发，取代R009大跨度等待 | luna-medium / t003b_blockscout | /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-base-T003b | 2026-10-08T21:08Z | 500/1000/2000/5000实测阶梯；最近30天，复用已有窗口；01Z/2000新增public begin/200MB/3全池失败 | 公共优先，Alchemy0历史；需新subgraph key才攒NIGHT_APPROVALS |
