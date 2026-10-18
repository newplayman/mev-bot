# 待命登记表（B.9）— 2026-10-14

> 性质：只读登记，不构成任何授权。仓库时钟 `date -u` 实测 2026-10-13T20:00Z；N-E 10/14 07Z 终裁尚未发生。
> 标签：**已归档** = 用户已停或已收口，不再自动运行；**未验证、暂不投入** = 证据有缺口，仅只读待命。
> 编号注意：nevm 的 C036 = ND-F 发布年龄诊断；RH 爆发期权的 C036 = liq 线（C036-POP / C036-HIST）。下表以线名为准。

| 线 | 当前结论与证据出处 | 触发器（什么事件才重启） | 监控方式（只读、免费） | 月预算 | 到期日 | 到期处置 |
|---|---|---|---|---|---|---|
| **BSC** 【未验证、暂不投入】 | 9/28 R20 微实盘 5 门槛未满足。9/24–27 离线重构 36,000 笔闭环，STRICT 毛利 $4,120.69（未扣 gas，非净利；DEGENERATE 标记）。10/13 保留清单未列 BSC，仓库内无 10/13 后结论。出处：`docs/r20/R20_STATUS_CN.md` §4–5、`docs/r20/BSC_GATE_PROPOSAL_CN.md`、`docs/HANDOVER_CN.md:165` | 微实盘门槛 5 项在扣除真实 gas 后全部满足，且用户书面重议 | UNKNOWN：只读核查 U26D `bsc-forward-capture.service` 是否仍在跑（磁盘增长约 3 GB/天） | $0 | 2026-10-28 | 未触发则归档；若采集仍在跑，先报用户，获批后再停 |
| **Gnosis 100** 【已归档】 | 14 窗（10/08 h00–h13）去 top3 中位 $0.0356/h，常态约 0；h11 单小时 $40.6/h，剔除后均值 $0.33/h。G024BE 冻结样本：434 候选抽 50，严格正闭环 17 笔（未扫全窗、净额未证）。N-R 结网后被用户 10/13 停。出处：`ops/c2/nevm/REPORT-C025-GNOSIS-RECHECK-ACCEPTANCE.md`、`docs/onchain-research/gen/G024BE_GNOSIS_REPLAY_CN.md`、`ops/c2/nevm/REPORT-C041-USER-STOP-RESIDUAL-LIMITS.md` | 四项证据齐备并证实可达净额 >0：我方原子路径、资本与 gas 压力、竞争捕获率与失败归属、完整定价与全部策略费用收益（C025 所列） | 无（停） | $0 | 2026-10-28 | 归档；历史缓存保留，不删除 |
| **PulseChain 369** 【已归档】 | 10/12 判放弃（NC_PULSE）→ 10/13 N-R 重判结网（NR-RECHECK）→ 10/13 用户令 N-R 停（C041）。数据：6h 窗 DEGENERATE，去 top3 扣失败费约 $498/日（刚低于 $500 线），top1 0.41、top3 0.81。出处：`ops/c2/nevm/REPORT-NC_PULSE.md`、`ops/c2/nevm/REPORT-NR-RECHECK.md` | 样本 ≥24h 非退化，且 trimmed 日净 ≥$500、top1 <60%（NCV 判据） | 无 | $0 | 2026-10-28 | 归档 |
| **Polygon 137** 【已归档】 | 10/13 NC_POLY 判放弃，NR-RECHECK 改判结网（机械区间 $49.2–73.8/日），用户 10/13 令 N-R 停。数据：2h 窗，循环 tx 55 笔，top1 0.89（判据 <0.60 不过），去 top3 外推约 $492/日。出处：`ops/c2/nevm/REPORT-NC_POLY.md`、`ops/c2/nevm/REPORT-NR-RECHECK.md` | 同上判据（样本 ≥24h，top1 <60%，trimmed ≥$500/日） | 无 | $0 | 2026-10-28 | 归档；零知识 EVM 见下方 G024 行 |
| **Arc 5042** 【已归档】 | NR-RECHECK 结网，机械区间 $6.4–25.1/日（报告另称定价缺口未修前上界 $167/日）；`ops/c2/nevm/NC3/result_arc.json` 已产出；用户 10/13 令 N-R 停。出处：`ops/c2/nevm/REPORT-NR-RECHECK.md`、`ops/c2/nevm/REPORT-C041-USER-STOP-RESIDUAL-LIMITS.md` | 修复原生 USDC 映射定价缺口后重扫，且 trimmed ≥$500/日、top1 <60% | 无 | $0 | 2026-10-28 | 归档 |
| **Monad 143** 【已归档】 | NR-RECHECK 结网（余量最小，$0.14–0.62/日）。闪贷可行性：Vault 与 Morpho 无代码，遇 429，单笔借还 UNKNOWN。用户 10/13 令 N-R 停。出处：`ops/c2/nevm/REPORT-NR-RECHECK.md`、`ops/c2/nevm/REPORT-NR-FLASH-FEASIBILITY.md` | 闪贷部署可用（Vault/Morpho 有代码）且同判据 trimmed ≥$500/日 | 无 | $0 | 2026-10-28 | 归档 |
| **HyperEVM 999 / ND-F（N-D 跨域价差）** 【已归档】 | N-R 结网，$1.2–3.3/日（NR-RECHECK）；N-D 10/12 有效 3,485 样本仅 1 点 net>0（≈0）。ND-F 新鲜报价修复两轮 PARTIAL，fix_verified=false，用户 10/13 16:34Z 令停（C044）。发布年龄诊断：发表时效 fresh 548/3642 = 15.0%（2000 ms 阈值）。出处：`ops/c2/nevm/REPORT-C044-ND-REPAIR-FINAL-STOP.md`、`ops/c2/nevm/REPORT-C036-NDF-PUBLISH-AGE-ACCEPTANCE.md` | 报价修复经父级实测（可执行 EVM 报价、净差、原始响应存档），且 N-D 配对净差 >0 连续 7 日 [拟] | 无（停） | $0 | 2026-10-14 04:05Z（修复硬截止；C044 已先行停） | 到期即归档；不以改标签冒充修复 |
| **Sui / NAVI（1 日任务）** 【已归档】 | C047 PARTIAL 收口（10/13 17:10Z）：历史 storage 查询可用，但未重建借款人轨迹，HF 首次 <1 到清算的延迟 UNKNOWN；10/12 已知 5 个 sender 共 56 tx，10 笔 FAILURE，5 笔含 liquidation_v2，全网失败数 UNKNOWN。月跑 PID 94294 与 T108 53542 已 TERM（C041）。出处：`ops/c2/nevm/REPORT-C047-NAVI-ONE-DAY-FINAL.md`、`ops/c2/nevm/REPORT-C041-USER-STOP-RESIDUAL-LIMITS.md` | 用户另行授权后做借款人历史 Table 轨迹（C047 已证历史查询可用）；无自动触发 | 无。PID 94294 在 HANDOVER 记为 NAVI 日触发、在 C041 记为月跑，需只读 ps 核实是否仍在跑（UNKNOWN） | $0 | 2026-10-14 16:05Z（1 日硬截止，C041，早于默认到期） | 到期即归档；NAVI 禁止新派活 |
| **Sui 补充：AlphaLend（N-H）与竞争 gas（N-G）** 【未验证、暂不投入】 | N-H 普查 CANDIDATE_FOR_ECONOMIC：105 事件、10 个 sender、top1 39%；经济净额 UNKNOWN，不得当机会。N-G：NAVI 中 ≥5x gas 占 11.4%（255/2236）。出处：`ops/t2/nevm/NH_ALPHAFI/ACCEPTED_PARTIAL_T110/DELIVERY_CN.md`、`ops/t2/nevm/NG_GAS/ACCEPTED_PARTIAL_T107/DELIVERY_CN.md` | 扣 gas 与失败费后净额 >0 且 top1 <60% 被证实 [拟] | 无 | $0 | 2026-10-28 | 归档；本行未经一级裁决，见注 4 |
| **Arbitrum** 【未验证、暂不投入】 | 撤销"放弃（强）"。G024B：真闭环未证，撤销默认 LOW_COST_STANDBY。Timeboost 已被 PGA + Fast Feed 取代（2026-09-24）为指令所述，尚未核实官方博客。出处：`docs/onchain-research/ADVISOR_DIRECTIVE_20261014_CN.md:35`、`docs/onchain-research/gen/G024B_ARBITRUM_CN.md:19` | 一级核实官方博客并更新链机制表；且出现有原始 ledger 的真实闭环样本 [拟] | 无（链机制表只读核一次） | $0 | 2026-10-28 | 未触发即归档 |
| **AVAX 43114** 【已归档】 | C041 用户停（10/13 16:17Z）。C028 离线验收：失败费 556 笔共 1.612 AVAX 已证；307 个循环候选；6h 全扣净额 UNKNOWN。C013 曾因预算 40,000 请求用尽而停。出处：`ops/c2/nevm/REPORT-C028-AVAX-C017-OFFLINE-ACCEPTANCE.md`、`ops/c2/nevm/REPORT-C013-AVAX-BUDGET-STOP.md`、`ops/c2/nevm/REPORT-C041-USER-STOP-RESIDUAL-LIMITS.md` | 仅用户本人书面重开（C041：停止不等于证伪，不自动重开）；参考：整链年化成本 >全部策略年均收益已证则关链 | 无 | $0 | 2026-10-28 | 归档 |
| **N-R / NRF 跨链结网（伞行）** 【已归档】 | 10/13 NR-RECHECK：8 链中 6 结网、2 待命、0 放弃，但收益为机械份额情景。NRF 闪贷六链严格单笔借还全部 UNKNOWN，未立项。用户 10/13 CLOSED（C041）。出处：`ops/c2/nevm/REPORT-NR-RECHECK.md`、`ops/c2/nevm/REPORT-NR-FLASH-FEASIBILITY.md`、`ops/c2/nevm/REPORT-C041-USER-STOP-RESIDUAL-LIMITS.md` | 用户重开；或六链借还可行性证据齐备 | 无 | $0 | 2026-10-28 | 归档；本行不单独视为新线 |
| **RH 爆发期权（C036）** 【未验证、暂不投入】 | 旧年期望作废（链上前两名净亏 −80 / −66.7 ETH）。10/12 14:03–14:31Z USDG/NVDAx3L 23 笔，USDG 毛 $25,212.75（已复算）。POP 补样：107 笔已知稳定币闭环，名义毛 $117,487（非净利），12,324 个窗口 UNKNOWN 未覆盖；频率 UNKNOWN。出处：`docs/onchain-research/ADVISOR_CONSULT_20261013_CN.md:19`、`ops/c2/liq/REPORT-C036-POP-FINAL-PARTIAL.md`、`ops/c2/liq/REPORT-C036-HISTORICAL-FINAL-STANDBY.md` | 同类事件（同资产多池或多费率档失衡，单窗毛额 ≥$5k，且我方可构造额可复算）再现；且 RH 节点裁决后用户决定恢复 [拟] | 无（补样与家庭节点抽样已停） | $0 | 2026-10-28 | 归档；不得以爆发期权为由延长节点（指令 B.7） |
| **RH 美股周末线（L-B）** 【未验证、暂不投入】 | 周末窗 941 笔、trimmed $35.7/天，k=0 金额份额 46.4%；工作日盘中候选约为周末 7–11 倍。L-B 10/11 首晚：池价 ±25 bps，重开后 10 分钟收敛，未触发；已计 1/4 个周末无净 edge。出处：`docs/onchain-research/HANDOFF_20261012_CN.md:55`、`ops/c2/liq/LB-STANDBY_CN.md` | 周日 23:30–01:00Z 窗内，前 6 标的池价相对 HL xyz 中间价偏离 >40 bps 持续 ≥5 分钟，或 RH 报价偏离 >40 bps 持续 ≥10 分钟；触发即 [ESCALATE] | 复用 lb_weekend_controller.py，60 s 一轮，只读 pool_slot0（家庭节点）与 HL mid（Mac） | $0（备用 key2 仅降级，≤20k CU/月，超限即停） | 2026-10-26（LB 明确到期，早于默认） | 未触发即放弃 L-B 并归档 |
| **RH 股票代币公司行动乘数** 【未验证、暂不投入】 | UNKNOWN：仓库内无独立研究报告。"乘数"仅见于 L-B 的 token 价换算（`ops/t2/liq/REPORT-LB-ACCEPTED.md:5`）与被否决的 6.2× 乘数假设（`docs/DECISION_GATE_NOTES_CN.md:22`）。指令 A.3.2 只读待命行列明。 | [拟] 拆股、分红或重组公告，且链上代币价与 HL 永续偏离 >40 bps | 无（未立项） | $0 | 2026-10-28 | 未触发即归档；一级需补充触发定义 |
| **UniswapX（RH）** 【未验证、暂不投入】 | G008 收口：21 次正毛利路线模型报价（18 次 STALE_AFTER_PROVEN_FILL，2 次 STALE_DEADLINE，1 次净额 UNKNOWN）；已证因果可执行正净利样本 0；G015 定档 LOW_COST_STANDBY。出处：`docs/onchain-research/gen/G008_RH_UNISWAPX_CN.md:9–15` | 未过期、非独占、真实可执行正净利与成本证据齐备（G008 第 15 行原文） | 无（工具留存，未启监控） | $0 | 2026-10-28 | 归档 |
| **RH 延迟三角测距（去 us-east-1 / us-west-2 微实例）** 【未验证、暂不投入】 | UNKNOWN，未执行。仅见于指令 A.1 与 A.3.2 只读待命行；依赖 R1（PROBE-LITE 统一时间线，指令 B.3）结论，仓库内未见 R1 交付。出处：`docs/onchain-research/ADVISOR_DIRECTIVE_20261014_CN.md:25、77、112` | R1 证明 80–97 ms 主要为网络段（指令 B.3） | 无；须先经用户批准的一次性零值实验 | $0（一次性 ≤$2 须批准，未批准前为 0） | 2026-10-28 | 未触发即归档；若 R1 显示处理段占大头则直接归档 |
| **N-E（HIP-4 结果市场代理读数，HyperCore；与 HyperEVM 999 分开）** 【待 N-E 终裁】 | 10/12 读数 weekly_proxy_usd $22,184，但仅 1 小时蜡烛，非周量，不是利润；年均收益与 N-D/N-C 去重 UNKNOWN。终裁结果：待 N-E 终裁（10/14 07Z，结果未知）。规则：只有链年化日常成本 > 全部策略年均收益之和才可关链。出处：`ops/c2/nevm/REPORT-NE-FINAL-PREP.md`、`ops/c2/nevm/REPORT-C048-STANDBY-ONLY-NE.md` | 终裁结论（待 N-E 终裁） | 无新增；watcher PID 62104 按 07Z 槽位收口（只读） | $0 | 2026-10-14（终裁日，资料中的明确终点） | 终裁后按结论关链或保留待命，不追加读数 |
| **Base DEX 循环套利（N-C 普查，非 Morpho）** 【已归档】 | 00 窗 20/20 真实闭环，top-20 净 $1,278（top1 58%，top3 86%）；08 窗扣失败成本后 $13.1/h（约 $313/日，<$500）；04 窗为 LP 撤池假象，无效；12/16/20 窗无结果文件（NC3 中无 result_base*）。10/12 判放弃，10/13 N-R 结网后被用户停。出处：`ops/c2/nevm/REPORT-NCV.md`、`ops/c2/nevm/REPORT-NC_VERDICTS.md` | 00Z 三个补窗（10/09、10/11 00Z、10/11 12Z）仍 >$150/h（NC_VERDICTS 原文） | 无 | $0 | 2026-10-28 | 归档；Base Morpho 清算线不受影响 |
| **Aptos（N-I）** 【未验证、暂不投入】 | N015 严格普查不可用（TRON/TON/Aptos 高版本验收不可作严格普查）；N016 经济汇总为"低成本待命（研究暂存）"；N003 注明"待一级裁决"。可达覆盖与设施成本 UNKNOWN。出处：`docs/onchain-research/nevm/N016_ECONOMIC_SUMMARY_CN.md:8`、`docs/onchain-research/nevm/N003_CENSUS_CN.md:108,115` | UNKNOWN（指令与 N016 均未给）；[拟] 一级裁决后定 | 无 | $0 | 2026-10-28 | 未触发即归档 |
| **N-J 清算（Term V2 / JustLend / Midnight）** 【未验证、暂不投入】 | Term：7 日清算 0，全史仅团队 backstop，NOT_CANDIDATE。JustLend：7 日清算 0，全网自上线仅 1 笔，NOT_CANDIDATE。Midnight（N-J2）：NOT_CANDIDATE，改为低成本待命；10/30 有 29 个市场、已知未偿 >$1.60M 到期。出处：`ops/c2/nevm/REPORT-NJ_TERM.md`、`ops/c2/nevm/REPORT-NJ_JUSTLEND.md`、`ops/c2/nevm/REPORT-NJ_MIDNIGHT2.md` | Midnight：10/30 到期后 24 h 内 Liquidate 事件数、修复量与 sender 分布达标；Term/JustLend：[拟] 出现非团队 backstop 的成功清算 | Midnight：10/31 起一次只读读数（Base + ETH 公共 RPC，≤0.5 rps）；Term/JustLend 无 | $0 | 2026-10-28（默认；Midnight 原定 11/06，与触发日冲突，见注 1） | 未触发则归档 |
| **G024 其他链（OPBNB、Polygon zkEVM、Redstone、Linea、Mantle）** 【未验证、暂不投入】 | 指令清单外补登。OPBNB（BSC 系 L2）：19 笔逐笔分析，closed_loop=0，闭环 fixture NOT_TESTED。zkEVM：窗口判 STALE_ENDPOINT_SNAPSHOT，候选 0。Redstone：窗口未建立，候选量 UNKNOWN。Linea：2 笔核对，无正闭环识别；Mantle：无 hash 交集，UNKNOWN。出处：`docs/onchain-research/gen/G024H_OPBNB_CN.md`、`G024J_POLYGON_ZKEVM_CN.md`、`G024X_REDSTONE_CN.md`、`G024BD_PRIORITY_REPLAY_CN.md` | [拟] 闭环 fixture 测试通过且出现真实正闭环样本 | 无 | $0 | 2026-10-28 | 未触发即归档 |
| **RH wsNET/USDG 每日触发器（G-K）** 【未验证、暂不投入】 | 指令清单外补登（RH 侧）。10/11 实跑一次：RH 近 7 日清算 53/53，目标市场 44；毛奖励 USD UNKNOWN（无价格证据）。仅事件数触发。出处：`docs/onchain-research/gen/GK_WSNET_TRIGGER_CN.md:10–13` | 事件数阈值触发（阈值以 GK 文件为准），触发即报一级 | 无 runner 运行证据，是否仍在跑 UNKNOWN（需只读核实） | $0 | 2026-10-28（默认；GK 自身写 11-10，晚于默认） | 未触发即归档 |

