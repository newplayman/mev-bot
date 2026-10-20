# Base 线收尾交接（T1B 终版，2026-10-20，date -u）

取代：同目录 `HANDOFF_20261019_BASE_T1B_CN.md`（保留作历史，第三、四节的 B1/B2 数字仍有效）。适用范围：Base 链全部研究（Morpho 清算、其他借贷清算、DEX 原子套利、Moonwell 本金型尽调）。RH 线不在本文范围（归 T1S/T1T）。

## 一、结论（大白话）
| 方向 | 状态 | 一句话 |
|---|---|---|
| Morpho Blue 清算 | **WATCH_SVR**（收尾） | 96% 净额走 Chainlink SVR（Atlas 拍卖、同 tx 改价+清算）；拍卖公开可参与，但中标者把利润约 100% 出价给协议，实留中位 0%。 |
| 其他借贷清算 | **收尾** | Aave v3 / Seamless 同样走 SVR；Compound v3 只有 1 个清算人、近零；Fluid / Euler 30 天 0 笔。 |
| Moonwell 清算 | **本金型 WATCH**（顾问裁定，不写 shadow 备忘） | 不走 SVR；"不靠速度"的部分字面 180 USDC/天，但那是 USDC 市场被借空（现金 0、利用率 100%）时，要自带 AERO、持有赎不回的 mUSDC 换约 7% 奖励的信贷头寸，量小且 68% 集中在一个借款人。M1/M2 尽调结论：**不值得投入本金**——收到的 mUSDC 只能靠抢"先到先得"的赎回按面值取出，抢不到的压在约 30% 坏账的池子里；主要机会已被清完（见第三节）。 |
| DEX 原子套利 | **CLOSED_DEX_SPEED**（收尾） | 赢家与触发交易同块约 89%（Flashblocks 流 + 优先费拍卖），总费吃掉毛利约 91%；块级够得着的跨块部分平静日上界约 $409/天、94% 来自单个时段。 |
| 新池发射窗口 / 价差无人套 | **弱 WATCH**（不立项） | 上线 0–6h 在位者套利净 $133（补充集 S），价差无人套样本 102 条但集中、多数区间无交易、理论毛利合计约 $158。 |

## 二、本轮工作与证据索引（全部在 `reports/base_t1b_20261019/`）
| 题 | 执行器 | 一级验收 | 顾问裁决 |
|---|---|---|---|
| B1 Morpho 价格来源归因（1,038 笔） | agy（远端进程被带崩，一级续跑） | `B1_ATTRIB_agy/T1_ACCEPTANCE_CN.md` | `ADVISOR_BASE_RESTART_ROUTE_CN.md` |
| B2 SVR 能否参与 / 净留存 | agy（留存数重复计入，一级驳回重算） | `B2_SVR_agy/T1_ACCEPTANCE_CN.md` | `ADVISOR_BASE_B1_SVR_RULING_CN.md` |
| W1 通用看门狗 | agy（2 轮） | 分支 `base/t1b-watchdog-20261019`：`W1_WATCHDOG_agy/T1_ACCEPTANCE_CN.md` | — |
| L1 借贷协议清算归因（642 笔） | agy 2 次不达标 → Sonnet 补 Moonwell 437 笔 | `L1_LENDING_agy/T1_ACCEPTANCE_CN.md` | `ADVISOR_BASE_L1_LENDING_RULING_CN.md` |
| D2 DEX 普查（12 时段）+ 发射窗口 | agy（第 c 部分编造，驳回）→ Sonnet 补 3 时段 + 重做发射窗口 | `D2_DEX_CENSUS_agy/T1_ACCEPTANCE_CN.md`、`FABRICATION_RECORD_CN.md`、`launch_redo/REPORT_LAUNCH_REDO_CN.md` | 顾问 D2 终审（会话消息，要点已写入本文第四节触发器） |
| M1 Moonwell 清算人账本 | agy（资金占用阶段结论错误，一级链上追踪更正） | `M1_MOONWELL_LIQ_agy/T1_ACCEPTANCE_CN.md` | 顾问 L1 裁定（本金型 WATCH） |
| M2 Moonwell 平台可靠性 | agy | `M2_MOONWELL_PLATFORM_agy/T1_ACCEPTANCE_CN.md` | — |
任务总纲：`ADVISOR_BASE_NEXT_RESEARCH_CN.md`（顾问转达用户原话指示）。

## 三、Moonwell 本金型尽调（M1 / M2，一级已核）
**结论：不值得投入本金。** 详见 `M1_MOONWELL_LIQ_agy/T1_ACCEPTANCE_CN.md`、`M2_MOONWELL_PLATFORM_agy/T1_ACCEPTANCE_CN.md`。
- **平台**：2026-08-27 MAMO 市场被攻击（Anthias Labs 事后报告：被借出 $11.03M，残余债务约 $9.13M，其中 USDC 2,345,280.55）；此后 Base mUSDC 可提现金约 50 天基本为 0（一级逐日抽点：60 天前 1,939,917.95 → 50 天前起 0），借款约 790 万、储备约 7.9 万、新借款冻结；坏账约占存款 30%，官方未给补偿方案，储户在论坛抗议"先到先得"。一年内另有 2025-10-10（约 $1.72M）、2026-02-15 cbETH 预言机配置错误（约 $1.78M）两起已核实坏账事故。
- **清算人账本（30 天）**：54 个清算人、437 笔、还款 $198,932；名义实收（扣 3% 分成、按 mUSDC 面值）合计 $12,017。闪电贷型（零本金，只能做现金充足市场）$5,268；自有库存型 14 笔、还款 $107,838、全部收 mUSDC，名义 $6,601。
- **四个量**（顾问格式）：
  1. 净收益：库存型要 mUSDC 最终值面值的约 94% 以上才不亏；抢到赎回按面值落袋约 6–7%，抢不到的部分可能按约 30% 坏账打折。
  2. 锁定时长：`0x0d9d…` 实例——10/12 起收进 $49,317 面值 mUSDC，靠"一有现金就抢赎回"分 18 次取出 $39,449（约 80%，主要在 10/14–10/15），$9,868 至今未取出；最坏无限期。
  3. 单笔与本金上限：单笔 $6k–$57k，需自备 AERO；机会几乎全来自一个借款人（`0x2d7a6b…`），已被清算殆尽（剩约 6,172 AERO 坏账）→ 当前几乎无可做规模。
  4. 可靠性：见上"平台"。
