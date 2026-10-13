[DONE] ND-F日内健康部分验收；一条正测量待专项审计
核验时间：2026-10-13T13:54:03Z；agy medium62620/63359退出；原样与固定前缀脚本实际复跑exit0。
- 原快照17401889bytes/SHA b98a8db8…实核通过；大于initial stat17388104bytes，未遵守初始长度冻结。
- 二级另存initial_stat_prefix原件不删，SHA见C2_PREFIX_META；截止13:44:20.011235Z/2517完整seg2记录。
- 当日3649=seg1 1132+seg2 2517；error7/dup0/malformed0；numeric3642/fresh3637/stale5。
- measured net>0=1/3642（0.02746%）；fresh正1/3637；maxrun1，非持续盈利或成交证据。
- record段间gap243.865352s；有效MEASURED gap924.0357s（15.4min），原“无异常中断”更正。
- 原大快照3651记录亦复跑一致，历史保留，不与修正截止混算。
- 正样本13:37:39.079692Z/block48435936/@207；sell_base目标200 quote units，非卖200枚HYPE。
- 实际Core深度金额200.594254716，gross26.454012102bps-参考Core7bps-gas0.000809034/200.594254716×10000=19.413680237bps。
- 三级用目标200作分母仅近似（差0.000119837bps），父级已按实际Core金额复算通过。
- 同轮300单位亦正17.218364481bps；二者为同次测量2条size edge，不是2个独立事件。
- final book age753ms/stalefalse；continuity_burst UNKNOWN（首book80.7s旧），不能承诺可复现。
- Core参考7bps/Quoter gas为假设；报价已有深度影响，执行滑点/双腿竞速/失败费未完整计。
- quote单位兑USD未验证；预估差不当美元利润。本金/跨域原子/锁仓需求UNKNOWN。
- collector3769684原核存活/RSS35188KiB/nice10/样本仍写；日内健康非七天终判，10/19计划不变。
- 证据NDF_HEALTH_1345/SUMMARY.json、META/C2_PREFIX_META、c2_*rerun、REPORT.original；raw仅外置盘，新增RPC0。
- 接下一项：新正测量离线时间因果/深度/资金短单；不交易、新增报价或重启采集。
