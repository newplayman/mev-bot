# T008 离线双池并行候选路线原始日志覆盖与实际观测 SwapLeg 证据报告 (SPARSE PAIR LOG COVERAGE)

## 1. 核心架构与第一性原理

本报告针对全量 12,403 笔 Basis 交易中识别出的满足最小样本数（$n \ge 5$）、调用方集中（$\text{from} \le 5$）且全量共享池上下文极低（$\text{sharedpoolcontext} \le 10$）的 6 条双池并行候选路线（共 90 笔目标套利交易），独立流式扫描本地已存在的原始事件日志（`logs_*.jsonl.gz`）、交易收据（`native40_full.jsonl.gz`）与公共归因元数据（`attribution.json`），评估真实链上原始日志事件覆盖深度，建立逐笔交易的 SwapLeg 事实凭证。

### 核心审计原则与约束
1. **脚本零硬编码结论**：所有结论句子均由判据变量与数值动态装配。结论为负、覆盖有限或未知均属客观事实，绝不粉饰。
2. **禁止形容词替代计算**：所有偏离、差值与比较均附带绝对数值；无法折算处显式标注具体原因。
3. **退化判据自发现与报告**：分母接近零或某档 $n$ 过小时显式标记 `DEGENERATE`，排除出总裁决。
4. **精确日志去重与主键约束**：以 `(blockhash, txhash, logindex)` 作为绝对去重主键，检测收据日志与区块日志重叠及冲突 payload。
5. **协议 Emitter 严格类型化校验**：
   - **Uniswap V4 Swap**：Emitter 必须为单例管理器 PoolManager（`0x8366a39cc670b4001a1121b8f6a443a643e40951`），Topic0 为标准 keccak 哈希（`0x40e9cecb9f5f1f1c5b9c97dec2917b7ee92e57ba5563708daca94dd84ad7112f`），Topic1 必须为完整的 32 字节 bytes32 `pool_id`。
   - **Uniswap V2 / V3 Swap**：Emitter 必须为实际 20 字节 Pool 合约地址，严禁出现 V4 Manager 或非合法 EVM 地址。
6. **补码 signed 整数保护**：严格按 EVM 规范解码 int256 / int128 / int24 补码，保存原始 uint 字与源哈希，不从池存储字典序推断经济流向。
7. **覆盖档位严格界定**：
   - `COMPLETE_2_SWAP_LEG`：目标交易在本地原始日志中同时观测到候选路线中两个池的合法 Swap 事件。
   - `HALF_MATCHED`：仅观测到其中 1 个池的 Swap 事件。
   - `UNOBSERVED`：在本地可用原始日志中未观测到任何 Swap 事件（因窗口切片限制）。
8. **V4 费用哨兵标识声明**：V4 元数据中的 `8388608`（0x800000）确认为 `DYNAMIC_FEE_FLAG` 哨兵标记，非 8 百万 pips 实际费率。
9. **因果性边界**：即使在链上观测到实际双腿 swap 事件，亦不构成闭环钱包资金到账或触发因果性的证明；严禁推导套利收益结论或预估未来收益。

---

## 2. 独立候选路线派生与 Primary 台账核对

在全量 12,403 笔 Basis 数据集上独立派生双池并行候选路线，并与 Primary 独立台账进行对照：

