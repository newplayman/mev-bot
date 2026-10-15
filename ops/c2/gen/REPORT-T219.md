[ESCALATE] T219 — 公共≤200/h稳态方案及patch草案已交；限频抽核候选须一级选scope，未实施

- 仅0RPC方案/草案，没有改5模块、部署或重跑。T218准3行HB草案已提交09a4be540；真实observer继续停。本文不是新付费试跑授权包。
- 观测138 public gate请求/406.317142s≈1222.69/h；按138/181处理块与Base1800块/h归一化约1372.38/h，给2400/h共享闸仅余1027.62/h供S0。S0实际同窗速率UNKNOWN；拒首worker捏用1200/h。138逐方法与耗时未记录，只作header代理/上界研究，不把观测短窗率当稳定实测。
- 原全日模型准确分解H21600/G21600/MC3 43249=86449×20=1728980CU/$0.518694；30/31天$15.56082/$16.079514。月10仅19.279满负荷日；当前本地余额9.996430/底线2更早约15.416日停，非整月24h。新增核验付费复读/故障若有须另计，不能藏在基线里；上限不涨。
- 全header转paid：按观测比例且假设新方法20CU时2387720CU/$0.716316日；最坏每块43200次为2592980CU/$0.777894日，均超1.9M/$0.57。新方法官方CU UNKNOWN，20只是条件敏感性算式，不可接入。付费同provider也失去逐块跨源独立核验，不能称完全安全等价。
- 推荐最小候选：observer公共逻辑RPC总滚动≤200/h，canonical≤180且间隔≥20s、其他≤20，retry/batch按逻辑方法计、不绕整机2400/h/共享暂停。没余量不在主循环长等：未核证据UNKNOWN/S1拒。即便200/h也不承诺S0满2400/h时无冲突，应让原整机闸优先。
- 安全：研究observed_cursor与canonical verified_window分开，抽核点不得当连续verified cursor。完整public最新header N只直接锚hash(N)/parentHash(N−1)；只有匹配的N−1日志可作该点分叉证据，不把logs.blockHash或一个parentHash当20块全部历史证明。真实状态/祖先、3/6/30、费用/身份/STOP全保留，UNKNOWN拒。20s采样×6s闸的合格时间比例理论≤30%，实际与机会捕获率UNKNOWN。
- sender是否识别canonical_evidence未验，不能只改observer标签就上线；新码必须拒未核窗口/重组/陈旧状态，按B类规则过门后才可能使用。本轮只伪差异、没有改发送器/信封。必要付费重读若无法复用既有证据，其全成本仍UNKNOWN，方案不可直接部署。
- 第三备选：paid全header替代head且MC3改每2块，可条件配43200header+21600logs+21649MC3=1728980CU/日；但head缓存复用/新CU未核、状态与HF越线语义变化、同提供商信任、月帽仍不足，超3行scope，未推荐。
- 两轮收口：第一high74224只MODEL，拒无raw的S0/100%S1/拟合CU等判词；最后非作者high78950/守护78949退出0，实际重算RECALC同ROOT，CHECKS/SAMPLES落盘，4raw数值+6成本等式均差0、抽3真原件。缺REVIEW，仅数值部分接受，不称完整独立安全审通过。OPT-03 DAILY statusFAIL与真数≤帽矛盾、以全天占比就判DEGENERATE两处文字拒，不第三同spec。脚本/patch防删扫描无命中；全部worker退出/当前0。

交付：ops/c2/gen/T219-PUBLIC-RPC-STEADY-PLAN-CN.md（成本表/边界/反例计划）；T219-PUBLIC-RPC-PSEUDODIFF-CN.md（仅方案接口，不可apply）；T219-STEADY-COST-MODEL.json。数值原件DATA/observer-public-model-fixed-r2-07odm3xz/{FIXED-MODEL.py,ROOT-MODEL.json,RECALC.json,CHECKS.json,SAMPLES.json,ROOT-ACCEPTANCE-T219.json}。

请一级裁：A准限频抽核+未核拒S1的下一窄scope（接受可用时间窗下降，费用闸照旧先停，推荐）；B若必须连续全量跨源新鲜，当前成本/公共预算下未给出可行最小实现，保持停而不放宽，另定重构。两者均不自动试跑；修后仍须T216真实head演练/非作者high/新包用户本人重批。
DATA=/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112
