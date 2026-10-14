# 口径修正清单（2026-10-14，只读审计）

> 范围：ART 的 docs/ 与 ops/ 下文件，及其原始 JSON/CSV 出处。未改代码，未连 RPC/SSH，未发交易，未 commit。UNKNOWN = 原始出处中找不到。算术推导均标明。

## 总览
- 第 1 条（5/40）：确认错误。12.5% 是计数胜率，2.5% 是 $ 毛利占比，被当作胜率使用。P4 分母 40 是 $ 加权 Top-40 样本，不能用于年化。
- 第 2 条（RH 盈亏平衡）：39–44% 是 F/净额的算术结果，但未写基数与 gas 假设。59% 算术无误（1.5×16.8/42.9），问题是未标注"1.5× 且取上端"。
- 第 3 条（报价误差）：口径问题成立。10 bps 是相对误差，$ 误差上界 = 10 bps × 名义额。现有 R-046 输出没有逐笔名义额与误差字段，ART 内无法重算。

## 第 1 条：5/40 被写成 2.5%
① 出现位置（把 2.5% 当作胜率使用）
- ops/c2/gen/REPORT-G5-S1-VIABILITY.md:69,77,83,86,87,95–110,113,118–120,133
- ops/c2/gen/INBOX.md:270,275,278,290；ops/c2/gen/TASKS.md:163,164,166,167,185
- ops/c2/gen/HANDOFF_20261012T2245Z.md:14；ops/c2/gen/HANDOFF_20261013T0515Z.md:24；ops/c2/gen/S1-LIVE-USER-AUTH-DRAFT.md:24
- ops/STATUS_BOARD_C2_GEN_CN.md:33；docs/onchain-research/HANDOFF_20261013_AM_CN.md:32,48
- ops/c2/gen/quietecon/REPORT-agy_CN.md:5（三种口径混用）；ops/c2/gen/REPORT-C112-G3B-P4.md:18（把 5/40 与 2.5% 并列）
- 已正确标注（对照）：ops/c2/gen/p4/REPORT_CN.md:8；ops/c2/gen/REPORT-C112-G3B-P4.md:9；ops/c2/gen/TASKS.md:104；docs/onchain-research/ADVISOR_DIRECTIVE_20261014_CN.md:39,139

② 原文摘录
> ops/c2/gen/REPORT-G5-S1-VIABILITY.md:86：「胜率 2.5–30% 为外推（2.5% 来自 P4 前 40 大额事件）」

③ 正确口径
- 原始出处 ops/c2/gen/p4/summary.json：:5 `win_count`=5；:9 `win_share_pct`=12.5（按笔数）；:6 `win_gross_share_pct`=2.5（按 $：581.93/23314.3=2.496%，见 :4、:7）。
- 正确写法：计数胜率 5/40=12.5%；$ 毛利占比 2.5%（不是胜率）。P4 是模型"估计可赢"（:3 `estimated_win_share`），不是实测，G5 写的"P4 实测"不成立。
- P4b 同样混用：计数 265/462=57.4%（ops/c2/gen/p4b/summary.json:11），$ 占比 14.9%（:12）；quietecon 的"悲观 14.9%"是 $ 占比。
- 年化应为 E[年净]=Σᵢ pᵢ·πᵢ − Σ 尝试成本，pᵢ 为总体每笔概率。Top-40 计数比不能直接乘全年笔数。

④ 分母
- 找回（P4 内部）：分母 = 40。出处 ops/c2/gen/p4/summary.json:2 `could_send_records_count`=40；:59 `total_events_sampled`=40；:51 `sampling_rule`="10/08 波 Top 40 清算，按毛利 USD 加权"。即 40 条本可发送的签名记录（broadcast=false，未发送）。是否按仓位或独立机会去重：UNKNOWN（summary 未记）。
- 不能用于年化：40 是 $ 排序截取的非随机样本。G5 年表的基数（全集 24,309 笔，REPORT-G5-S1-VIABILITY.md:5；可竞争期望笔数 2,799/5,739/6,358，:71–73）与此不是同一总体。
- **结论：分母未找回（对年化总体而言），所有引用该胜率的年收益停止引用。** 包括 S1 +$6.0k/年（G5:133、STATUS_BOARD:33、HANDOFF_20261013_AM:32）、12 格年净表（G5:69–73）、"2.5% 档年净 >0"授权条件（INBOX:275）。须由一级与用户重新裁定，本文不替代裁决。

