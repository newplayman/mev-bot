[DONE] T-010：PT/RLP 代表仓清算 eth_call 均返回 64 字节；RLP 变现路径未知。
PT 代表仓 seized `8.2343584847 PT`、repaid `8.025886 USDC`；同量 USR 的单个 V3 fee 500 quote 为 `0.655145 USDC`，减偿还、未扣gas差额 `−7.370741 USDC`（非精确美元）。
RLP 代表仓 seized `14,632.2231195 RLP`、repaid `18,046.668096 USDC`；同链解包与售出未知。
离线源内筛选得到 8 个 PT/RLP 候选市场（T008 78市场 ∪ T009 37市场）；以 symbol/name 启发式分类，不代表 Base 全市场清单。
PT 仅一个代表规模、一个 fee tier；PT/RLP 日均净利均 unknown（不是0），L2+L1 gas 未知。

| 代表仓 | 历史事件 / 当前不健康仓 | Morpho 返回 | 出口结论 |
|---|---|---|---|
| PT-USR-25SEP2025 / USDC | 90d/30d `2/0`，2 API清算地址，delay n=0；20仓 | `8,234,358,484,719,378,740` PT / `8,025,886` USDC | V3 fee 500 同量 USR 报 `655,145` USDC raw；减偿还、未扣gas `−7,370,741` USDC raw |
| RLP / USDC | 90d/30d `1/0`，1 API清算地址，delay n=0；8仓 | `14,632,223,119,521,781,043,027` RLP / `18,046,668,096` USDC | 同链赎回/售出 unknown |

清单：[`market_inventory.json`](</Volumes/My Passport/Local-Migrations/base-research-data/T-010/R019/market_inventory.json>)，8行；SHA-256 `a4c10ac0340ac8f5b4e807d49f0df24ac920fb75091b4c55f47f9b7b58373b0e`。包含完整 marketId、资产地址、历史计数、当前仓数、delay n 和 T008/T009 来源 hash；明确来源范围与符号分类假设。
用量冻结：[`rpc_usage_freeze.json`](</Volumes/My Passport/Local-Migrations/base-research-data/T-010/R019/rpc_usage_freeze.json>)，SHA-256 `1fd672dd49a512d1b3026b85a5bbb5000df7b9587e5e71c3f6ffcd37c32eca8f`；资源用量96 physical begin（90success/6error/0pending），含错目标16，不因样本作废扣额度；正确目标阶段80仅为研究子集。服务商全部用量public32/publicnode37/developer23/tenderly4，Alchemy0。冻结文件把错误样本排除用量的字段口径有误，资源台账已纠正为96。
