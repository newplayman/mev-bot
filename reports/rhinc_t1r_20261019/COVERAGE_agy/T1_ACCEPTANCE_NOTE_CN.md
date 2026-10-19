# 一级验收备注（2026-10-19）

- 验收：PASS。抽查 3 处出处（STANDBY_REGISTER_20261014_CN.md:21-25、20261009/VERDICT_CN.md:6-8、ops/c2/nevm/REPORT-C051-BASE-G3-FINAL-ACCEPTANCE.md:3-7），均与原文一致。
- 更正 1："T5-STABLE RH 稳定币大市场清算 90 天 0 笔"是 10/09 的数据，已过时。本轮主线 `REPORT_CN.md` §2.B.1 显示，USDe 市场（0xc845da65，LLTV 0.915）10/12–10/18 有 17 笔清算，但按预言机口径毛折价合计只有 22.82 USDG（LIF 约 1.026）。
- 更正 2：T1R-D 一行的重开条件引用的是已被 Fable 作废的 Q4-4。D v2 真实状态闭合为负，10/15 脉冲不是正样本，重开条件以 `ADVISOR_REPLY_T1R_CN.md` 末节为准。
- 更正 3（Fable 顾问指出，一级核对同意）：第 33 行"S-? 触发源不在 Swap 日志的赢家"的链应为 **RH**，不是 Base。数据来自 T1N 的 RH K1 七日赢家统计（203 笔中约 9.4% 找不到 Swap 触发），与 `C_agy/REPORT_C_CN_v2.md` 引用的 `STANDBY_REGISTER_20261014_CN.md:52-70` 一致。
- 顾问排序：`ADVISOR_TOP3_CN.md`（Fable 5.1，会话 local_555c2d3e）。该会话有写保护，文件先写在它自己的笔记目录，经用户同意后由一级拷入，sha256 前缀 ead3b87a，与源文件一致。
