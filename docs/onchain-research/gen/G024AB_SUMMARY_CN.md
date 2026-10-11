# G024AB 三链边界采集摘要

- 代码：`tools/onchain_research/gen_g024ab_collector.py`；离线用例：`tests/test_gen_g024ab_offline.py`。
- 本次仅使用外置目录 `/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/g024ab`；本次/累计请求：Shibarium 1/1、PulseChain 175/175、Evmos 1/1，总计 177/177。
- 可审计路径内所有 177 个 dispatch 均有唯一 post；raw SHA 全匹配；无 429；单链最小间隔 1.0109 秒，全局最小间隔 0.5634 秒。路径外历史请求完整性 UNKNOWN。
- 仅 PulseChain 得到 fresh snapshot 与 3590 秒真实时间覆盖；Shibarium/Evmos 免费端点 TLS EOF，链状态与覆盖 UNKNOWN。
- PulseChain 有 1,692 个候选，确定性抽样 50；样本闭环、route、净利、bot 数及全窗/基础设施费用均 UNKNOWN，不据 gross/observed token cycle 定档。
- 费用样本仅覆盖 20/352 块及候选 top3 `to`；3 笔失败执行费以 wei 留档，native 精度、L1 fee、未采范围费用 UNKNOWN。
- 所有链 `closed_fixture=NOT_TESTED`、`WETH/native=NOT_VALIDATED`；无链满足 G015 三档证据。
- 逐笔 JSON/CSV、raw body、SHA ledger、manifest 与 actual stdout 位于上述外置目录；历史 M 公共模块未修改。

- 二级有界验收附注：177PRE/POST/175bodySHA/2无body全核，2原锚3590s/352块；独立原日志候选1692/50样本原对复跑None。20块39同to匹配，3原失败执行费合53508425120482735740 wei；native/全费/net/G015UNKNOWN。最高档已交付通过，无需再升级。 source UTC与latest差只支持阈值，时钟同步UNKNOWN；不追加采集，不声称全球请求完整性。