| 审计核对项 | 独立原始推导值 | Primary 独立台账值 | 数值差值 | 判据状态 |
| :--- | :--- | :--- | :--- | :--- |
| 准入候选路线数 ($n \ge 5, \text{from} \le 5, \text{ctx} \le 10$) | 6 条 | 6 条 | 0 条 | 完全一致（重合度 100.0%） |
| 目标交易哈希总数 | 90 笔 | 90 笔 | 0 笔 | 完全一致（对称差集 0 笔） |
| 候选路线 1 样本数 / from / ctx | $n=59, \text{from}=5, \text{ctx}=7$ | $n=59, \text{from}=5, \text{ctx}=7$ | 0 | 完全一致 |
| 候选路线 2 样本数 / from / ctx | $n=11, \text{from}=4, \text{ctx}=8$ | $n=11, \text{from}=4, \text{ctx}=8$ | 0 | 完全一致 |
| 候选路线 3 样本数 / from / ctx | $n=5, \text{from}=5, \text{ctx}=6$ | $n=5, \text{from}=5, \text{ctx}=6$ | 0 | 完全一致 |
| 候选路线 4 样本数 / from / ctx | $n=5, \text{from}=5, \text{ctx}=8$ | $n=5, \text{from}=5, \text{ctx}=8$ | 0 | 完全一致 |
| 候选路线 5 样本数 / from / ctx | $n=5, \text{from}=3, \text{ctx}=4$ | $n=5, \text{from}=3, \text{ctx}=4$ | 0 | 完全一致 |
| 候选路线 6 样本数 / from / ctx | $n=5, \text{from}=5, \text{ctx}=9$ | $n=5, \text{from}=5, \text{ctx}=9$ | 0 | 完全一致 |

---

## 3. 本地原始日志输入与窗口覆盖审计

### 3.1 本地已存在原始文件审计

| 文件路径 | SHA256 压缩文件校验和 | 扫描日志总数 | 命中目标交易日志数 |
| :--- | :--- | :---: | :---: |
| `ops/census/p3_seg1/raw/logs_81778345_81779344.jsonl.gz` | `c00b4389a7f35fe9039cd8e314f25035aa63d64d9d6c1a9fd6ccbb483c0181ca` | 3,362 条 | 3 条 |
| `ops/census/p3_seg1/raw/native40_full.jsonl.gz` | `1366ff30830c75d9a97d5284706d507079d5fd36cd754a8b12f5e9402ee7f746` | 377 条 | 0 条 |
| `ops/census/p3_seg1/raw/attribution.json` (公共元数据) | `fa1390240798c4d6549d52b9b36aeed3ef9171248b1a22cea9709ba284c47730` | 4,448 条 | 34 条 (含目标交易) |

### 3.2 缺失输入报告 (Missing Input Report)
- 本地存储中仅提供 `p3_seg1` 的 1,000 个区块日志切片（区块范围 81778345 至 81779344）。
- `p3_seg2`、`p3_seg3`、`p3_seg4` 与 `p3_seg5` 均未在本地存储中提供 raw logs 目录或 `logs_*.jsonl.gz` 文件。
- 目标交易的区块跨度为 81709345 至 82393605，远超当前 1,000 区块本地切片范围。
- **严正声明**：基于第一性原理，不可声称全量数据覆盖（Limited local window coverage only, do NOT claim full data coverage）。

---

## 4. 目标交易 SwapLeg 覆盖与证据评估结果

### 4.1 总体覆盖分布统计

| 覆盖分类 | 笔数 | 占比 (%) | 判据解释 |
| :--- | :---: | :---: | :--- |
| **完整双腿匹配 (Complete 2-Swap Leg)** | **1** | **1.111111%** | 本地日志中同时观测到候选路线中全部两个池的合法 Swap 事件 |
| **单腿半匹配 (Half-Matched)** | **0** | **0.000000%** | 仅观测到其中 1 个池的 Swap 事件（0 笔） |
| **未观测 (Unobserved)** | **89** | **98.888889%** | 在本地提供的 1,000 区块切片日志中未观测到（跨出日志窗口） |
| **总计目标交易数** | **90** | **100.000000%** | 6 条候选路线包含的全部历史交易 |

去重与冲突审计：
- 去重后独立日志主键总数：3,739 条。
- 相同主键 `(blockhash, txhash, logindex)` 的 Payload 冲突数：0 条。
- 状态为 `removed == true` 的重组日志过滤数：0 条。
- 单交易内双 BlockHash 冲突：0 条。

---

## 5. 逐候选路线明细事实档案