月预算全为 $0。任何一次性或付费支出须用户另行批准，本表不授权。
到期未触发即归档。默认到期日 2026-10-28；仅当资料中有更早明确到期时提前，来源已在表中标注。
不开第三条线，直到 Base 或 RH 出现第一笔真实净正。

**注（需一级裁决）**
1. Midnight 触发日（10/30–10/31）晚于默认到期 10/28；按规则应归档，请裁决是否顺延（原定到期 11/06）。
2. N-E 结果未知，写作"待 N-E 终裁"；10/14 07Z 终裁后补填。
3. 标 UNKNOWN 的进程状态（BSC 采集、NAVI 日触发 PID 94294、G-K runner）需只读 ps 核对，本表未执行任何远程命令。
4. Sui 补充行（N-H / N-G）与 G-K 行属补登，未经一级确认；NK 系列（ops/c2/nevm/NK*）未逐条核查，结论 UNKNOWN。

## 一级裁决（2026-10-13T20:01Z）
1. N-J Midnight：触发日已知（10/30–31）且只读 $0，到期日放宽到 2026-10-31，届时未触发即归档。
2. C036 编号冲突：以"线名"为准（nevm C036 = ND-F 发布年龄诊断；liq C036 = RH 爆发期权）。
3. BSC：确认"未验证、暂不投入"。
4. 标 [拟] 的触发器：暂按草案执行，10/21（R3 闸门日）一级统一复核一次。
5. Sui 补充（AlphaLend N-H）与 G-K 补登：接受入表。
6. nevm NK 系列：UNKNOWN，由 c2-nevm 在 N-E 终裁核收时补填。
- 进程类 UNKNOWN（BSC 采集、NAVI 94294、G-K runner）由 health_tick / 各线二级只读 ps 核实后填写，不为填表新连外部端点。

