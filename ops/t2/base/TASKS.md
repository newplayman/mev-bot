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
| T-003b Base / R011 首阶 | [BLOCKED] 已验收；subgraph官方覆盖待核 | luna-medium / t003b_blockscout | wt-base-T003b / d38ec06c | 2026-10-08T21:08Z | 公共首阶四源失败，未启动30天scan；不重复失败probe；核官方subgraph后攒待批 | 15begin/Alchemy0；复用341k，估算缺955k，边界非链上精确 |
| T-007 覆盖 / R012 | 最高优先运行；取代Base全历史 | luna-medium / t003b_blockscout | wt-base-T007 / research/base/t007-op-counterfactual | 2026-10-08T21:12Z | OP74pair最近30天；600PRO/50public/200MB/3连续失败/01Z | 复用factory74及e288801，不重复详情；UTC cutoff和分页覆盖实证 |
| T-007 反事实 / R012 | 最高优先离线分析并行 | luna-medium / t005_pool | wt-base-T005 | 2026-10-08T21:12Z | X=.0001/.0003/.001 WETH；首版01Z；801capture继续 | 真实≥2块/cap/flash成本与数学阈值分开；不把静态事件求和当持续收入 |
| T-007 路径 / R012 | 最高优先官方flash核验并行 | luna-medium / t004_morpho | wt-base-T004 | 2026-10-08T21:12Z | 官方UniswapFlashLiquidation/≤30min/≤8官方页/20MB | 同币适配/滑点/规模/gas未知如实；无签名部署广播；原sampler继续 |
| T-007 / R012 首版 | [DONE] 首版已验收合并；801原采集继续 | luna-medium / t003b_blockscout + t005_pool + t004_morpho | REPORT-T007.md / REPORT-T007-COVERAGE.md / REPORT-T007-PATH.md | 2026-10-08T21:12Z | 74源分页收口，原801至预算/失败/01Z；不发新请求扩scope | 1190event/1175tx；129同币与4异币采样无指定X；全OP日利未知，官方helper未证 |
| Base / R012 | [DONE] 按一级收敛饱和迹象判定，停止深挖 | luna-medium / t004_morpho | REPORT-R012-BASE.md | 2026-10-08T21:12Z | 不继续Base全历史/Graph申请 | 30固定lot毛阈值median41s非真实BE；总体证据不足，不强判普遍≤1块 |
| Base / R013 | [DONE] 停止全部Base补采及两个被动sampler | luna-medium / t003b_blockscout + t004_morpho | REPORT-R013.md / REPORT-T004.md / REPORT-T006.md | 2026-10-08T22:01Z | 已保存停止checkpoint并复核PID退出；不重启 | 覆盖341k块饱和迹象，总体不足；Graph非必需延后 |
| T-007 / R014 对账 | 已派发离线对账及月度序列 | luna-medium / t003b_blockscout | wt-base-T007 | 2026-10-08T22:05Z | 30分钟/10MB/零新增网络；01Z前首版 | 历史34严格与近期129同币同口径对比，不外推未知费用 |
| T-007 / R014 估值 | 已派发前10异币pair历史报价可达性 | luna-medium / t004_morpho | wt-base-T004 | 2026-10-08T22:05Z | 首轮45分钟/100begin/20MB/3全池失败；01Z前结论 | 公共archive优先Alchemy兜底；每pair先1代表样本，不另扫PRO |
| T-007 / R014 首版 | [DONE] 对账/前10报价/费用/静态门槛收口 | luna-medium / t003b_blockscout + t004_morpho + t005_pool | REPORT-R014.md / ba63d8d8 / be22772c / 35aa04e0 | 2026-10-08T22:05Z | 当前被测三档X路线停止扩展，不启动shadow；Base继续停采 | 全OP/Top10总体unknown；7可估pair21全低X，3无报价资产价值不记0 |
| R-010原801采集 | [DONE] 自然完成，无重启 | luna-medium / t005_pool | analysis_full801_r014.json / 35aa04e0 | 2026-10-08T20:25Z | 801 unique requests/801success/0fail已收尾；不继续轮询 | 全史550与近期67严格subset分开，旧50抽样保留 |
| PoolTogether / R015 | [DONE] 一级裁决证伪（近期），停止投入 | t2-base / 现有三级停止该对象 | docs/base/POOLT_TOGETHER_RECENT_CONCLUSION_CN.md | 2026-10-08T23:06Z | 不再采集/补价/影子推进，保留旧raw | 同币月序列、异币样本与总体边界均保留 |
| T-004 / R015 OP历史 | 最高优先运行 | luna-medium / t003b_blockscout | wt-base-T003b / T-004/OP-r015 | 2026-10-08T23:06Z | 首10页/30min；01Z进度、06Z首版；600PRO/60其他begin/300MB/3全池失败 | 新head尾页补旧prefix，旧page4续cursor，topic离线筛；.1RPS共享PRO |
| T-004 / R015 Base历史 | 最高优先运行 | luna-medium / t005_pool | wt-base-T005 / T-004/BASE-r015 | 2026-10-08T23:06Z | 首30min100begin；总2000begin/300MB/3全池失败/06Z | 实测Morpho topic过滤500/1000/2000/5000均成功；公共优先，BasePRO不碰 |
| T-004 / R015 跨线与净利 | 最高优先运行 | luna-medium / t004_morpho | wt-base-T004 / 既有seed+R015 | 2026-10-08T23:06Z | 首30min种子复核/跨线probe；200begin/30MB/3全池失败；01Z进度、06Z首版 | 同块position/market/利息/oracle/LLTV，时点区间不冒认首次跨线；139USDC代理归属需核 |
| T-004 / R015完整首版 | [DONE] 三条采集/分析线收口，结论证据不足 | luna-medium / t003b_blockscout + t004_morpho + t005_pool | REPORT-R015.md及五份R015专项报告 | 2026-10-08T23:06Z | 2026-10-09T00:10Z已提前交01Z进度与06Z首版，无活跃采集 | Base按允许已有段；OP源分页跨下界，严格收益/总体完备性未知，不正式shadow |
| T-004 / R016 API | 已派发 | luna-medium / t005_pool | wt-base-T005 | 2026-10-09T00:13Z | 06:00Z首版/3连续源失败停止 | query-only RpcPool POST adapter/schema，20 discovery/20MB，OP规模≤2query；外置T-004/R016，只读 |
| T-004 / R016 CENSUS | 已派发 | luna-medium / t003b_blockscout | wt-base-T003b | 2026-10-09T00:13Z | 06:00Z首版/3连续源失败停止 | Base90天官方API全Liquidation/同时分30天，400共享POST/200MB/.2RPS；外置T-004/R016，只读 |
| T-004 / R016 VERIFY | 已派发 | luna-medium / t004_morpho | wt-base-T004 | 2026-10-09T00:13Z | 06:00Z首版/3连续源失败停止 | ≤10distinct tx链上抽核/80begin，离线集中度+净利分桶；延迟缺字段留二版；外置T-004/R016，只读 |
| T-004 / R016阶段 | [DONE] API/CENSUS/AUDIT已验收；抽核继续 | luna-medium / t005_pool + t003b_blockscout + t004_morpho | ac033476 / 074352 / REPORT-T004-R016-* | 2026-10-09T00:13Z | 10distinct tx抽核、规模代理桶、06Z首版 | 正式17页3224、30d2384；≤5新增POST当前价只作采集时重估，历史净利unknown |
| T-004 / R016首版 | [DONE] 官方全集/10tx抽核/分桶已验收 | luna-medium / t003b_blockscout + t005_pool + t004_morpho | REPORT-R016.md / 5a1ba171 | 2026-10-09T00:13Z | 00:30Z提前交06Z首版，全部新采集收口；等待INBOX | API源内3224/30d2384，12event核验PASS；历史净利/延迟unknown留二版，OP停止追采 |
| T-004 / R017 COSTS | 已派发 | luna-medium / t005_pool | wt-base-T005 / T-004/R017/costs | 2026-10-09T00:41Z | 30min/200begin首检；06Z/1200begin/200MB/3全池失败 | 统一4桶×20distinct tx manifest；80receipt复用优先；Base官方DEX历史规模quote，fee tx一次，未知不0 |
| T-004 / R017 DELAY | 已派发 | luna-medium / t004_morpho | wt-base-T004 / T-004/R017/delay | 2026-10-09T00:41Z | 30min/300begin先5仓；06Z/2400begin/200MB/3全池失败 | 共用manifest小额30仓，oracle+position+利息/LLTV逐块健康，局部跨线区间不冒称全史首次 |
| T-004 / R017 REWARDS/COMPETITION | 已派发 | luna-medium / t003b_blockscout | wt-base-T003b / T-004/R017/rewards | 2026-10-09T00:41Z | 30min/10POST首检；06Z/100POST/100MB/3源失败 | 官方历史USD参数先≤8发现；毛奖励与每桶清算者top1/3/小单专注；历史价与currentproxy分离 |
| T-004 / R017进度 | [DONE] 00:53Z检查点；第二版继续 | luna-medium / 三线原执行器 | REPORT-R017-PROGRESS.md / f16ec531 | 2026-10-09T00:41Z | 80收据已齐，历史quote/30仓跨线与离线审计继续，06Z总报告 | historicalhourly毛奖励/竞争已验；净利/延迟pending，未进shadow |

