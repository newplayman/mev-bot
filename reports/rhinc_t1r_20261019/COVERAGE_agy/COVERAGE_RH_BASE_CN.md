# 项目内 RH 与 Base 研究线覆盖盘点表（只读文档整理）
> 统一口径依据：主仓库提交 `731d6705a`、`claude/onchain-arbitrage-review-b64b59` 分支复盘报告、本工作树 `reports/rhinc_t1r_20261019/`。
> 冻结块：`92414432`（UTC 2026-10-19T06:44:25Z）；测试窗口：2026-10-12 至 2026-10-18（10-19 单列）。
> 约束执行：不评价收益、不写执行方案、不连任何外部网络与实盘机。

## 一、RH 与 Base 研究线全覆盖盘点表

| 链 | 机制类别 | 研究线 ID 与名称 | 当前状态（运行 / SPEC 12 节） | 关闭或冻结的理由与证据文件:行号 | 已登记的重开触发条件 | 是否零本金/小本金 | 最近一次有数据日期 |
|---|---|---|---|---|---|---|---|
| RH | 集中流动性 / 恒定乘积 (CLMM / CPMM) | **C / T1B-T1P / g31-g32**<br>RH 2-4 跳套利（纯 V3 43 池循环套利） | **shadow**<br>(READY_FOR_TINY_LIVE_REVIEW) | 未关闭。实盘机 18.188.1.151 正在运行 g32s --mode sender --sender-readonly（PID 3889080），等待白名单首单 would-sign 触发后由用户敲 GO 换装 g32L 实盘。<br>出处: `docs/onchain-research/HANDOFF_20261019_T1P_CN.md:41-50, 77-80` | 首个白名单候选在 readonly 走到 would-sign 且独审通过，用户本人输入实盘 GO 命令上线。 | 是<br>(零本金原子闪贷/环路；账户仅保留极小 gas 储备（5e12 wei，余额约 0.0018 ETH）) | 2026-10-19 |
| RH | 清算（含 LLTV、奖励曲线、回调）(Liquidations) | **B / T5 / T8 / G-K / T1R-B**<br>RH Morpho wwsNET 清算 | **shadow**<br>(READY_FOR_SHADOW) | 暂未全量推广执行器；7日窗口仅1笔清算（反事实 46.92 USDG），到达位置未证，受出口单个池深度限制。<br>出处: `reports/rhinc_t1r_20261019/ADVISOR_REPLY_T1R_CN.md:10, 22; reports/rhinc_t1r_20261019/REPORT_CN.md:11, 62` | 拿到我方可达性证据（证明在 N-1 末可判定且延迟预算在赢家之内），或前向 shadow 抓到 >=1 次爆发并在 fork 上闭合。 | 是<br>(零本金原子清算回调偿还；部署约 0.154 USDG，单次尝试 gas 约 0.046 USDG) | 2026-10-19 |
| RH | 清算（借贷清算）(Liquidations) | **T1R-B-EXT**<br>RH Morpho 其他 12 个市场清算（PONS, DELTA, Index, USDe 等） | **待命**<br>(WATCH) | 抵押品普通路由器可退出无差异化门槛，毛折价天花板仅 998 USDG（79%集中在前3市场），无到达位置证据，暂不写执行器。<br>出处: `reports/rhinc_t1r_20261019/ADVISOR_REPLY_T1R_CN.md:10, 16-22; reports/rhinc_t1r_20261019/REPORT_CN.md:47-49` | 拿到到达位置在赢家之内的证据，且优先限制在 LLTV 0.385 且有直连池的 3 个市场。 | 是<br>(零本金闪贷/回调原子清算) | 2026-10-18 |
| RH | 清算（尾部清算）(Liquidations) | **T5-STABLE**<br>RH 稳定币大市场清算（$470M 借贷市场） | **待命**<br>(WATCH) | 90 天内 0 笔清算，属于低频极端尾部事件，暂只监控。<br>出处: `docs/onchain-research/20261009/VERDICT_CN.md:8` | 大借款人仓位健康度跌破清算线（HF < 1.00）。 | 是<br>(零本金闪贷清算) | 2026-10-09 |
| RH | NAV 铸赎 / 状态转移 (NAV mint/redeem) | **T1R-A**<br>RH TokenJar 累积资产释放 | **关闭**<br>(NO_EDGE_IN_TESTED_WINDOW / INCOMPATIBLE_ATOMIC) | 释放需精确支付 2000 UNI。V4 现货买入 UNI 零本金路径扣费后边际收益中位为负（-0.0133 ETH，仅4/12为正），Jar 为持续累积资源，在涨到零本金盈亏平衡点前必被低门槛库存持有者释放。<br>出处: `reports/rhinc_t1r_20261019/ADVISOR_REPLY_T1R_CN.md:9, 38; reports/rhinc_t1r_20261019/REPORT_CN.md:12, 101-103` | 未登记重开条件（结构性不兼容，被定性为不实现）。 | 否<br>(零本金版本无 edge；库存版本需长期占用约 $15k 现货 UNI 资本) | 2026-10-19 |
| RH | 状态转移与付费 / 赎回与铸造 (Redemptions / minting) | **T1R-D**<br>RH wwsNET 包装/解包跨市场价差 | **待命**<br>(WATCH) | 冻结块时点买 V3->赎回->卖 V2 价差为负（约 -5.3%）；7天仅在 10/15 出现过 1 次因外部大单引起的 +17% 脉冲，平静期独立套利无 edge，仅作为 B 的退出腿。<br>出处: `reports/rhinc_t1r_20261019/ADVISOR_REPLY_T1R_CN.md:12, 41; reports/rhinc_t1r_20261019/REPORT_CN.md:14` | v2 真实状态下能证明该脉冲跨 >=2 块且能被 backrun 捕获，作为 C 类候选交 T1Q。 | 是<br>(零本金闪贷/原子包装套利) | 2026-10-19 |
| RH | 拍卖（荷兰式拍卖 / 链下限价单签名）(Auctions) | **T1R-E / G008 / G015**<br>RH UniswapX 普通 Filler | **待命**<br>(WATCH / UNKNOWN_DATA) | API 探测仅 0-1 条，链上 Fill 虽多（9347笔/7.6日）但 0 笔直接调 Reactor，高度集中在 top filler 自有合约，疑似非公开/独占流；400 笔链上抽样扣 gas 后仅 10 笔净正，无订单首见数据，分母未知。<br>出处: `reports/rhinc_t1r_20261019/ADVISOR_REPLY_T1R_CN.md:13, 33-35; reports/rhinc_t1r_20261019/REPORT_CN.md:15, 111-114; docs/onchain-research/STANDBY_REGISTER_20261014_CN.md:24` | 链上 SignedOrder 判别显示非独占单/多 filler 竞争比例 >=20%，或订单流公开化/获得 quoter 准入；且未过期、真实可执行正净利与成本证据齐备。 | 是<br>(executeWithCallback 路径为零库存；普通填单为小本金) | 2026-10-19 |
| RH | 交易时段与休市 / 跨场所价差 (Trading hours & market close) | **L-B**<br>RH 美股代币周末跨场所统计套利 | **待命**<br>(WATCH) | 10/11 首晚池价 +-25 bps，开盘后 10 分钟收敛，未触发 >40 bps 偏离阈值；已计 1/4 个周末无净 edge；日常候选为周末 7-11 倍但周末流动性差。<br>出处: `docs/onchain-research/STANDBY_REGISTER_20261014_CN.md:22; docs/onchain-research/HANDOFF_20261012_CN.md:55` | 周日 23:30-01:00Z 窗内，前 6 标的池价相对 HL xyz 中间价偏离 >40 bps 持续 >=5 分钟，或 RH 报价偏离 >40 bps 持续 >=10 分钟。 | 是<br>(小本金（HL 永续保证金 + RH 现货或纯信号腿）) | 2026-10-12 |
| RH | 乘数变更（拆股/分红）(Multiplier changes) | **H3 / STANDBY-MULT**<br>RH 股票代币公司行动乘数切换 | **待命**<br>(WATCH) | 仓库内无独立研究报告，乘数事件稀少，缺乏真实样本。<br>出处: `docs/onchain-research/STANDBY_REGISTER_20261014_CN.md:23; research/review-20261011/reports/链上套利研究轨迹复盘.md:410-415` | 出现拆股、分红或重组公告，且链上代币价与 HL 永续偏离 >40 bps。 | 是<br>(小本金 / 零本金) | 2026-10-14 |
| RH | 集中流动性 / 费率池失衡 (CLMM / Fee tiers) | **C036**<br>RH 爆发期权（同资产多池/多费率档失衡） | **待命**<br>(WATCH) | 旧年期望作废，链上前两名净亏 -80 / -66.7 ETH；10/12 USDG/NVDAx3L 23 笔虽有名义毛利，但频率未知且 12,324 个窗口未覆盖；不得以爆发期权为由延长节点。<br>出处: `docs/onchain-research/STANDBY_REGISTER_20261014_CN.md:21` | 同类事件（同资产多池或多费率档失衡，单窗毛额 >=$5k，且我方可构造额可复算）再现，且 RH 节点裁决后用户决定恢复。 | 是<br>(零本金原子闪贷套利) | 2026-10-13 |
| RH | 集中流动性 / V4 Hook (CLMM / Hooks) | **T9 / HOOK-M2 / T1I**<br>RH 多腿 / hooked V4 竞速 | **关闭**<br>(NO_EDGE_IN_TESTED_WINDOW) | 早期 T9 判定 3+ 腿 lag<=1 块占 87%、hooked 占 86%，无专线节点不可达；T1I/Fable 评审表明 hook 线真实可得保守仅 $35-70/天全赢，乘以胜率先验仅 $5-35/天，且 1,761 个不同 hook，复杂度极高，首单前先做纯 V3 普通池。<br>出处: `docs/onchain-research/20261009/VERDICT_CN.md:7; docs/onchain-research/ADVISOR_REPLY_20261016_FABLE_FIRST_PROFIT_CN.md:20-35; reports/rhinc_t1r_20261019/REPORT_CN.md:13` | 首单跑通之后，或普通池真实可达净利不足需扩展产能时。 | 是<br>(零本金原子闪贷套利) | 2026-10-19 |
| RH | 恒定乘积 / 集中流动性 (CPMM / CLMM) | **T6 / T9-SLOW**<br>RH 慢速股票代币两跳价差 | **关闭**<br>(NO_EDGE_IN_TESTED_WINDOW) | 真实部分仅 $0.34-1.17/h，单笔净利多数 < $1，且大量为 5% 转账税伪影（16笔）或状态问题（17笔），盘子极小；已合并至 2-4 跳统一引擎。<br>出处: `docs/onchain-research/20261009/VERDICT_CN.md:6; research/review-20261011/reports/链上套利研究轨迹复盘.md:73` | 无独立重开触发条件（已并入 C 类主线引擎）。 | 是<br>(零本金原子闪贷套利) | 2026-10-09 |
| RH | 准入与摩擦 / 跨域运维 (Cross-domain operations) | **STANDBY-TRIANGLE**<br>RH 延迟三角测距（去 us-east-1 / us-west-2 微实例） | **待命**<br>(WATCH) | 依赖 R1（PROBE-LITE 统一时间线）结论，PROBE-LITE 证明 29ms 停顿只在家用归档节点，生产节点并无此问题，搬节点未证实显著网络优势。<br>出处: `docs/onchain-research/STANDBY_REGISTER_20261014_CN.md:25; docs/onchain-research/HANDOFF_20261019_T1O_CN.md:26` | R1 证明 80-97 ms 主要为网络段，且经用户批准一次性零值实验。 | 否<br>(需云主机实例费用（预算 $0，一次性 <=$2 须批准）) | 2026-10-18 |
| RH | 集中流动性 / 清算回调预置 LP (CLMM / Callbacks) | **H1**<br>RH 预置流动性吃可预测清算卖压 | **冻结**<br>(INCOMPATIBLE_ATOMIC) | 未做 $0 回放验证，持有 wsNET 库存有严重贬值风险（NET 跌 75%），且在位者卖出腿若走 RFQ/自有库存则不成立。<br>出处: `research/review-20261011/reports/链上套利研究轨迹复盘.md:405-410` | 用 T8 历史清算回放卖出腿，若证明走链上池且冲击深度能被预置 LP 盈利捕获。 | 否<br>(需要持有集中流动性库存资本，资本占用型) | 2026-10-11 |
| Base | 清算（含 LLTV、奖励曲线、回调）(Liquidations) | **C112-S0-S1 / GA-MORPHO**<br>Base Morpho Blue 清算（S0 影子 / S1 受限实盘） | **shadow**<br>(READY_FOR_SHADOW) | 未关闭。实盘机 PID 3696337（S0 影子进程持续运行中），但近期 Base 窗口内未出现符合预声明条件的多笔清算波（GA5：10/09-10/11 仅 8 笔孤立事件，无确认波），且受限实盘要求首条“本可发送”记录后才可经授权上线。<br>出处: `docs/onchain-research/gen/GA5_RECENT_BASE_WAVE_CN.md:14-18; docs/onchain-research/S1_LIVE_RUNBOOK_CN.md:1-5; docs/onchain-research/HANDOFF_20261019_T1P_CN.md:43` | S0 影子首条“本可发送”记录，且通过 prelaunch_check，主流抵押品（WETH/cbETH/wstETH/cbBTC 对 USDC/WETH），单笔 repay <= $500，且用户亲自确认。 | 是<br>(零本金闪电清算回调，仅需约 $50 ETH 用于 gas，单笔 gas <$0.50) | 2026-10-19 |
| Base | 恒定乘积 / 集中流动性 (CPMM / CLMM) | **N-C / NC_CENSUS_BASE**<br>Base DEX 循环套利（N-C 普查 / 非 Morpho 闭环套利） | **关闭**<br>(NO_EDGE_IN_TESTED_WINDOW) | 00 窗虽有 top-20 净 $1,278，但 08 窗扣失败成本后仅 $13.1/h（约 $313/日，低于 $500/日门槛），04 窗为 LP 撤池假象；10/12 判放弃，10/13 用户令 N-R 停，不开第三条线。<br>出处: `docs/onchain-research/STANDBY_REGISTER_20261014_CN.md:27; docs/onchain-research/nevm/NC_CENSUS_BASE_CN.md:1-10` | 00Z 三个补窗（10/09、10/11 00Z、10/11 12Z）实测仍 >$150/h。 | 是<br>(零本金原子闪贷套利) | 2026-10-13 |
| Base | 状态转移与付费 / 收益池抽奖清算 (State transitions) | **R-013 / R-015 / Base T-006**<br>Base PoolTogether 抽奖/收益池套利 | **关闭**<br>(NO_EDGE_IN_TESTED_WINDOW) | 按 R-013/R-015 停止，未验证到可达正净利机会，无开放 keeper 岗位或边际收益低于 gas。<br>出处: `base/docs/base/CLOSEOUT_20261009_CN.md:6; research/review-20261011/reports/链上套利研究轨迹复盘.md:88, 122` | 未登记重开条件（已被定为停止/不要重做）。 | 是<br>(小本金 / 零本金) | 2026-10-09 |
| Base | 拍卖（荷兰式拍卖 / 签名意图）(Auctions) | **Base T-004 / T4A**<br>Base UniswapX 填单套利 | **关闭**<br>(INSUFFICIENT_EVIDENCE / NO_EDGE_IN_TESTED_WINDOW) | 证据不足、采样停止；样本中仅有 5 个终态订单，无已证因果可执行正净利样本。<br>出处: `base/docs/base/CLOSEOUT_20261009_CN.md:11; research/review-20261011/reports/链上套利研究轨迹复盘.md:88, 115` | 未过期、非独占、真实可执行正净利与成本证据齐备。 | 是<br>(小本金 / 零本金) | 2026-10-09 |
| Base | 到期日（PT/固定收益） / NAV 铸赎 (Maturity / expiration dates) | **T4A-PENDLE**<br>Base Pendle PT 跨期/到期套利 | **关闭**<br>(INCOMPATIBLE_ATOMIC) | 仅一个清算抵押品退出样本（-7.37 USDC），且买入持有到期需资本长期锁定，非原子零本金套利。<br>出处: `research/review-20261011/reports/链上套利研究轨迹复盘.md:115` | 未登记重开条件。 | 否<br>(需资金买入并持有到期，资本占用型) | 2026-10-09 |
| Base | 清算（预清算机制 pre-LLTV / pre-LIF）(Liquidations) | **Base G3 PRELIQ**<br>Base Morpho 预清算（Pre-liquidation） | **待命**<br>(WATCH / UNKNOWN_DATA) | 241 个监控市场中，borrower 授权状态全部 UNKNOWN，无真实已有授权样本，且即时退出/资金占用无证据，没有真实授权或残余样本不予开发。<br>出处: `ops/c2/nevm/REPORT-C051-BASE-G3-FINAL-ACCEPTANCE.md:3-7` | 监测到借款人真实开启预清算授权（authorized_position_count > 0）且出现可执行样本。 | 是<br>(零本金闪贷/回调清算) | 2026-10-14 |
| Base | 拍卖（预言机可提取价值 OEV / SVR 拍卖） / pull 型预言机 (Auctions / Pull-based oracles) | **Base G3 SVR/OEV**<br>Base Chainlink SVR / OEV 拍卖机制 | **待命**<br>(WATCH / UNKNOWN_DATA) | 241 行逐市场覆盖中机制全部 UNKNOWN，Chainlink SVR / OEV 官方接入条件与真实拍卖残余无 raw 证据，没有真实残余样本不予开发。<br>出处: `ops/c2/nevm/REPORT-C051-BASE-G3-FINAL-ACCEPTANCE.md:5-7` | 获取到 Chainlink SVR/OEV 部署后公开更新后的真实残余机会交易/状态时间样本。 | 是<br>(小本金 / 需拍卖出价) | 2026-10-14 |
| Base | 时间结构（Flashblocks 200ms sub-block 预确认与排序）(Time structure) | **C112-A1**<br>Base Flashblocks 极速被动排序套利 | **待命**<br>(WATCH) | 被动排序研究已完成并证实 sub-block 内 91.9% 按优先费降序，成为 S0/S1 的出价依据，未作为独立套利路线单独运行。<br>出处: `docs/onchain-research/PROPOSAL_C112_S1_LIVE_CN.md:14-16; tools/base_liq/research/README_CN.md:5-8` | 与 Base Morpho S1 实盘挂钩。 | 是<br>(零本金原子套利) | 2026-10-12 |
| Base | 时间结构与预言机（Chainlink 偏差喂价与时间心跳）(Oracle heartbeat / deviation) | **G012 / T10-B**<br>Base 定时预言机清算触发 | **关闭**<br>(INSUFFICIENT_EVIDENCE / UNKNOWN_DATA) | 320 个估算锚点全拒，关键延迟量未能测出，无法证明我方能先于在位者利用预言机偏差盈利。<br>出处: `docs/onchain-research/gen/G012_BASE_FEED_LIQ_CN.md:10-16; research/review-20261011/reports/链上套利研究轨迹复盘.md:118` | 重新建立有效的喂价时间戳与块内时序测量锚点。 | 是<br>(零本金原子套利) | 2026-10-11 |
| Base | 时间结构与状态转移（预言机喂价、借贷利率变动触发套利）(State transitions) | **S-?**<br>Base S-? 触发源不在 Swap 日志的赢家 | **待命**<br>(WATCH) | 顾问 2026-10-18 裁定“首单前不开新线”；白名单内 4 笔加权毛利仅约 $2.81/天，属边角；需新增非 Swap 触发源订阅（预言机/利率），研发成本高。<br>出处: `docs/onchain-research/STANDBY_REGISTER_20261014_CN.md:52-78` | 首单跑通之后；或我方实得稳定在 $10/天 以上、开始找下一个产能来源时。 | 是<br>(零本金原子闪贷套利) | 2026-10-18 |
| Base | 清算（到期清算）(Liquidations) | **N-J2**<br>Base N-J2 Midnight 清算 | **待命**<br>(WATCH) | 7日清算为 0，NOT_CANDIDATE；10/30 有 29 个市场、已知未偿 >$1.60M 到期。<br>出处: `docs/onchain-research/STANDBY_REGISTER_20261014_CN.md:29, 44` | 10/30 到期后 24 h 内 Liquidate 事件数、修复量与 sender 分布达标；10/31 起一次只读读数（<=0.5 rps）。 | 是<br>(零本金原子清算) | 2026-10-14 |