## 第 2 条：RH 盈亏平衡 39–44% 与 59%
① 出现位置
- 59%：docs/onchain-research/ADVISOR_REPLY_20261014_NODE_R2_CN.md:26（原出处）；ADVISOR_DIRECTIVE_20261014_CN.md:23,140（更正条目）
- 39–44%、40%、30%：ADVISOR_DIRECTIVE_20261014_CN.md:23；ADVISOR_REPLY_20261014_NODE_CN.md:8（"≥40%（严格）或 ≥30%（稳健）"）、:25、:63；ops/c2/liq/INBOX.md:394（1.5×$16.8 判定式）；ops/c2/liq/specs/C036-BURST-HISTORY.md:28（q=5/10/25%）
- 基数来源：docs/onchain-research/ADVISOR_CONSULT_20261014_NODE_CN.md:6；RH_RESEARCH_HISTORY_20261013_CN.md:54；ops/c2/liq/REPORT-R046-FINAL-20261013.md:6,17；ops/c2/liq/REPORT-R046-FINAL-DRAFT.md:7,26

② 原文摘录
> ADVISOR_REPLY_20261014_NODE_R2_CN.md:26：「即便两腿可执行 = 全额 $42.9，r 也要 ≥ 59%」

③ 正确口径与公式（算术推导）
- 符号：G = 严格加权毛额 $43.4/天（R046-FINAL-DRAFT:7）；g = 回滚 gas $0.5–5.1；N = G−g = $38.3–42.9（RH_RESEARCH_HISTORY:54）；F = 节点 $16.8，计实盘机 $0.81 后为 $17.6（R046-FINAL-DRAFT:26；R046-FINAL-20261013:15）。
- 平衡点 A（gas 随捕获率 r 等比缩放，即原 39–44% 的隐含假设）：r* = F/N。F=16.8 → 39.2%–43.9%；F=17.6 → 41.0%–46.0%。
- 平衡点 B（gas 不随 r 变，更保守）：r* = (F+g)/G。F=16.8 → 39.9%–50.5%；F=17.6 → 41.7%–52.3%。原文 39–44% 只在 A 下成立，文档应二选一并写明。
- 59% = 1.5×16.8/42.9 = 58.7%，即取 N 上端；取下端 38.3 为 65.8%；B 口径下 1.5× 为 59.2%–69.8%。算术无误，问题是未标注"1.5×"与"取上端"，应写作"标注缺失"，不是"算错"。
- 稳健口径（N=52.5–57.1）平衡点 A 为 29.4%–32.0%，即"≥30%（稳健）"的来源；"≥40%（严格）"是 A 的取整，两处都未写基数。
- 基数局限：G 来自 3 天合并 4.249 h 盘中样本加周末速率加权（REPORT-C014-ACCEPT-C2.md:5 公式），是外推，不是全天实测。以上所有比例都以此为前提。

## 第 3 条：报价误差 10 bps 与单笔利润 $0.0063
① 出现位置
- ADVISOR_DIRECTIVE_20261014_CN.md:39（"10 bps 报价误差 vs $0.0063 利润"）、:141（修正要求）
- ADVISOR_REPLY_20261014_NODE_R2_CN.md:25；RH_RESEARCH_HISTORY_20261013_CN.md:18（同一中位数）、:54（"严格 = 误差 ≤10 bps"）
- ops/c2/liq/REPORT-R046-FINAL-DRAFT.md:16（表头"严格（c 态、误差 ≤10 bps）"）、:27（$0.0063 原始出处）
- ops/c2/liq/REPORT-C014-ACCEPT-C2.md:3,6,12；REPORT-C015-ACCEPT-C2.md:4,6
- ops/c2/liq/specs/C014-MIDTIER-R2.md:12；C015-DRIFT.md:3,9,10；C018-DYNFEE-HOOKS.md:18–19；C017-1012-RERUN.md:11

② 原文摘录
> REPORT-R046-FINAL-DRAFT.md:16：「严格（c 态、误差 ≤10 bps）」（这是相对误差闸门，没有 $ 利润判定）