### 5.1 候选路线 1 (C1: `0x590eb1...` [V4] + `0xec6372...` [V2])
* **池对标识**：
  * Pool 0: `0x590eb1069a71fe72e3470f094c324513da3691987868a2b355fd8f29713d889b` (Uniswap V4, hooks: `0x4e3468951d49f2eea976ed0d6e75ffcb44a9a544`)
  * Pool 1: `0xec63725edbc13d1a931fd3b37d284b71d1037f01` (Uniswap V2)
* **Token 对**：WETH (`0x0bd7d308f8e1639fab988df18a8011f41eacad73`) / `0xc72c01aab5f5678dc1d6f5c6d2b417d91d402ba3`
* **历史交易统计**：$n = 59$，$\text{from} = 5$，$\text{ctx} = 7$。
* **原始日志覆盖**：
  * 完整 2-swap leg：0 笔。
  * 单腿半匹配：0 笔。
  * 未观测：59 笔（超出本地 1000 区块切片范围）。
  * 公共归因元数据确认：29 笔在 `attribution.json` 中记录。
* **方向证据**：`UNKNOWN`（本地原始日志未覆盖该批交易区块）。

### 5.2 候选路线 2 (C2: `0x0d3a56...` [V3] + `0xe53377...` [V2])
* **池对标识**：
  * Pool 0: `0x0d3a5699534abefe19d0d55c399d93a9ac6a9437` (Uniswap V3)
  * Pool 1: `0xe53377eb912d08e1b0160e5ea0c626cf162870ff` (Uniswap V2)
* **Token 对**：WETH (`0x0bd7d308f8e1639fab988df18a8011f41eacad73`) / `0x56a98db16cf501b686c14ba00a5dec02e87083fa`
* **历史交易统计**：$n = 11$，$\text{from} = 4$，$\text{ctx} = 8$。
* **原始日志覆盖**：
  * 完整 2-swap leg：**1 笔**（交易哈希：`0xade14c1683fcd0c90279568c7ff89bdd29baa4bb3b8f55067f4d32be6d71b35d`）。
  * 单腿半匹配：0 笔。
  * 未观测：10 笔。
  * 公共归因元数据确认：3 笔在 `attribution.json` 中记录。
* **观测到的完整交易证据凭证** (`0xade14c16...`)：
  * **区块号**：81778667 (`0x4dfd7eb`)，交易索引：3 (`0x3`)。
  * **区块哈希**：`0xc1ac88089b700651d76da9baf49dbfe0fc41a4211099ad9378bce909976aadc4`。
  * **日志索引 0x7**：Pool `0xe53377eb912d08e1b0160e5ea0c626cf162870ff` (V2 Sync: reserve0=5994038318047020746, reserve1=25391219266395368383857489).
  * **日志索引 0x8**：Pool `0xe53377eb912d08e1b0160e5ea0c626cf162870ff` (V2 Swap):
    - `amount0In`: 372,853,380,510,648 (WETH 输入).
    - `amount1In`: 0.
    - `amount0Out`: 0.
    - `amount1Out`: 25,297,417,044,502,509,160,587 (Token1 输出).
  * **日志索引 0xb**：Pool `0x0d3a5699534abefe19d0d55c399d93a9ac6a9437` (V3 Swap):
    - `amount0`: -384,253,774,309,912 (补码负数，Pool 转出 384,253,774,309,912 WETH 给调用方).
    - `amount1`: 25,044,442,874,057,484,068,982 (正数，调用方支付给 Pool).
    - `sqrtPriceX96`: 6,460,562,897,957,682,881,273,728,327,025,96.
    - `tick`: 180,135.
  * **已验证经济流向**：`VERIFIED_CYCLIC_V2_TO_V3`
    - 第一腿 (V2): 支付 372,853,380,510,648 WETH，获得 25,297,417,044,502,509,160,587 Token1。
    - 第二腿 (V3): 支付 25,044,442,874,057,484,068,982 Token1，收回 384,253,774,309,912 WETH。
    - 净 WETH 增量：$384,253,774,309,912 - 372,853,380,510,648 = 11,400,393,799,264$ wei（$0.000011400393799264$ ETH）。
    - 该净值与公共归因数据中的 `raw_profit = 11400393799264` **精确一致（数值差值为 0）**。