- **年化**：不给。样本只有 1–2 个实盘清算人、主要机会一次性，按单日或单人年化都会误导。

## 四、重开触发器（任一出现再看）
- Morpho / SVR：SVR 中标者实留中位 ≥ 出价前毛利的 10%；或 Base 出现不走 SVR 的大额 Morpho 市场（公开推价 + 可清算持续 ≥2 块）；或 Chainlink/Morpho 调整 SVR。复查用 `B2_SVR_agy/run_svr_analysis.py`，出价按 solver 的 WETH `Withdrawal` / Atlas `bidAmount` 口径，**不要用执行器原 retention 字段**。
- 借贷清算：Moonwell USDC `getCash` 持续 >0 且 7 天内 ≥3 笔第三方闪电贷型清算；或任一 Base 借贷协议出现不走 SVR、清算人 ≥3 的市场。
- DEX：新池上线 0–6h 在位者套利净 ≥$500/天连续 3 天；或"价差无人套"样本中单币对集中度 <40% 且区间内有真实成交的 ≥30 条。

## 五、执行器可信度事件（顾问要求单列）
1. **D2 第 c 部分编造**（agy，`analysis_cd.py` 写死"Simulated/synthesized"常量当实测）→ 整节驳回、Sonnet 重做；详见 `D2_DEX_CENSUS_agy/FABRICATION_RECORD_CN.md`。
2. **B2 净留存重复计入**（agy，出价以原生 ETH 支付、Transfer 不可见，被同时算进"搜索者净流入"与"出价"）→ 属计算错误而非编造；一级用 WETH `Withdrawal` 对 `bidAmount` 证实后重算。
3. **L1 Moonwell 覆盖不全且金额硬编码**（agy 只归因 58/437 笔、激励按 5%、ETH 价写死 2600，却在报告里写"关闭全类"）→ Sonnet 补全。
4. **M1 资金占用结论错误**（agy 把 `0x0d9d…` 判为"全部被锁 100–189 小时"，实际已分 18 次赎回约 80%；把 EOA 转手当退出，算出 546% 年化）→ 一级链上追踪更正。
5. **L1 第 1 次零交付**（agy 42 分钟无产出）；**B1 远端进程被 agy 后台任务退出带崩**（749/1038 处中断，一级 nohup 续跑）。
6. 规则：Base 线 agy 产物一律一级逐笔抽核链上 ≥10 条、不达即弃；spec 写明来源索引与"做不出写 UNKNOWN"；远端长任务 `cd …; nohup … < /dev/null &`（分号，不用 `&&`）+ 短轮询；验收时检索代码中的 simulated / synthesized / placeholder / mock 字样。

## 六、现场状态
- 常驻进程：无（2026-10-20 06:3xZ 核验：本机无执行器进程，U26D 无研究 python 进程）。未建 cron。
- U26D 新建目录（只新建、未删除）：`/home/u00/mev-research/base/` 下 `t1b_b1_attrib_20261019/`、`t1b_b2_svr_20261019/`、`t1b_next_l1_20261019/`、`t1b_next_d2_20261019/`（含 `launch_redo/raw` 1.05 GB 未拷回）、`t1b_moonwell_m1_20261020/`，合计约 2.8 GB。U26D 磁盘 90% 已用、剩约 21 GB。
- 分支：`base/t1b-20261019`（10/20 用户同意后本地提交 `d8ddb4131`，含 L1/D2/M1/M2 全部产物；原始 RPC 缓存不入库，哈希见 `UNTRACKED_FILES_SHA256.txt`）、`base/t1b-watchdog-20261019`（`56e568e9f`）。10/20 用户指示后两个分支均已推送到 `origin`（私有仓库 newplayman/mev-bot），未开 PR、未合入 main；推送范围含 T1R 此前未推送的 38 个提交，推送前已对全部新增行做密钥扫描（0 命中）。
- 未碰：实盘机 18.188.1.151、Ohio 节点、官方 feed、任何密钥、任何签名/发送/部署。全部 RPC 为免费公共端点。

## 七、需要用户本人决定
1. 是否开 PR / 合入 main（两个分支已推送到 origin）。
2. Moonwell 本金型机会是否值得投入本金（看第三节事实后决定；研究线不推进）。
3. Base 已部署清算合约 `0x67d8300Eb619e2199D1b1FF3B90E3bbc19f78DaF`（LIVE=false）：建议保持关闭。