## S-? 触发源不在 Swap 日志的赢家（T1N 记录，2026-10-18）

**状态：低成本待命，首单后再看。不立项。**（顾问 2026-10-18 裁定"首单前不开新线"，T1N 用加权数据确认了优先级。）

- **现象**：K1 七日分层样本 203 笔赢家里，**19 笔（9.4%）找不到可信触发单**——它们之前碰过同池的交易全是其它套利者，一笔普通交易都没有（`n_pre_ord = 0`）。推断触发源不在 Swap 日志里：预言机喂价、借贷利率变动、跨所价差重定价，或触发单在 3 块回看窗口之外。
- **规模（加权到 7 天，全市场毛利口径，非我方份额）**：
  | 口径 | 加权毛利 | 折合每天 | 占全部赢家 |
  |---|---|---|---|
  | 全部 203 笔赢家 | $798.00 | $114.00 | 100% |
  | 19 笔无触发单 | $72.93 | $10.42 | 9.1% |
  | **其中整条路线在我们 43 池白名单内的 4 笔** | **$19.67** | **$2.81** | **2.5%** |
- **分类**：36 个涉及池子里 13 个在我方白名单内；按笔数，4 笔整条在白名单内、10 笔部分腿在内、5 笔完全在外。
- **为什么现在不做**：白名单内那部分只有约 $2.81/天 毛利（我方实得会更低），相对全市场 $114/天 属边角；且这批不在首轮白名单的发现逻辑能看到的范围内，要做就得新增非 Swap 的触发源订阅（预言机/利率），是一条新线。
- **值得注意的反面**：这 4 笔单笔毛利 $0.32 / $0.86 / $5.10 / $10.30，**明显大于我们影子当前产出的候选（$0.09–$3.43）**。即"看不见的那批里有大鱼"。若首单之后要扩产能，这条线的单笔质量比加密货币对内的小额套利高。
- **证据**：`wt-liq-t1n-rust-sender-20261018/reports/TRIGGER-LOCATION.md`（348 行，零模型反驳检验）；逐笔结果 `amd-mi50:/data2/t1n-trigger-loc-7f3a2b/trigger_rows.jsonl`；池子与白名单比对由 T1N 2026-10-18 实算。
- **复查触发条件**：首单跑通之后；或我方实得稳定在 $10/天 以上、开始找下一个产能来源时。