### 5.3 候选路线 3 (C3: `0x0a81a8...` [V4] + `0xcf49aa...` [V4])
* **池对标识**：双 nonhook V4 池
* **Token 对**：`0x238e40b75ae78a1388a14e517d855893e92e58db` / USDG
* **历史交易统计**：$n = 5$，$\text{from} = 5$，$\text{ctx} = 6$。
* **原始日志覆盖**：完整 2-swap leg：0 笔，半匹配：0 笔，未观测：5 笔。
* **方向证据**：`UNKNOWN`。

### 5.4 候选路线 4 (C4: `0x1cd650...` [V3] + `0x9b977d...` [V3])
* **池对标识**：双 plain V3 池
* **Token 对**：USDG / `0x9b23573b156b52565012f5ce02cdf60afbaa70be`
* **历史交易统计**：$n = 5$，$\text{from} = 5$，$\text{ctx} = 8$。
* **原始日志覆盖**：完整 2-swap leg：0 笔，半匹配：0 笔，未观测：5 笔。
* **方向证据**：`UNKNOWN`。

### 5.5 候选路线 5 (C5: `0xd77dcd...` [V4] + `0xf50165...` [V3])
* **池对标识**：Hooked V4 + plain V3
* **Token 对**：WETH / `0xc0f1a40512114b25cc1f30b5df0bb48691405555`
* **历史交易统计**：$n = 5$，$\text{from} = 3$，$\text{ctx} = 4$。
* **原始日志覆盖**：完整 2-swap leg：0 笔，半匹配：0 笔，未观测：5 笔。
* **方向证据**：`UNKNOWN`。

### 5.6 候选路线 6 (C6: `0x7d8481...` [V3] + `0xfbadff...` [V4])
* **池对标识**：plain V3 + Hooked V4
* **Token 对**：`0x3df3644bcf4ce0d993e18c86c3080e53bfea06f1` / USDG
* **历史交易统计**：$n = 5$，$\text{from} = 5$，$\text{ctx} = 9$。
* **原始日志覆盖**：完整 2-swap leg：0 笔，半匹配：0 笔，未观测：5 笔（在 attribution 中有 2 笔归因）。
* **方向证据**：`UNKNOWN`。

---

## 6. 未来原始数据补充需求声明 (Data Requirements Only)

本报告基于本地已有文件离线运行，**绝不进行远程 RPC 拉取**。后续若需提升 6 条路线的原始日志全量覆盖率，需提供以下链上只读原始数据切片：
1. **Seg1 完整窗口区块日志**：区块 81709409 至 81850663 的原始事件日志压缩包。
2. **Seg2 至 Seg5 原始事件日志**：覆盖区块 81851932 至 82393605 的 `logs_*.jsonl.gz`。
3. **90 笔目标交易完整收据文件**：包含 status、gasUsed 与有效 logsBloom 的 `receipts.jsonl.gz`。

---

## 7. 审计交付清单与 SHA 校验

本任务产出的允许工件均已严格落地，绝无任何未经授权的写入：

| 工件文件路径 | 作者 / 属性 | 文件用途说明 |
| :--- | :--- | :--- |
| `tools/chain_census/t008_sparse_pair_log_coverage.py` | 允许代码 | 原始日志流式去重与 SwapLeg 事实判定核心工具 |
| `test_t008_sparse_pair_log_coverage.py` | 允许测试 | 覆盖 wrongemitter/v4manager/twoblockhashes 等 13 个独立测试 |
| `ops/tri3/T008_SPARSE_PAIR_LOG_COVERAGE_CN.md` | 允许文档 | 详细中文技术规格报告与事实凭证 |
| `OUT_DIR/worker_delivery.json` | author: worker | 结构化交付协议文件 |
| `OUT_DIR/t008_sparse_pair_log_coverage_summary.json` | author: worker | 任务汇总与候选路线统计指标 |
| `OUT_DIR/candidate_raw_log_coverage.json` | author: worker | 90 笔目标交易逐笔覆盖明细账本 |