---

## 二、原语目录逐类对照（未被任何文档研究过的类别）

> 对照基准：`research/review-20261011/reports/链上套利研究轨迹复盘.md` 附录 B §B.4.1 原语目录首版（4 大组、35 个原语）。
> 格式约束：**只列类别名称和“无文档覆盖”，不展开设计**。

### 1. Robinhood Chain (RH) 未覆盖原语

#### (1) 价格形成
- DLMM / bin：无文档覆盖
- 订单簿 (Order Book / CLOB)：无文档覆盖
- RFQ (Request for Quote)：无文档覆盖
- 预言机定价池 (Oracle-priced pool)：无文档覆盖

#### (2) 时间结构
- epoch 结算 (Epoch settlement)：无文档覆盖
- pull 型预言机（谁推送谁决定时刻）(Pull-based oracles)：无文档覆盖
- 资金费率结算点 (Funding rate settlement points)：无文档覆盖
- 到期日（PT/期权/预测市场）(Maturity / expiration dates)：无文档覆盖
- CoreWriter 类确定性延迟 (CoreWriter-style deterministic latency)：无文档覆盖
- 治理生效时点 (Governance execution timelocks/effective time)：无文档覆盖

#### (3) 状态转移与付费
- 再平衡（指数/金库/ve 投票）(Rebalancing: index / vaults / ve-voting)：无文档覆盖
- 坏账拍卖 (Bad debt auctions)：无文档覆盖
- 奖励领取 (Reward distribution / claiming)：无文档覆盖
- 积分/返佣 (Points / fee rebates)：无文档覆盖

