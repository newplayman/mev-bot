# 一级验收备注（2026-10-19）

- 验收：PASS。抽查 3 处出处（STANDBY_REGISTER_20261014_CN.md:21-25、20261009/VERDICT_CN.md:6-8、ops/c2/nevm/REPORT-C051-BASE-G3-FINAL-ACCEPTANCE.md:3-7），均与原文一致。
- 更正 1："T5-STABLE RH 稳定币大市场清算 90 天 0 笔"是 10/09 的数据，已过时。本轮主线 `REPORT_CN.md` §2.B.1 显示，USDe 市场（0xc845da65，LLTV 0.915）10/12–10/18 有 17 笔清算，但按预言机口径毛折价合计只有 22.82 USDG（LIF 约 1.026）。
- 更正 2：T1R-D 一行的重开条件引用的是已被 Fable 作废的 Q4-4。D v2 真实状态闭合为负，10/15 脉冲不是正样本，重开条件以 `ADVISOR_REPLY_T1R_CN.md` 末节为准。
- 更正 3（Fable 顾问指出，一级核对同意）：第 33 行"S-? 触发源不在 Swap 日志的赢家"的链应为 **RH**，不是 Base。数据来自 T1N 的 RH K1 七日赢家统计（203 笔中约 9.4% 找不到 Swap 触发），与 `C_agy/REPORT_C_CN_v2.md` 引用的 `STANDBY_REGISTER_20261014_CN.md:52-70` 一致。
- 顾问排序：`ADVISOR_TOP3_CN.md`（Fable 5.1，会话 local_555c2d3e）。该会话有写保护，文件先写在它自己的笔记目录，经用户同意后由一级拷入，sha256 前缀 ead3b87a，与源文件一致。
- 修订 1（`ADVISOR_TOP3_REV1_CN.md`，Fable）：Base 由第 2 降为第 3 并附前置条件；RH 非 Swap 触发赢家升为第 2；第 1 名顺序改为 ②→①。一级核对其引用 `ops/c2/gen/INBOX.md:327`（10/13 C-OBS-STALL）原文一致：当时已记录"health_tick / fresh_watch 只看心跳时间，漏报"，本次 Base observer 静默停摆是同一失败模式复发。该文件同样由顾问写在自身笔记目录、经用户同意后由一级拷入。
- Base observer 裁决（`ADVISOR_BASE_OBSERVER_RULING_CN.md`，Fable，sha 141e0f56）：**现在不重启**，Base 转离线待命。因此本轮不需要用户授权任何实盘机动作。重启前置为 4 项离线/只读工作（方案 (a) 实装 + 10/08 离线召回回放 ≥70%、静默死改死即告警、放置优先 U26D、只读核 dRPC 余量）。需用户决定的只有两点：是否把 dRPC key 搬到 U26D、余量 <$3 是否充值。
- 修订 2（`ADVISOR_TOP3_REV2_CN.md`，Fable）：接受 RH 非 Swap 触发赢家的否证（顾问自行复算 28 行 trigger_tx 全空、合计 $115.08、最大 $26.96），该线 NO_EDGE / 关闭。重排为：第 1 RH Morpho 清算不变（等 B_TRIAGE）；第 2 条件式回到 Base S0/S1，门槛是方案 (a) 离线召回 ≥70%；第 3 留空不硬凑。另给出一条交 T1Q 的免费检验：用 POSTHOC-lite 在 N−1 末重放那 28 笔，判断主线是"覆盖够但没赢速度"还是"在 V23 三池路线上有发现或报价盲区"。
- Base 长尾裁决（`ADVISOR_BASE_LONGTAIL_CN.md`，Fable）：Base **条件式升第 1**，三件缺一不升——(a) 退出流动性过关（cbXRP/cbADA 在事件块状态下滑点加税 < 折价的一半，即 < 6.34%）；(b) 已部署合约能否经任意池退出（写死则需重新部署）；(c) 30 天基率证明不是单日爆发。三项均已派只读实测（`BASE_EXIT/`、`BASE_ROUTE/`、`BASE_30D/`）。
  顾问另答两问：S0 的错误在于"没用清算日志选市场"而非"选了蓝筹"（蓝筹波动小、LLTV 高，本来就几乎不清算），注册表应改为从历史清算量乘退出深度倒推、按周重排，这是只读配置不必等首单；批量清算不是经济性前提（单仓位奖励中位已远高于 Base 单笔手续费），批量只决定份额。
  顾问警示：奖励是 LIF 上限，大跌时预言机滞后、市价低于预言机价，所以退出报价必须用事件块状态——我已据此重派 `BASE_EXIT`（run1 终止，run2 带此约束）。对手现在只付 0.075 gwei 说明竞争不激烈，我方进场后会被跟随，首单后需记录"优先费 vs 落位"。
- Base 反转裁决（`ADVISOR_BASE_REVERSAL_CN.md`，sha 0e96343c，为现行结论，覆盖前三份 Base 裁决）：排序回到 **RH Morpho 第 1**，**Base = WATCH_REDESIGN**；撤回"暂定 Base 第 1"与"现在进 shadow"。顾问要点：紧邻跟单分"预判喂价后投机提交"与"子块内反应"两种玩法，都不是毫秒级速度赛，所以"我方速度无优势"不构成退 WATCH 的理由；真正的退出判据是失败尝试的经济性。另要求 Flashblocks 先离线折算再前向采集。
  **一级标注：该反转的核心依据"0/98 不可提前判定"已被标为 UNKNOWN**（`BASE_ADJ_agy/T1_ACCEPTANCE_CN.md`：BASE_ADJ 把崩盘日 50/100 判为"预言机在 B−1 已更新"，与之直接冲突）。`BASE_TIEBREAK/` 裁决出来前，排序按顾问执行但带"待裁决"标注；若 B−1 确实可判定，Base 的性质与结论都要重写。
  已派补测：`BASE_REVERT_ECON/`（失败尝试 gas 合计 vs 成功净额中位 44 USDC、每成功一笔对应几次失败；子块三档折算，离线、不连 WS）。
- RH shadow 判据（`ADVISOR_B_SHADOW_METRICS_CN.md`，sha 58ef9e5e）：顾问裁定**闸门 (a) 的结果已足以让 RH Morpho 进 shadow**，到达位置不是 shadow 的前置而是 shadow 要回答的问题，继续等不会多出证据。前置条件照旧：predict.py 钉 sha、常驻家庭节点机不上实盘机、输入新鲜度与死即告警、以 Morpho 自身 liquidate eth_call 作最终判定。
  顾问给出 RH 版"到达位置"的五组记录量，并指出其中**第 1、2 项现在就能离线算**（不需前向、不需发送）：以 B\* = 第一个 timestamp ≥ T\* 的块为边界，量赢家的 N−B\* 与 winner_idx，以及边界前是否存在同一赢家的失败尝试。一级已据此派出 `RH_BOUNDARY/`。
  合成判据：把"对手在边界后多少毫秒到达"与"我方时钟偏移加提交 RTT"相比，前者明显更大才值得打首笔，否则回 WATCH。
  用户决定项不变：执行合约部署（约 0.154 USDG）与 owner 收款钱包、粉尘 sweep 改合约、首笔授权原文。