| T-004 / R017收口 | [DONE] 有限证据报告；成本DEX净利分布不足 | luna-medium / t005_pool + t004_morpho + t003b_blockscout | REPORT-R017.md / be6cca47 / 157aa423 / 755193c9 | 2026-10-09T00:41Z | 已停止全部采集，等待INBOX；不进shadow | 80receipt/30delay完成，1route可估/79未知；177内存结果未落盘，一次交付缺失，不升级或重采 |

| T-008 / R018市场分层 | 已派发 | luna-medium / t008_markets | wt-base-T008 / SPEC-R018_CN.md | 2026-10-09T02:08Z | 30分钟离线候选；08Z/100API+400RPCbegin/100MB | 复用90d3224事件，≤2清算者或≥3块延迟，特殊资产需证据 |
| T-009 / R018不健康仓位 | 已派发 | luna-medium / t009_unhealthy | wt-base-T009 / SPEC-R018_CN.md | 2026-10-09T02:08Z | 30分钟schema/首分页；08Z/200API+300RPCbegin/150MB | Base源内全部HF<1，索引时点/坏账分列，时长不可得记未知 |

| T-008 / R018交付 | [DONE] 市场分层与有限接口证据交付；未证实联合可达条件 | luna-medium / t008_markets | REPORT-T008.md / c34574d2 + 32f8ab4f | 2026-10-09T02:08Z | 已停止，等待一级裁决；不进shadow | 78/52低地址/26近期，sAMM旧quote错币排除；PT退出余额/USDC未知，RLP来源未复核撤回；阶段12>10偏差保留 |
| T-009 / R018快照 | [DONE] 源内183仓/37市场及4健康抽核 | luna-medium / t009_unhealthy | REPORT-T009.md / 3d7743f8 | 2026-10-09T02:08Z | 已停止，时长unknown | 两页100+83非原子；1params本地guard；183非零raw，USD49/13缺失 |
| R018精确cap子项 | [ESCALATE] 同一子项两次正式验收未通过 | luna-medium / t009_unhealthy | e611edb5 / 3d7743f8 / REPORT-R018.md | 2026-10-09T02:08Z | 等一级裁决，不再修/不升级模型 | 首floor简化，二稿取整方向反/掩盖invalid；cap和奖励撤回，原始快照有效 |

| T-010 / R019 | 已派发，唯一三级 | luna-medium / t010_pt_rlp | wt-base-T010 / SPEC-R019_CN.md | 2026-10-09T02:52Z | 20min override首结果；06Z/150RPCbegin/10API/30MB | 仅PT/RLP；cap走eth_call+override不手算；其余Morpho停；报告短、不二次验收循环 |

| T-010 / R019首版 | [DONE] 2代表仓state override合约返回已验，路径结论有限 | luna-medium / t010_pt_rlp | REPORT-T010.md / REPORT-R019.md / 220e0169 | 2026-10-09T02:52Z | 全采集停止，等待INBOX；不进shadow | PT单规模fee500减偿还未扣gas−7.370741USDC；RLP出口unknown；8源内候选清单/96begin含错目标16，不扣额度 |

| R-020 CLOSEOUT | [DONE] 研究线收尾 | t2-base / 文档与合并核验 | docs/base/CLOSEOUT_20261009_CN.md / REPORT-R020.md | 2026-10-09T03:11Z | 已停止，不开新任务 | 12已验收任务分支均合入主线；03:13Z本线采集进程0；未决证据封存 |
