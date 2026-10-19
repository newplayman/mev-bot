# Base Morpho Blue 真实清算事件全量采集与召回基准报告

> **口径严正声明**：本报告采集的数据均为 Base 链上竞争者的真实成交事实，不属于我方收益；不评估我方可得收益，不包含任何交易执行或出价建议。缺失或未验证数据均严格标注为 `UNKNOWN`。

## 1. 核心参数与出处凭证

| 参数项 | 取值 | 出处依据文件 | 说明 |
|---|---|---|---|
| **目标链** | Base 主网 (`Chain ID: 8453`) | `tools/base_liq/sender/s1_config.live.json#L4` | 标准以太坊 L2 |
| **Morpho Blue 合约** | `0xBBBBBbbBBb9cC5e90e3b3Af64bdAF62C37EEFFCb` | `tools/base_liq/research/g4_s0_recall.py#L37`<br>`tools/base_liq/sender/s1_config.live.json#L12`<br>`tools/base_liq/sender/crash_gate.py#L19` | Morpho 核心借贷与清算单例合约 |
| **Liquidate 事件 Topic0** | `0xa4946ede45d0c6f06a0f5ce92c9ad3b4751452d2fe0e25010783bcab57a67e41` | `tools/base_liq/research/g4_s0_recall.py#L38` | `Liquidate(bytes32,address,address,uint256,uint256,uint256,uint256,uint256)` |
| **S0 监控市场清单** | 30 个 Approved 市场 | `tools/base_liq/research/fixtures/p7v3_approved_oracle_markets.json`<br>`tools/base_liq/research/test_p7v3_oracle_alignment.py#L21` | S0 影子与 S1 实盘策略准入白名单 |
| **全部市场数基数** | 241 个基准 (当前存量 364 个) | `tools/base_liq/research/g1_hf_evaluation.py#L622,L689-L693`<br>`tools/base_liq/research/dump_runtime_markets.py` | 全量 Base Morpho 借款市场宇宙 |

## 2. 覆盖区间与连续性证明 (Gapless Verification)

- **起始时间**: `2026-10-16T06:52:00Z`（UNIX 时间戳: `1792133520`）
- **二分法定位起始块**:
  - 前置邻接块: `#52672086`，时间戳 `1792133519` (`2026-10-16T06:51:59Z`，严格早于起始时间)
  - **起始采集块**: `#52672087`，时间戳 `1792133521` (`2026-10-16T06:52:01Z`，首个满足 `>= 06:52:00Z` 区块)
  - 起始块哈希: `0x67542a9b0eac8f690b136c3e3df90bd5507ad8569053a35efbede6efe5956a6b`
- **终止最新块**: `#52810123`
  - 最新块哈希: `0x93aef682897b119779bfc05a4b2b64a3350db60ced4fe43d9d5ccbcba11b6466`
  - 最新块时间: `2026-10-19T11:33:13+00:00`（UNIX 时间戳: `1792409593`）
