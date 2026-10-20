# 顾问：Base 链还有没有值得推进的套利研究？（Fable，2026-10-19T18:0xZ，date -u，只读）

依据：`wt-base-t1b-20261019/reports/base_t1b_20261019/HANDOFF_20261019_BASE_T1B_CN.md`（Morpho 清算 96% 走 SVR、实留 0%，WATCH_SVR）；`wt-base-line/docs/base/CLOSEOUT_20261009_CN.md`（PoolTogether / UniswapX / PT-RLP 关闭，Morpho 通用小额"≤1 块被抢"）；`onchain-arbitrage-review-b64b59/research/review-20261011/reports/链上套利研究轨迹复盘.md` 冲突 4 与 §6.3；`…/B1_链级竞争格局外部扫描.md` §6；`20261009/T2B_EVM_ARB_CENSUS_CN.md`（Base 15 分钟窗口）。

## 一、结论
**值得做，但只有两题，都是只读普查、$0、各 ≤2 天，有明确的放弃线。** 其余 Base 方向（SVR solver、UniswapX 填单、PoolTogether、PT/RLP、重启 Morpho 管线）不值得再碰。

## 二、Base 上已经排除与尚未排除的
| 方向 | 状态 | 依据 |
|---|---|---|
| Morpho Blue 清算 | **关闭**（SVR 拍卖公开但实留 0%） | T1B B1/B2 |
| PoolTogether / UniswapX / Morpho PT-RLP | 关闭（限被采样对象） | 10/9 CLOSEOUT；10/11 复盘判"可靠" |
| **DEX 原子套利（Uniswap V2/V3/V4、Aerodrome V1/Slipstream 等）** | **误关**：只有一个 15 分钟数据点 | 10/9 普查 Base 行：15 min 净 $32.99（≈$3.2k/天 全体在位者）、17,021 swap 日志 / 2,066 候选 / 356 循环、**42 个 bot / 111 EOA、头号 gross 17.5% / tx 20.8%**（竞争碎片化，与 RH 的 1 家独大不同）；revert 数据缺。10/11 判"标签 B，低成本待命 → 并入修复版 census（6×1h 分层）"，到期 10/25，**至今未做** |
| 代币发射冲击窗口（PoolCreated 后 N 小时） | 未做 | B1 外部扫描 §6：发射冲击"暂时复活"探测型搜索；Flashblocks + 费用下限惩罚广撒网，但定向型 + 新池窗口可能有缝隙 |
| 非主流池型（Hanji CLOB $382M、Tessera V $1.0B、ElfomoFi $293M、Aerodrome 长尾） | 未做 | 同上：覆盖面缝隙，不是速度缝隙 |
| **其他借贷协议清算（Moonwell、Aave v3、Compound v3、Seamless、Fluid、Euler）** | 未做 | 10/11 §6.3 "其他协议清算事件普查"到期 10/25 未做；B1 的归因工具（SELF_UPDATE / PRE_BLOCK / SAME_BLOCK_PUSH）已现成，换协议即可复用 |

## 三、两题的取舍逻辑
- **Base 的游戏规则**：Flashblocks 200 ms 子块、按优先费排序、无公共 mempool。这意味着"同块抢跑"是优先费拍卖，速度优势要靠 Flashblocks 流，我方在 Base 没有节点与低延迟栈。所以**不找速度缝隙，只找两种缝隙**：(a) 块前可判定且持续 ≥2 块的清算（块级管线就够）；(b) 覆盖面缝隙（在位者不碰的池型 / 窗口），以及把 15 分钟那个"$3.2k/天、42 家分食"的数先坐实。
- **题 1（借贷清算归因，复用 B1）排前**：工具现成、方法已验、问题正好是刚关掉那题的补集——"Base 上有没有一个借贷协议，它的清算不走 SVR/OEV、在块前就能判定"。Moonwell（Compound v2 式、标准 Chainlink forwarder、小市场多）是最可能的对象；Aave v3 Base 是否已接 SVR 必须查，不能假定。
- **题 2（DEX 原子套利分层普查）排后**：信息量大但实施面大（6×1h 分层 + 发射窗口 + 池型覆盖 + 优先费占比）；它回答的是"这 $3.2k/天 是不是优先费拍卖吃剩的碎屑"。若优先费中位 ≥ 毛利 50% 且赢家 ≥80% 与触发单同块，那就是 Flashblocks 流的游戏，关闭。

## 四、不要做的
- 不写任何资金路径代码、不部署、不重启 observer/S0、不写 SVR solver、不搬 dRPC key、不碰实盘机与 Ohio 节点（Base 研究一律 U26D + 公共端点池，主机级请求预算写进代码）。
- 不用 30 天总额外推日收入（Base 现金流爆发型：10/08 一天占 30 天 67%）；全部按"平静日 / 爆发日"分列报。
- 任何一题的放弃线到了就写交接关闭，不续期。

## 五、可直接转达给 Base 线会话的任务指令
（下面这段原样转给「Base 线交接与 T1R 优先级 2」会话即可。它是一级，会按执行器阶梯派 agy；只读。）