③ 正确口径（算术推导）
- $ 误差上界：Eᵢ = 10 bps × Nᵢ = 0.001 × Nᵢ，Nᵢ 为该机会的腿名义额（USD）。安全利润 Sᵢ = πᵢ − Eᵢ，πᵢ 为 c 态净利（已扣 gas）。Sᵢ ≤ 0 的机会不计入"可达"。
- 临界名义额 N* = π/0.001 = 1000·π。π=$0.0063 → N*=$6.30；正利润中位 $1.31（见⑤）→ N*=$1,310。即名义额超过 $6.3 的 $0.0063 机会，若误差取满 10 bps，安全利润为负。
- 两类误差必须分开：引擎 c 态误差（REPORT-C015-ACCEPT-C2.md:4，DRIFT 123 笔为 ≤0.0099 bps）与 c→对手成交之间的状态漂移（>10 bps 的主体）。前者用实测值，后者用漂移上界。不能用同一个 10 bps 同时当"误差"和"闸门"。
- "严格"口径只判相对误差 ≤10 bps，不判 πᵢ > Eᵢ。其中是否含 Sᵢ≤0 的机会：UNKNOWN（需逐笔 replay 表）。

⑤ 字段清单与可行性
- 有：逐机会利润 profit_usd，以及 tx_hash、k、pools。来源 out/r046_analysis/opponent_full/arbs.csv（表头见首行；3,092 行；USD 有值 1,489；正利润 1,459，中位 $1.31；<$0.02 共 362）。注意这是对手实得利润，不是 c 态 πᵢ。opponent_full/summary.json:23 写 `is_fake_probe: true`，provenance UNKNOWN，引用前需核实。
- 无：逐机会名义额 USD（arbs.csv 无；tools/r046_analyze.py:486 只在内存中算 principal_usd，:527 落盘字段不含）。逐机会误差 bps 与误差上界字段（ART 内 out/、tools/r046_*、ops/c2/liq 的 CSV/JSON 无 err_bps / error_bps / ERROR_GT_10BPS 逐笔记录）。
- 1,067 / $0.0063 / 790 个 <$0.02 在 ART 内不可复现（arbs.csv 全量中位为 $1.31，未限定工作日窗口），来源 UNKNOWN。逐笔误差的真实载体是 C014 回放输出：ops/c2/liq/specs/C014-MIDTIER-R2.md:12 指定为 out/midtier/replay.csv，位于 wt-c2liq-midtier，在 ART 之外，本次未读。
- 可行性：不能在 ART 内重算 Sᵢ。所需六列：tx_hash；πᵢ（c 态，USD）；每腿名义额 Nᵢ（USD）；每腿 err_bps（c 态引擎）；drift_bps（c→成交）；漂移归因类（DRIFT/PATH/MATH_FEE 等，REPORT-C015-ACCEPT-C2.md:4）。有了这六列即可直接算 Sᵢ 并剔除 Sᵢ≤0。

## UNKNOWN 清单
- 5/40 的"独立机会 / 仓位 / 发送次数"是否去重：UNKNOWN（p4/summary.json 未记）。
- 1,067 个盈利机会、中位 $0.0063、790 个 <$0.02 的原始数据集与窗口：UNKNOWN。
- 逐笔 c 态误差与名义额：UNKNOWN（ART 外 replay.csv）。
- $43.4 严格毛额是否包含 $0.0063 级机会：UNKNOWN。
- 平衡点 B 中 gas 是否随 r 变：UNKNOWN（需要 r 与失败尝试数的关系）。

## §4 追加更正（2026-10-14T05:06Z，M1 溯源，见 M1_8MS_PROVENANCE_20261014_CN.md）
- "对手触发后约 8 ms 入队"**撤回**：唯一来源 mev-bot-artifacts/analysis/fleet_tactics_20261004/FLEET_TACTICS_CN.md:64，系按块级到达率 0.063 笔/ms 的泊松近似推断，无代码、不可复现；feed 只有块级时间，无法测 ms 级。
- 改用结构指标：0x62fc 成功 tx 约 60%（≥40/67）**紧邻**触发 tx（idx+1）、75% 在 +2 以内（同文 :63，n=69）——原文据此判断"只能来自封块前对触发 tx 的可见性"。0x139e7aaf：47% 落下一块 idx=1（:85，n=246）；"封块后 9–20 ms"仅为泊松反推量级（:152）。38% / 47% 是全车队利润加权的同块 / 下一块占比（:58），不可与单一对手的 ms 数混用。
- "排序器在 AWS Ohio、长连接 2 ms"成立（研究史 §3）；一级 10/14 早上"离排序器远、可换区域"的说法作废。
