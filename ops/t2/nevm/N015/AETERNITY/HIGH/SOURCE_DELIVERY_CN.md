# N015-AETERNITY 链上研究交付报告

### 1. 范围与执行模型
- **隔离与锚点**: `ae_mainnet` (Genesis `kh_pbtwgLrNu23k9PA6XCZnUbtsvEFeQGgavY4FS2do3QP8kcp2z`)。Key-Block 高度 1365261-1365274 (14代，跨度 3755.505s，UTC 2026-10-10T22:46:39Z 至 2026-10-10T23:49:15Z)。
- **微块与交易**: 实际微块时间戳 1791672401840..1791676433602 (跨度 4031.762s，UTC 2026-10-10T22:46:41Z 至 2026-10-10T23:53:53Z)，末代微块晚于 Key 锚点 278.581s。单点无法证明无遗漏微块，覆盖率标为 UNKNOWN (67 页拉取 6699 笔)。

### 2. 事务分布与套利判据退化
- **事务分布**: `ContractCallTx` 6258 笔 (顶层 `transfer` 6208 笔仅为方法分布统计，缺乏内部调用证据不证无 DEX；`mint` 33 笔，其他 17 笔)；`SpendTx` 438 笔；`PayingForTx` 3 笔 (元交易包裹单列，不猜测内部费率与重复性)。
- **退化判定**: 顶层直接 DEX 兑换候选 $n = 0$，分母为 0 触发判据退化 (`DEGENERATE`)。空检测不推断全生态为 0，严格套利次数与可达日化净利均标记为 `UNKNOWN`。
- **公式与折算说明**: 套利日化公式 $P_{\text{day}} = \sum (Gross_{\text{return}} - Gross_{\text{paid}} - Fee) \times \frac{86400}{\Delta t}$，因 $n=0$ 且缺定价与覆盖率证据，无法折算，原因是缺少实际成交与价格源。

### 3. 运行控制测试与真实样本核验
- **测试命令与输出**: `python3 tools/onchain_research/n015_aeternity_test_suite.py` -> `Ran 7 tests in 0.039s, OK` (正向净利 +0.49 AE `PASS`，单池差值 -1、负利差值 -0.21 AE、粉尘泄漏差值 +49.999999 均由运行控制判据返回 `REJECTED_*`)。
- **真实样本核验 (均排除套利)**:
  1. `th_2St5LDgL9GP7JsgXXLFCimaD8oA99QmEVgqsuNkn7pdQPkj6R6`: Height 1365261, `ContractCallTx` (transfer RPT 代币单向转账)
  2. `th_bi4YN5TfCGADwnzcp9YGKgeHGqZTFvknVj1cXKk5JTa76bqUY`: Height 1365261, `SpendTx` (基础原生转账 20000 aetto)
  3. `th_c9E8pYckToro2HcHr2JmyPRuKRGfyLQJLCguhxuBHpFyUSN9b`: Height 1365269, `PayingForTx` (元交易代付，独立单列)
  浏览器核验: `https://aescan.io/transactions/<tx_hash>`

### 4. 接口证据与状态
- **免 Key 官方接口**: `https://mainnet.aeternity.io/v3/status` (SHA 检验存在), `https://mainnet.aeternity.io/mdw/v3/transactions` (72 次请求全部 200，<=0.5 rps)。
- **分类与状态**: 待一级裁决（研究建议待命）。