```
GOAL
Base 链两题只读研究，判定"是否存在不靠速度的套利缝隙"。每题独立验收、独立放弃线；都不写资金路径代码。
  题 1：Base 借贷协议清算归因（Moonwell、Aave v3、Compound v3、Seamless、Fluid、Euler 中在 Base 有部署且 30 天清算 >0 的全部）。
  题 2：Base DEX 原子套利分层普查（修复 10/9 只有 15 分钟数据的缺陷）。

CONTEXT
- Base Morpho 清算已关闭：96% 净额走 Chainlink SVR（Atlas 拍卖，同 tx 更新+清算），实留中位 0%。入口 wt-base-t1b-20261019/reports/base_t1b_20261019/HANDOFF_20261019_BASE_T1B_CN.md。
- 10/9 普查 Base 15 分钟窗口：净 $32.99（全体在位者）、42 bot / 111 EOA、头号 gross 17.5%/tx 20.8%；10/11 复盘判"误关、并入 6×1h 分层 census"，未执行。工具：tools/onchain_research/evm_arb_census.py、rpc_pools.json；原始数据目录见 T2B_EVM_ARB_CENSUS_CN.md。
- 题 1 直接复用 B1 归因管线（B1_ATTRIB_agy：SELF_UPDATE / PRE_BLOCK(持续块数) / SAME_BLOCK_PUSH(idx 差) / IN_BLOCK_UNEXPLAINED；回执日志判 SELF_UPDATE；B−1 块号语义、真实 repay 参数、原始 revert 字节三条方法修正）。
- Base 规则：Flashblocks 200 ms 子块、优先费排序、无公共 mempool → 不找速度缝隙，只找"块前可判定且持续 ≥2 块"与"覆盖面"缝隙。

TARGET / CWD
- 机器：U26D（API 类任务放置规则），目录只新建 /home/u00/mev-research/base/t1b_next_<题>_<日期>/；U26D 磁盘 88%，先 df，产物 <2 GB。
- 工作树：wt-base-t1b-20261019（分支 base/t1b-20261019）下 reports/base_t1b_20261019/{L1_LENDING_agy,D2_DEX_CENSUS_agy}/。
- 端点：公共 RPC 轮巡池（研究用 Alchemy 免费档可用，key 走 env/文件引用）；每端点 ≤3 rps、429/5xx 指数退避、403/CF 永久摘除、逐请求计数落档。不用 dRPC，不搬 key。

CONSTRAINTS
- 只读；不部署、不签名、不发送、不重启任何 Base 进程、不碰实盘机 18.188.1.151 与 Ohio 节点、不开 8548/9642。
- 执行器 spec 必须重申：只新建、禁 rm/rm -rf/git clean/reset；U26D 长任务 nohup … </dev/null & + 短轮询（agy 退出会连带杀远端进程）。
- 每题 ≤2 天；两题可并行派不同执行器；总窗口 10/22 结束，未完成部分按放弃处理并写明。
- 所有金额按"平静日 / 爆发日"分列；禁止用 30 天总额外推日收入；每条结论附数据文件与行号/脚本名。

DELIVERABLES
题 1（L1_LENDING）：
  a. 协议清单表：协议 / 合约 / 预言机类型（Chainlink 标准 forwarder / SVR-DualAggregator / Pyth / 其他）/ 30 天清算笔数 / 清算人数 / 头号份额。Aave v3 Base 是否接 SVR 必须给链上证据（清算 tx 回执首条日志的聚合器 typeAndVersion），不得假定。
  b. 对 30 天清算 ≥20 笔的每个协议，跑 B1 四分类，输出：各类笔数与净额（平静日/爆发日分列）、PRE_BLOCK 的可清算持续块数分布与赢家滞后块数、SELF_UPDATE 占比。
  c. 可退出性：对候选协议的主要抵押品，给 Base 上退出路径（池、深度、单笔 1k/10k USDC 滑点），未测标 UNKNOWN。
  d. 判定：任一协议满足【非 SELF_UPDATE 且持续 ≥2 块 的净额 ≥150 USDC/天（平静日口径）且 ≥30% 该协议净额，清算人 ≥3、头号 <60%】→ 标 CANDIDATE，写一页 shadow 设计备忘（不写代码）；全部不满足 → 关闭"Base 借贷清算"全类，写入交接。
题 2（D2_DEX_CENSUS）：
  a. 6×1h 分层窗口（UTC 02/06/10/14/18/22 各 1 小时，覆盖最近 7 天中 2 个不同日），同一检测器口径（循环 swap、净>0、剔除倾销假阳性，含 V4 PoolManager 路径）。
  b. 每窗口：候选数、循环数、gross/net、bot 数、头号 gross/tx 份额、**优先费/毛利 比值分布**（effectiveGasPrice−baseFee）×gasUsed ÷ gross、**赢家与触发 swap 同块比例**（同块=Flashblocks 流反应）、revert 数与 gas（Blockscout 或 trace 任一可得即可，不可得标 UNKNOWN）。
  c. 发射窗口：最近 30 天 PoolCreated/Initialize 事件，统计新池创建后 0–6 h 内循环套利的在位者捕获率与净利 vs 稳态；给"窗口内无人捕获的价差"样本 ≥10 条（如有）。
  d. 覆盖面：在位者 356 类循环触及的 venue 集合；Aerodrome 长尾 / Hanji / Tessera / Elfomo 等是否出现在赢家路线里；给出"有持续价差但 30 天无套利 tx"的池 ≥10 个（如有），附价差与深度。
  e. 判定：同时满足【6 窗口中位净 ≥$1.5k/天（在位者全体，trimmed）、头号 tx 份额 <40%、同块比例 <60%、优先费/毛利中位 <50%】→ 标 B+ 写一页"Base DEX 覆盖面 shadow"设计备忘；同块比例 ≥80% 或优先费中位 ≥50% → 判"Flashblocks 流/优先费拍卖"，关闭 Base DEX 速度缝隙；发射窗口或覆盖面任一有 ≥10 条无人捕获样本 → 单列 WATCH 并给触发器。

VALIDATION
- 每题一份 T1_ACCEPTANCE_CN.md：执行器原始输出尾部、一级独立复算（至少抽 10 笔逐笔核回执）、数据文件 sha256、RPC 请求计数与端点列表。
- 给顾问（Fable，local_843208a7）终审前先发 ≤6 行结论 + 文件路径；判定表的四个阈值如需调整，先说明再调。
```
