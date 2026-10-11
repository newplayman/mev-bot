# N016 首批候选成交量排序（T074）
来源：DefiLlama /overview/dexs；UTC原始响应及每链交叉核验见RANK_AUDIT.json。
口径：近30天total30d÷30；未把单日量当日均。表为N015首批候选筛选，非所有未知新链排名。
全局响应SHA `d3325fb11c503c26597d807c0052851b70401addcb7a1993f9a2a6a31e4397ce`；数据存外置盘nevm/n016/ranking。
| 顺序 | 链/范围 | 日均DEX USD | ≥5M | 冻结原生raw/安排 |
|---|---|---:|---|---|
| 1 | NEAR | 192,354,688.13 | 是 | 有tx+receipt；入选 |
| 2 | HyperCore现货 | 148,410,410.27 | 是 | 仅盘口快照，缺native fills；暂不派 |
| 3 | Tron | 63,856,419.97 | 是 | 有tx/receipt；入选 |
| 4 | Injective | 12,096,822.31 | 是 | 有tx/events；入选 |
| 5 | Aptos | 6,112,288.53 | 是 | 有raw；排在三条之后 |
| 6 | TON | 4,742,668.57 | 否 | 低于门槛，不重派 |
| 7 | Osmosis | 962,787.17 | 否 | 低于门槛，不重派 |
Hyperliquid L1总日均316,981,790.95混合EVM/现货；只取Spot Orderbook原始adapter，排除Interface重复量。
overview逐协议分链合计与全局total30d不一致，故未用其全类别加总作最终排名；其余首批用chain API总量。
既有六链已有一级裁决的经济研究不重开；当前长尾仅跑完即止，所有后续链先满足门槛。
入选NEAR/Tron/Injective只离线使用冻结raw；未知覆盖/价格/owner保持UNKNOWN，不能伪造闭环。
