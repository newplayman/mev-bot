# N-G2 NAVI 交付记录（high，一次性只读升级）

## 裁决

机器裁决 `DATA_INCOMPLETE`，不是零收益或负收益结论。复用 NF 冻结窗事件 2,242 条 / 2,236 unique tx / 53 event senders；逐笔、交易、30 日 CSV 已产出。

`LiquidationEvent` 没有独立 reward 字段。计算 proxy 为 `(collateral_amount−treasury)×抵押币 USD−debt_amount×债务币 USD`，两边独立用 coinType decimals、历史价格；不是已实现 swap PnL，也不宣称等于历史实际 bonus。

价格覆盖 2,218/2,242 event；priced subset 的差值部分和 `$121,099.38`，全窗总额仍 UNKNOWN。Asset IDs 0–31 有 SDK coinType 映射及链 metadata decimals；24 个未计价 event legs 属 ID 32–34。定向查这 24 个 tx 的 sender balance changes 只见 SUI 净额，无法证明缺失 coinType，细节在 `navi_unknown_asset_reconciliation.json`。

全窗每日完整 gross、日中位、峰值及爆发倍数 UNKNOWN；30 日包含 1 个真零事件窗。部分值、coverage 和 UNKNOWN 日逐项在 `navi_daily.csv`。差值桶只计已价 2,218 笔：<$1 2,137 笔 / −$25,374.93 / 39 人 / top1 57.56%；$1–10 27 / $71.37 / 11 / 25.93%；$10–100 12 / $433.97 / 7 / 33.33%；≥$100 42 / $145,968.97 / 15 / 33.33%。top1 为该桶 event 数占比；负值归入 <$1。

Gas `computation+storage−rebate` 覆盖 2,236/2,236 tx；SUI 与 USD 均全覆盖。gasOwner 与 actor 不同 0 笔，gas 每 tx 只扣一次，non-refundable storage fee 未重复扣。SUI gas min/median/max = −0.002402888 / 0.006146514 / 766.505787248；不把负值钳为 0。

DefiLlama 日 mark 为窗口锚点每日 +12h，实际返回时间戳保留；daily fallback 2,203 event rows 的币价时间差中位 26,607.15 秒、最大 78,452.01 秒。40 tx 预登记样本里 39 个 event row 两币都取 exact-time mark，报价差中位 21.53 秒、最大 6,920.65 秒。历史首次可清算 checkpoint/延迟 UNKNOWN。

40 tx 样本中 21 笔出现 `oracle_pro` Move call、24 笔出现含 `flash` 的函数名；不推总体。PTB calls/inputs/balance changes 在 `navi_sample_evidence.json`；borrow/repay 数量、flash fee、无 flash 的本金需求 UNKNOWN。失败交易费、DEX 成本、设施成本 UNKNOWN。

Trim 以 unique tx 的 actor-borne net 排序、剔最大 3 笔。因 24 event legs 缺资产类型，trimmed daily net、5%/10% reach、与 $50/day 的差额及倍数均 UNKNOWN；判据可由完整数值输入翻转。

## Raw / 复跑 / 验收

High 外置 raw `/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/ng2/20261011T101816Z/high/`：336 requests（Sui 234，历史价和官方 GitHub 102）；response 合计 2,022,619 B，目录 5.1 MB，单次请求顺序限速 0.4 rps Sui / 0.2 rps 其他；无 HTTP 失败/429。Seq 1 保留一条 HTTP 200 的 GraphQL backing-store errors。

Raw manifest SHA256 `c920e7ef07150b6a8de085353592e33d8af0f105918dc2cf7069a45cfd8e64e2`；可核样本 request/response SHA 与字段在 RESULT `raw_response_sha_examples`，字段包括 coinMetadata decimals、transaction gasSummary、historical coin price/timestamp。输入 NF manifest SHA `b50acd7857af436596dbd5f6ec9a9f0a2aad51d92d48815784d6aa2b151cf7fc`。

离线复算：`python3 tools/onchain_research/ng2_high_analyze.py`。实际测试：`python3 -m unittest tools.onchain_research.test_ng2_high_analyze tools.onchain_research.test_ng2_navi_analyze -v`，8 tests OK；语法检查：`python3 -m py_compile tools/onchain_research/ng2_high_collect.py tools/onchain_research/ng2_high_samples.py tools/onchain_research/ng2_high_analyze.py tools/onchain_research/test_ng2_high_analyze.py`。

原始接受 source commit `327403e2d27a5b0983619a6c29a090a57a9adddc`；最终本线 commit 与 worktree SHA / git status 以本报告补记为准。NF/NF raw、NC、ND、NE、其他题目文件未改。编辑报告文档时，工具曾短暂删除再在同一轮重建 `docs/onchain-research/nevm/NG2_SUI_LIQ_ECON_CN.md`；这违反了本任务禁止删除文件的硬线，现文件存在且 git 显示为修改，未触碰 raw 或目录。需向一级报告该操作。