#### (4) 准入与摩擦
- KYC：无文档覆盖
- 白名单 keeper (Whitelisted keepers)：无文档覆盖
- 质押门槛 (Staking thresholds / bonded capital)：无文档覆盖
- 非 EVM 工具链 (Non-EVM toolchains)：无文档覆盖

---

### 2. Base 链未覆盖原语

#### (1) 价格形成
- DLMM / bin：无文档覆盖
- 订单簿 (Order Book / CLOB)：无文档覆盖
- RFQ (Request for Quote)：无文档覆盖
- 预言机定价池 (Oracle-priced pool)：无文档覆盖
- NAV 铸赎 (NAV mint/redeem)：无文档覆盖

#### (2) 时间结构
- TWAP 定步 (TWAP cadence/pacing)：无文档覆盖
- epoch 结算 (Epoch settlement)：无文档覆盖
- 资金费率结算点 (Funding rate settlement points)：无文档覆盖
- 交易时段与休市 (Trading hours and market close)：无文档覆盖
- 桥的最终性延迟 (Bridge finality latency)：无文档覆盖
- CoreWriter 类确定性延迟 (CoreWriter-style deterministic latency)：无文档覆盖
- 治理生效时点 (Governance execution timelocks/effective time)：无文档覆盖

#### (3) 状态转移与付费
- 再平衡（指数/金库/ve 投票）(Rebalancing: index / vaults / ve-voting)：无文档覆盖
- 坏账拍卖 (Bad debt auctions)：无文档覆盖
- 奖励领取 (Reward distribution / claiming)：无文档覆盖
- 积分/返佣 (Points / fee rebates)：无文档覆盖
- 乘数变更（拆股/分红）(Multiplier changes: stock splits / dividends)：无文档覆盖
- 转账税/rebase/黑名单代币 (Transfer taxes / rebase / token blacklists)：无文档覆盖

#### (4) 准入与摩擦
- 许可制 AP (Permissioned Authorized Participants)：无文档覆盖
- KYC：无文档覆盖
- 质押门槛 (Staking thresholds / bonded capital)：无文档覆盖
- 非 EVM 工具链 (Non-EVM toolchains)：无文档覆盖

---

## 三、机器可读交付物索引

- 机器可读 JSON 文件：`reports/rhinc_t1r_20261019/COVERAGE/coverage.json`
- 证据来源 commit：`731d6705a`
- 轨迹复盘分支：`claude/onchain-arbitrage-review-b64b59`
