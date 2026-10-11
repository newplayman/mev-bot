# N-G2 NAVI 清算经济性（high：只读升级研究）

结论为负是可接受结果。本轮数据结论为 `DATA_INCOMPLETE`，不能将未知币种的 24 条 event leg 当作 0，也不能作全窗正/负收益裁决。

冻结窗 `[2026-09-11T09:42:25Z,2026-10-11T09:42:25Z)`；复用 N-F raw：2,242 events、2,236 unique tx、53 event.sender。逐笔 CSV 按 event；交易 CSV 按 unique tx 聚合 gas；日 CSV 为锚定窗口起点的连续 30 个 24h 窗，事件合计 2,242、1 个零事件窗。

NAVI Move `LiquidationEvent` 无独立 reward 字段。按源码字段口径计算 proxy：executor collateral=`collateral_amount−treasury`；价值差=`executor collateral USD−debt_amount USD`，分别按 coinType decimals 与历史 USD 价格折算。此数不是实际 swap PnL，也未证明等同于历史每版 liquidation bonus。

当前上游参考：[`lending.move`](https://github.com/naviprotocol/navi-smart-contracts/blob/main/lending_core/sources/lending.move)、[`logic.move`](https://github.com/naviprotocol/navi-smart-contracts/blob/main/lending_core/sources/logic.move)、[`oracle.move`](https://github.com/naviprotocol/navi-smart-contracts/blob/main/oracle/sources/oracle.move)；不能据此证明冻结窗每个 package 世代的配置参数相同。

当前 NAVI SDK/config 映射 asset IDs 0–31；0–31 的 coinMetadata decimals 查询成功。仍有 24/2,242 event legs 使用无映射 ID 32–34。对这 24 个交易补查 `balanceChangesJson` 后，sender 侧只有 SUI 净变动，不能从它反推清算币种；逐笔仍 UNKNOWN，列表见 `navi_unknown_asset_reconciliation.json`。

可计价事件 2,218/2,242（98.93%）；这些事件价值差的部分和为 `$121,099.38`，不是完整毛奖励总额。历史 DefiLlama 响应为窗口锚点每日 +12h（约 21:42Z）mark；已记录实际返回时间戳。2,203 个 daily-fallback event side 报价与事件时间差中位 26,607 秒、最大 78,452 秒；预登记的 40 tx 样本中 39 个 event row 两币均取 exact-time sample mark，报价差中位 21.53 秒、最大 6,920.65 秒。

全窗总额、30 日逐日完整 gross、日中位、峰值日期及峰/中位倍数均 UNKNOWN；日 CSV 对未计价事件逐日保留数量与 partial subtotal。已计价部分的差值分桶（金额可能为负，top1 是该桶 event 占比）：`<$1` 2,137 笔 / `−$25,374.93` / 39 人 / top1 57.56%；`$1–10` 27 / `$71.37` / 11 / 25.93%；`$10–100` 12 / `$433.97` / 7 / 33.33%；`≥$100` 42 / `$145,968.97` / 15 / 33.33%。分桶覆盖仅 2,218 笔。

unique tx gas 覆盖 2,236/2,236；USD gas 也为 2,236/2,236。按 Sui `computationCost + storageCost − storageRebate`，gas owner 与 event actor 全窗 0 笔不同；non-refundable storage fee 未重复扣。Gas SUI min/median/max 为 `−0.002402888 / 0.006146514 / 766.505787248`；每 tx 仅计一次。负 gas 为该 schema 净额，未钳为 0。

40 个预登记 tx（20 个最高 raw collateral_amount + 20 个时间等距样本，raw 跨币不可比）中，21 笔含明确 `oracle_pro` Move call，24 笔含函数名带 `flash` 的调用；不外推总体。PTB inputs/calls 与 sender balance changes 见 `navi_sample_evidence.json`；flash borrow/repay 数额、费用及无 flash 的现金本金需求仍 UNKNOWN。

历史首次可清算 checkpoint / 延迟 UNKNOWN；未重建账户抵押阈值和首次触发价格。失败交易 gas、flash fee、DEX 滑点/手续费、设施成本 UNKNOWN。Trim 按 unique tx 的 actor-borne known net 排序去除最大 3 笔；缺失 event gross 的交易仍使 trimmed daily net UNKNOWN，因此 5% 与 10% share 均无法与 `$50/day` 比较，差额/所需倍数不可折算。

机器结果：[`RESULT.json`](../../../../ops/t2/nevm/NG2/RESULT.json)、[`逐笔 CSV`](../../../../ops/t2/nevm/NG2/navi_liquidations.csv)、[`交易 CSV`](../../../../ops/t2/nevm/NG2/navi_transactions.csv)、[`每日 CSV`](../../../../ops/t2/nevm/NG2/navi_daily.csv)、[`样本证据`](../../../../ops/t2/nevm/NG2/navi_sample_evidence.json)。离线复算：`python3 tools/onchain_research/ng2_high_analyze.py`；测试：`python3 -m unittest tools.onchain_research.test_ng2_high_analyze tools.onchain_research.test_ng2_navi_analyze -v`（8 passed）。

High raw 在外置目录 `/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/ng2/20261011T101816Z/high/`；336 requests（Sui GraphQL 234、免费历史价格/官方 GitHub 102），raw 约 5.1 MB，无 HTTP 失败/429；seq 1 有一条 HTTP 200 但 GraphQL backing-store 错误，保留在 ledger。manifest SHA256：`c920e7ef07150b6a8de085353592e33d8af0f105918dc2cf7069a45cfd8e64e2`。首轮来源 commit `327403e2d27a5b0983619a6c29a090a57a9adddc`；N-F 原始输入未改。
