# 一级验收备注（2026-10-19）

- 验收：PASS。抽查 3 处出处（STANDBY_REGISTER_20261014_CN.md:21-25、20261009/VERDICT_CN.md:6-8、ops/c2/nevm/REPORT-C051-BASE-G3-FINAL-ACCEPTANCE.md:3-7），均与原文一致。
- 更正 1："T5-STABLE RH 稳定币大市场清算 90 天 0 笔"是 10/09 的数据，已过时。本轮主线 `REPORT_CN.md` §2.B.1 显示，USDe 市场（0xc845da65，LLTV 0.915）10/12–10/18 有 17 笔清算，但按预言机口径毛折价合计只有 22.82 USDG（LIF 约 1.026）。
- 更正 2：T1R-D 一行的重开条件引用的是已被 Fable 作废的 Q4-4。D v2 真实状态闭合为负，10/15 脉冲不是正样本，重开条件以 `ADVISOR_REPLY_T1R_CN.md` 末节为准。
- 更正 3（Fable 顾问指出，一级核对同意）：第 33 行"S-? 触发源不在 Swap 日志的赢家"的链应为 **RH**，不是 Base。数据来自 T1N 的 RH K1 七日赢家统计（203 笔中约 9.4% 找不到 Swap 触发），与 `C_agy/REPORT_C_CN_v2.md` 引用的 `STANDBY_REGISTER_20261014_CN.md:52-70` 一致。
- 顾问排序：`ADVISOR_TOP3_CN.md`（Fable 5.1，会话 local_555c2d3e）。该会话有写保护，文件先写在它自己的笔记目录，经用户同意后由一级拷入，sha256 前缀 ead3b87a，与源文件一致。
- 修订 1（`ADVISOR_TOP3_REV1_CN.md`，Fable）：Base 由第 2 降为第 3 并附前置条件；RH 非 Swap 触发赢家升为第 2；第 1 名顺序改为 ②→①。一级核对其引用 `ops/c2/gen/INBOX.md:327`（10/13 C-OBS-STALL）原文一致：当时已记录"health_tick / fresh_watch 只看心跳时间，漏报"，本次 Base observer 静默停摆是同一失败模式复发。该文件同样由顾问写在自身笔记目录、经用户同意后由一级拷入。
- Base observer 裁决（`ADVISOR_BASE_OBSERVER_RULING_CN.md`，Fable，sha 141e0f56）：**现在不重启**，Base 转离线待命。因此本轮不需要用户授权任何实盘机动作。重启前置为 4 项离线/只读工作（方案 (a) 实装 + 10/08 离线召回回放 ≥70%、静默死改死即告警、放置优先 U26D、只读核 dRPC 余量）。需用户决定的只有两点：是否把 dRPC key 搬到 U26D、余量 <$3 是否充值。
- 修订 2（`ADVISOR_TOP3_REV2_CN.md`，Fable）：接受 RH 非 Swap 触发赢家的否证（顾问自行复算 28 行 trigger_tx 全空、合计 $115.08、最大 $26.96），该线 NO_EDGE / 关闭。重排为：第 1 RH Morpho 清算不变（等 B_TRIAGE）；第 2 条件式回到 Base S0/S1，门槛是方案 (a) 离线召回 ≥70%；第 3 留空不硬凑。另给出一条交 T1Q 的免费检验：用 POSTHOC-lite 在 N−1 末重放那 28 笔，判断主线是"覆盖够但没赢速度"还是"在 V23 三池路线上有发现或报价盲区"。
