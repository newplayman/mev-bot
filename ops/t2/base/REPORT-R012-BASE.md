[DONE] R-012 BASE
Base 同币 R010 样本呈 TPDA 竞争饱和迹象；按一级裁决停止深挖，但总体饱和证据不足。
30 笔有前态事件的固定 lot 毛保本余量中位数 41 秒、P90 51 秒；只是毛价曲线条件阈值，不是扣费或余额可达的真实 BE。
单个历史 cap 点显示原 lot 早两块不足；样本共 31 事件、scope 仅区块 52011773–52335760，无 30 天覆盖，不能证明普遍 ≤1 块成交或净利≈gas。
本次只离线复用 R010 curve、单 receipt 与单 cap 证据；无新增网络读取。细节见下文及外置原始数据路径。

## 证据范围与解释

外置 `same_asset_weth_curve_r010.json`：pair `0xf472bbd523fd0ee07f1350748be2a2cdec3e4f0f`，WETH/WETH；31 sampled events、30 有前序状态且曲线匹配，31 unique tx。30/30 固定 amountOut lot 的协议毛 margin 为正；gross WETH 中位数 4,765,489,330,505 wei，P90 5,874,865,127,835 wei。`conditional_fixed_lot_break_even_residual_seconds` 为 n=30、median=41s、P90=51s、范围13–54s。该量以成交时 lot / 估值固定的数学阈值倒推；没有证明该 lot 在更早时刻仍可由 source 提供，也没有覆盖当时 V3 quote、执行到达、或手续费。

唯一既有 Base cap probe：交易 `0x45b4c65066722b0ff550cc4764aa205f072ce2116479fa619f77c1e656171b6e`，fill block 52324970；仅检查前两块 block 52324968。该时点 `maxAmountOut=2,474,260,715,421,052 wei WETH`，低于 fill lot `2,474,375,242,226,861 wei` 114,526,805,809 wei；所以该原 lot 早两块不能由观测 cap 支持。较小 lot 与同块曲线条件比较，不等于真实报价或能成交证明。单 receipt 的已知费用也不能覆盖整组 30 笔。

范围仅是 31 个事件，区块 52011773–52335760（不到完整 30 天），不含连续全量覆盖证据。故结论按一级指示止于“饱和迹象”，不能判定普遍饱和、整体证伪或已知竞争者净利润接近 gas，也不能把条件毛价余量等同可达利润。

离线原始材料：`/Volumes/My Passport/Local-Migrations/base-research-data/T-003b/same_asset_weth_curve_r010.json`、`same_asset_latest_receipt_r010.json`、`source-availability-base-r010/`；cap probe 在 `source-availability-base-r010/raw_public.jsonl` 与相邻 header/meta。没有重拉数据或新增请求。