- **区块跨度**: `138,037` 个连续区块（约合 3.19 天）
- **分段采集与零缺段证明**:
  - 分段请求数: `139` 段（标准步长 1,000 块，自适应重试）
  - 缺口检测 (Gapless Assertion): **零缺段 (PASS)**，所有分段满足 `seg[i+1].from_block == seg[i].to_block + 1`，首尾严格对齐 `[52672087, 52810123]`
  - 证据存档文件: [`coverage_segments.json`](file:///Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-rhinc-t1r-20261019/reports/rhinc_t1r_20261019/BASE_RECALL/coverage_segments.json)

## 3. 总体采集与关键指标

- **Liquidate 事件总笔数**: **`176`** 笔
- **涉及独立交易 (Tx) 数**: **`38`** 笔
- **涉及独立借款人 (Borrower) 数**: **`171`** 个
- **涉及独立清算调用方 (Caller) 数**: **`18`** 个
- **涉及独立交易发起方 (Tx.From) 数**: **`19`** 个
- **逐笔明细文件**: [`base_liquidations.jsonl`](file:///Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-rhinc-t1r-20261019/reports/rhinc_t1r_20261019/BASE_RECALL/base_liquidations.jsonl)

## 4. 分类统计与深度分析

### 4.1 按 Market ID 分组与注册表对照

| Market ID | 借贷资产对 | 市场分类 | 清算笔数 | 独立借款人 | 独立清算方 | 首次块号 | 最近块号 |
|---|---|---|---|---|---|---|---|
| `0xd4a903dc...196e4109` | USDC / cbXRP | ⚠️ 241市场内 (未纳入S0) | 115 | 115 | 7 | #52741703 | #52781521 |
| `0x73527ddd...a58875d8` | USDC / cbDOGE | ⚠️ 241市场内 (未纳入S0) | 28 | 28 | 4 | #52741885 | #52782048 |
| `0xd7520ad1...ab36e41d` | USDC / cbADA | ⚠️ 241市场内 (未纳入S0) | 14 | 14 | 2 | #52741778 | #52781716 |
| `0x0ca10126...5149bf0d` | USDC / cbETH | ✅ 我方 S0 注册表 (30市场) | 3 | 2 | 3 | #52677935 | #52680690 |
| `0xb3920b96...c1fa53c2` | USDC / stkWELL | ⚠️ 241市场内 (未纳入S0) | 3 | 1 | 2 | #52690856 | #52771136 |
| `0x9125d0fa...ad4583c3` | USDC / cbLTC | ⚠️ 241市场内 (未纳入S0) | 3 | 3 | 1 | #52781620 | #52782055 |
| `0xdaa04f68...bac453d7` | USDC / AERO | ⚠️ 241市场内 (未纳入S0) | 2 | 2 | 2 | #52772621 | #52781626 |
| `0xe458a501...94ce1327` | USDC / cbZEC | ⚠️ 241市场内 (未纳入S0) | 2 | 2 | 1 | #52774370 | #52781559 |
| `0x7dc02ff6...9675782b` | USDC / SOL | ⚠️ 241市场内 (未纳入S0) | 2 | 2 | 1 | #52781628 | #52781628 |
| `0xace0ea2f...aa2a393d` | USDC / MAMO | ⚠️ 241市场内 (未纳入S0) | 1 | 1 | 1 | #52729639 | #52729639 |
| `0x8793cf30...80ba1bda` | USDC / WETH | ✅ 我方 S0 注册表 (30市场) | 1 | 1 | 1 | #52781526 | #52781526 |
| `0xa84351c9...d1bc3c5b` | WETH / VVV | ⚠️ 241市场内 (未纳入S0) | 1 | 1 | 1 | #52781772 | #52781772 |
| `0x995caf62...e053c9fe` | jEUR / stUSD | ⚠️ 241市场内 (未纳入S0) | 1 | 1 | 1 | #52781901 | #52781901 |

- **注册表分布小计**:
  - **落在我方 S0 注册表 (30 监控市场)**: **`4`** 笔 (2.3%)
  - **落在 241 全量市场但不在 S0 注册表**: **`172`** 笔 (97.7%)
  - **其他未收录市场**: **`0`** 笔 (0.0%)

### 4.2 按日统计笔数 (UTC)

| UTC 日期 | 实际清算笔数 | 占比 | 涵盖时段说明 |
|---|---|---|---|
| `2026-10-16` | **5** | 2.8% | 自 06:52:00Z 起 |
| `2026-10-17` | **68** | 38.6% | 全天 24h |
| `2026-10-18` | **103** | 58.5% | 全天 24h |

### 4.3 清算方集中度 (Top 3 Concentration)

#### Caller（合约调用方）集中度
| 排名 | 清算合约/地址 (Caller) | 清算笔数 | 占比 |
|---|---|---|---|
| Top 1 | `0x8b61f5925f4515edb0b7b76c38036aaf9a818472` | 84 | 47.7% |
| Top 2 | `0x3ae5122d62e78dc14b98d8d30aca4faf9d1f1bba` | 32 | 18.2% |
| Top 3 | `0x5f7839483dd404a45c6d5d8ba462617228638c68` | 16 | 9.1% |
| Top 4 | `0xd12810b19b596347a3afac206d3ca65d08594b3f` | 9 | 5.1% |
| Top 5 | `0x67104ff25efa9863f5b9039e069f92e597d8b384` | 9 | 5.1% |
- **Caller 前 3 名合计占比**: **`75.0%`** (`132/176` 笔)

#### Tx.From（交易发起 EOA）集中度
| 排名 | 发起钱包 (Tx.From) | 清算笔数 | 占比 |
|---|---|---|---|
| Top 1 | `0xdcd7d20b14c9d6214418a93dead5f55c270bd6f1` | 66 | 37.5% |
| Top 2 | `0x92e83da3bda8bf72aa855fb587f626d1b2770190` | 30 | 17.0% |
| Top 3 | `0x0a23fb649a6c77e62d43989d002411da1e839eb0` | 16 | 9.1% |
| Top 4 | `0x01f973383af228622836a466227adc931ca463f6` | 16 | 9.1% |
| Top 5 | `0x82636b2377f83f8fa3dd808ba4d942642dcde0ef` | 9 | 5.1% |
- **Tx.From 前 3 名合计占比**: **`63.6%`** (`112/176` 笔)

### 4.4 区块内交易排位 (`tx_index`) 分布

| 指标 | 统计值 |
|---|---|
| **最小值 (Min)** | `1` |
| **10% 分位数 (P10)** | `37.5` |
| **25% 分位数 (P25)** | `227.2` |
| **中位数 (P50)** | `680.0` |
| **75% 分位数 (P75)** | `1190.0` |
| **90% 分位数 (P90)** | `1767.0` |
| **最大值 (Max)** | `1771` |
| **算术平均数 (Mean)** | `775.59` |

#### `tx_index` 区间频次
| 区间 | 交易笔数 | 占比 | 特征说明 |
|---|---|---|---|
| `tx_index = 0` | 0 | 0.0% | 块头首笔 (Top of Block / 首发抢跑) |
| `tx_index = 1` | 3 | 1.7% | 紧随 Oracle 更新后的首笔 (Backrun) |
| `tx_index ∈ [2, 5]` | 3 | 1.7% | 块前部位置 |
| `tx_index ∈ [6, 15]` | 12 | 6.8% | 块中部位置 |
| `tx_index ∈ [16, 50]` | 0 | 0.0% | 块中后部位置 |
| `tx_index > 50` | 158 | 89.8% | 尾部清算 (低频/无竞争市场) |

## 5. 清算方实付优先费统计 (Priority Fee Distribution)

> **计算原理**：实付优先费 rate = `max(0, effectiveGasPrice - baseFeePerGas)`，以 Gwei 为计价单位。这是公开链上事实，用于后续出价档位讨论，不做出价建议。

| 优先费统计量 (Priority Fee) | 费率 (Gwei) | 对应 Wei 数值 |
|---|---|---|
| **最小值 (Min)** | `0.001025` Gwei | `1,025,000 Wei` |
| **10% 分位数 (P10)** | `0.020760` Gwei | `20,760,000 Wei` |
| **25% 分位数 (P25)** | `0.035851` Gwei | `35,851,000 Wei` |
| **中位数 (P50)** | `0.074691` Gwei | `74,691,500 Wei` |
| **75% 分位数 (P75)** | `0.687237` Gwei | `687,237,000 Wei` |
| **90% 分位数 (P90)** | `3.000000` Gwei | `3,000,000,000 Wei` |
| **最大值 (Max)** | `9.986037` Gwei | `9,986,037,000 Wei` |
| **算术平均数 (Mean)** | `1.147239` Gwei | `1,147,238,607 Wei` |

## 6. 产出文件索引与审计日志

- **Markdown 综合报告**: [`REPORT_BASE_RECALL_CN.md`](file:///Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-rhinc-t1r-20261019/reports/rhinc_t1r_20261019/BASE_RECALL/REPORT_BASE_RECALL_CN.md)
- **清算全量明细 (JSONL)**: [`base_liquidations.jsonl`](file:///Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-rhinc-t1r-20261019/reports/rhinc_t1r_20261019/BASE_RECALL/base_liquidations.jsonl)
- **分段覆盖与缺口证明**: [`coverage_segments.json`](file:///Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-rhinc-t1r-20261019/reports/rhinc_t1r_20261019/BASE_RECALL/coverage_segments.json)
- **RPC 请求与响应审计日志**: [`rpc_log.jsonl`](file:///Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-rhinc-t1r-20261019/reports/rhinc_t1r_20261019/BASE_RECALL/rpc_log.jsonl)
- **S0 30 市场注册表导出**: [`s0_approved_markets_30.json`](file:///Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-rhinc-t1r-20261019/reports/rhinc_t1r_20261019/BASE_RECALL/s0_approved_markets_30.json)
- **全量 Base Morpho 借款市场**: [`morpho_base_active_markets.json`](file:///Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-rhinc-t1r-20261019/reports/rhinc_t1r_20261019/BASE_RECALL/morpho_base_active_markets.json)

---
**任务状态判定**: `DONE`
