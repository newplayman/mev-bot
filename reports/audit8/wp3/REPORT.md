# WP3: 真实采集流至 Rust 精确状态引擎重放 (READONLY_CAPTURE) 评估报告

- **Chain ID**: `4663`
- **运行配置 Profile**: `READONLY_CAPTURE`
- **证据级别**: `Q_ACCURATE_REPLAY`
- **处理已封存段数**: `4 段` (全部通过 SHA256 校验和零篡改核验)
- **已解码 Uniswap V3 Swap 事件**: `3325 笔`
- **跟踪核心活跃池**:
  - `0x52e65b17fb6e5ba00ed806f37afcd2daa50271ca` (Uniswap V3 WETH/USDG 0.01%)
  - `0x69bfaf19c9f377bb306a89aed9f6b07e2c1a8d9a` (Uniswap V3 WETH/USDG 0.05%)
  - `0xd4eb21209c4d6093f80b5b84f5c45cc093ea14a3` (Uniswap V3 USDG/NVDA 0.05%)

## 1. Q0 级中间价错位分布 (Midprice Dislocation Distribution, 单位: bps)

按事件因果序 `(blockNumber, transactionIndex, logIndex)` 实时更新 Uniswap V3 状态机后，对 WETH/USDG 双费率池的中间价错位分布统计：

- **有效评估样本数 n**: `3325` (远超 n≥10 非退化门槛)
- **退化标记 (is_degenerate)**: `false`
- **最小错位 (Min)**: `0.0 bps`
- **10% 分位数 (P10)**: `0.0 bps`
- **中位数 (P50)**: **`1.0 bps`**
- **90% 分位数 (P90)**: `2.0 bps`

> **观察结论**: WETH/USDG 双池中间价错位中位数仅为 **1 bps (0.01%)**，90% 分位在 **2 bps (0.02%)**。在扣除 0.01% + 0.05% = 0.06% (6 bps) 双边基础手续费及 L2 gas 之后，空间微薄，与在位者微利竞争现实完全一致。

## 2. Q 级固定规模网格闭环精确报价 (Fixed Size Grid Quotes)

使用 `UniswapV3Pool::quote` 整数级高精度遍历 Tick 档位，跨网格规模：`[25, 50, 100, 200, 300, 500, 1000] USDG`：

- **总评估报价样本数**: `23275 次`
- **越出已加载 Tick 范围数 (STATE_RANGE_INCOMPLETE)**: `0`
- **Gas 成本情景标记**: `COST_UNKNOWN` (严格合规，绝不假定为 0)

## 3. 验收标准达成情况
1. `ats replay --profile READONLY_CAPTURE` 成功编译并在真实验收数据库与封存段上运行；
2. 段内 `eth_getLogs` 原文解码为 Swap，驱动 `models.rs` 的 `UniswapV3Pool` 纯整数状态机；
3. Q0 与 Q 两层结果均导出持久证据并在 Dashboard/Store 中落地；
4. `tools/m1_quote_pipeline.py` 已打上 RETIRED 历史退役标志。
