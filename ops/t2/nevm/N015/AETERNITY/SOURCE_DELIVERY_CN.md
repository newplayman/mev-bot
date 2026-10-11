# N015-AETERNITY 链上研究交付报告

### 1. 冻结窗口与执行模型
- **主网隔离标识**: `network_id = "ae_mainnet"`, `genesis_hash = kh_pbtwgLrNu23k9PA6XCZnUbtsvEFeQGgavY4FS2do3QP8kcp2z`（严防测试网）。
- **执行模型**: Key-Block (PoW 挖矿产块) + Micro-Block (交易打包确认)。Key-Block 本身不直接包含完整交易，不能简单做平坦 100% 统计。
- **冻结观测窗口**: Key-Block 1365261 至 1365274（共 14 代 Generation，跨度 62.59 分钟，UTC: 2026-10-10T22:46:39Z 至 2026-10-10T23:49:15Z）。

### 2. 事务统计与 DEX 调用分析
- **全量交易数**: 6699 笔事务，其中合约调用 `ContractCallTx` 6258 笔，普通转账 `SpendTx` 438 笔，代付交易 `PayingForTx` 3 笔。
- **调用函数分布**: `transfer` 6208 笔（均为 AEX9 代币 RPT `ct_2U1usf3A8ZNUcZLkZe5rEoBTxk7eJvk9fcbRDNqmRiwXCHAYN`），`mint` 33 笔，游戏/业务调用 17 笔。
- **DEX 兑换判定**: 观测到 DEX 实际兑换笔数 = 0。AEX9 transfer 字样仅为普通代币转账，不构成 DEX 池成交。严格环路套利样本数 $n = 0$。

### 3. 判据退化与结论说明
- **判据退化声明**: 由于窗口内 DEX 兑换样本数为 0，套利循环判据触发退化（`DEGENERATE`）。空检测不推导全网为 0，严格直接套利次数标记为 `UNKNOWN`，日化可达净利标记为 `UNKNOWN`。
- **合成对照验证**:
  - 正向对照（两池闭环、净正利、dust=0）：`PASS`
  - 负向对照 1（单池兑换，非环路）：`REJECTED_PASS`
  - 负向对照 2（两池负利）：`REJECTED_PASS`
  - 负向对照 3（中间资产未归零）：`REJECTED_PASS`

### 4. 真实样本与浏览器校验
1. `th_2St5LDgL9GP7JsgXXLFCimaD8oA99QmEVgqsuNkn7pdQPkj6R6`: Height 1365261, `ContractCallTx` (transfer RPT)
2. `th_bi4YN5TfCGADwnzcp9YGKgeHGqZTFvknVj1cXKk5JTa76bqUY`: Height 1365261, `SpendTx` (转账 20000 aetto)
3. `th_c9E8pYckToro2HcHr2JmyPRuKRGfyLQJLCguhxuBHpFyUSN9b`: Height 1365269, `PayingForTx` (元交易代付)
浏览器链接: `https://aescan.io/transactions/<tx_hash>`

### 5. 建议归类
- **分类建议**: 待一级裁决（研究建议待命）。
