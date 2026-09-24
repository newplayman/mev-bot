# BSC 前向采集数据离线分析器 (R14-BSCANA) 说明文档

本文档详细说明 BSC 前向采集离线分析器、事件 Topic 统一表以及池元数据抓取器的设计理念、分析方法、证据等级评定体系与技术局限性。

---

## 1. 架构与模块划分

本子系统专为针对 BSC 主网前向采集数据（由 `R14-BSCFWD` 实时生成的段文件）进行离线、零 RPC 开销的深度分析而设计。模块间职责边界如下：

| 文件路径 | 模块性质 | 核心职责 | 网络依赖 |
| :--- | :--- | :--- | :--- |
| `tools/bsc_event_topics.py` | 基础规范 | 统一事件签名表、运行时 keccak 动态计算、各协议 Swap/Sync/Liquidate 事件解析器 | 零网络 |
| `tools/bsc_forward_analyze.py` | 离线分析器 | 解析已封存段文件，统计覆盖率、重建池状态、计算 Q0 中间价错位、识别在位者行为 | 零网络 (零 RPC) |
| `tools/bsc_pool_meta_fetch.py` | 元数据抓取器 | 针对分析报告中元数据缺失的池，调用 RPC 补全 token0/token1/fee/decimals | 只写不跑（受审计与限速约束） |
| `tools/test_bsc_event_topics.py` | 单元测试 | 验证签名哈希一致性、Uniswap V3 与 Pancake V3 签名区别、事件解析正确性 | 零网络 |
| `tools/test_bsc_forward_analyze.py` | 单元测试 | 验证价格换算精度、错位 episode 开闭、合成夹具识别、DEGENERATE 判定与抓取器限速 | 零网络 |

---

## 2. 输入数据结构与段文件读取

分析器读取由采集器落盘在 `data/bsc_forward/segments/` 下的段文件。

### 2.1 段文件格式与封存保护
- 段文件为 Gzip 压缩 JSONL 文件（如 `segment_YYYYMMDD_HH_seqNNNN.jsonl.gz.sealed`）。
- **默认仅分析已封存段**（即以 `.sealed` 结尾的文件或在 `data/bsc_forward/manifest.json` 中标记为封存的段）；若指定 `--include-open`，则包含未封存段。
- 分析器对输入文件只读，绝不修改、删除或重命名采集段文件。

### 2.2 行记录双重判别逻辑
段文件中包含两种行类型：区块头（header）与事件日志（log）。分析器同时支持两种判别模式，严格容错：
1. **字段判别（First Order）**：若行包含 `"kind": "header"` 或 `"record_type": "header"`，判定为区块头；若包含 `"kind": "log"` 或 `"record_type": "log"`，判定为日志。
2. **结构推断（Second Order）**：
   - 若行包含 `"topics"` 且非空/列表，判定为日志。
   - 若行不含 `topics` 且包含 `"number"`, `"parentHash"`, `"baseFeePerGas"` 之一，判定为区块头。

---

## 3. 分析方法与证据等级

### 3.1 覆盖度与反造假规则 3 退化逻辑
- 分析器统计窗口内所有区块的离散分布、日志总量、出块日志分布（$p50, p90, \max, \min, \text{mean}$）以及按 Topic 聚合的事件数。
- 若存在采集器状态文件 `reports/BSC_FORWARD_CAPTURE_STATUS.json`，分析器自动提取其 `coverage_ratio`。
- **反造假规则 3（退化自检）**：
  - 若 `coverage_ratio < 0.95`，或采集状态为 `FAIL`/`DEGENERATE`，分析报告将 `daily_rate_status` 显式标为 `DEGENERATE`，**所有日化频率指标（日均套利次数、日均夹子次数、日均清算次数）直接置为 `null`，严禁给出外推数值**。
  - 若分析窗口样本块数 `block_span < --min-blocks`（默认 10000 块），总体分析状态 `overall_status` 直接置为 `DEGENERATE`，所有结论句必须包含差异值。

### 3.2 池状态重建与精度换算
1. **V2 池**：
   - 依赖 `PancakeV2_Sync(uint112 reserve0, uint112 reserve1)` 事件。
   - 储备量结合元数据代币精度 $d_0, d_1$，计算基准中间价：
     $$P = \frac{\text{reserve1} \times 10^{d_0}}{\text{reserve0} \times 10^{d_1}}$$
2. **V3 / PancakeV3 / V4 / Infinity 池**：
   - 依赖各版本 Swap 事件中附带的 `sqrtPriceX96`。
   - 价格换算公式严格引入代币精度：
     $$P_{\text{raw}} = \left(\frac{\text{sqrtPriceX96}}{2^{96}}\right)^2$$
     $$P_{\text{human}} = P_{\text{raw}} \times 10^{d_0 - d_1}$$
3. **元数据缺失隔离原则**：
   - 池的代币元数据（`token0`, `token1`, `token0_decimals`, `token1_decimals`, `fee`）严格来自 `data/bsc_pool_meta.json`。
   - **对于元数据缺失的池，仅做计数并记入 `missing_metadata_pools_list`，严禁假设任何默认代币或精度，绝不参与后续错位计算**。

### 3.3 同交易对跨池中间价错位（Q0 证据等级）
- **证据等级标记**：`evidence_grade = "Q0_MIDPRICE_DISLOCATION"`, `not_an_opportunity = true`。
- **为什么不是可执行套利机会**：
  - 中间价（Midprice）仅反映各池在交易执行后的边际边际报价（Tick/储备比），未包含滑点（Price Impact）以及当前深度（Liquidity / Depth）。
  - 没有模拟跨池原子交易的实际兑换量与真实返还量。
  - Q0 错位仅用于描绘全链流动性离散程度与在位者抹平速度的理论上限。
- **错位判定与 Episode 跟踪**：
  - 对同一标准化交易对 $(T_0, T_1)$，在每个块末比较不同池间价格 $P_a, P_b$。
  - 错位幅值（bps）：
    $$\Delta_{\text{bps}} = \frac{|P_a - P_b|}{\min(P_a, P_b)} \times 10000$$
  - 阈值设定为两池手续费率之和：$T_{\text{bps}} = \text{fee}_a + \text{fee}_b$。
  - 当 $\Delta_{\text{bps}} > T_{\text{bps}}$ 时开启或持续 Episode，记录起始块、结束块、持续块数及峰值错位（`peak_bps`）；当错位回落至阈值以下时关闭 Episode。

---

## 4. 在位者行为推断与局限性说明

分析器通过公开日志的特征进行在位者（Incumbents）行为模式识别：

### 4.1 闭环套利候选（Cyclic Arbitrage Candidates）
- **识别判据**：同一 `transactionHash` 内包含 $\ge 2$ 笔 DEX Swap 事件，且按 `logIndex` 排序后，首笔 Swap 的输入代币与末笔 Swap 的输出代币严格一致（闭环代币流）。
- **推断局限**：
  - 无法完全排除 1inch/Paraswap 等 DEX 聚合器的普通用户路由交易（例如多跳路由或代币重平衡）。
  - 仅基于事件日志推断，未反编译或追踪内部转账与合约状态变更。

### 4.2 三明治攻击候选（Sandwich Candidates）
- **识别判据**：在同一区块、同一交易池内：
  1. 交易 A（前锋）执行正向 Swap（如代币 0 买代币 1）；
  2. 中间夹入其他发起方的交易 B（受害者）；
  3. 交易 C（后卫）执行反向 Swap（代币 1 卖代币 0），且交易 C 的受益地址（`to` 或 `sender`）与交易 A 严格一致。
- **推断局限**：
  - 可能存在不同普通用户因巧合或共用相同路由/金库合约产生的类似日志序列。
  - 未结合 Mempool 首达时间序列验证是否存在恶意抢先与插队特征。

### 4.3 Venus 借贷清算（Liquidations）
- **识别判据**：监听 Venus Protocol 的 `LiquidateBorrow` 事件，提取偿还资产、抵押资产扣押量及清算人地址。
- **推断局限**：
  - 日志中 `liquidator` 地址通常为清算机器人的执行合约，而非幕后清算团队的真正 EOA 控制地址。

---

## 5. 反造假三原则的严格落实

1. **原则 1：禁止预写死结论**
   - 脚本中无任何预设的确定性结论文本。
   - 所有概要陈述（`summary_statement`）完全基于实际计算变量拼装（如 `block_span`, `min_blocks`, `coverage_ratio`），并随输入数据动态翻转。
2. **原则 2：禁止用形容词替代计算**
   - 绝不出现模糊修辞，所有判定紧随量化差值（如 `diff = block_span - min_blocks`、`diff = coverage_ratio - 0.95`）。
3. **原则 3：判据退化自主报告**
   - 当样本数不足或覆盖率不达标时，主动报告 `status = "DEGENERATE"`，并禁止输出未经检验的年化/日化收益率。

---

## 6. 池元数据抓取器 (`bsc_pool_meta_fetch.py`) 的安全约束

针对分析报告中识别出的 `missing_metadata_pools_list`，提供元数据补全工具，其设计遵循以下安全边界：
1. **只写不跑（Write-Only）**：交付物中包含完整脚本与 Mock 单元测试，在线上明确指令下发前严禁私自向主网发起网络探测。
2. **函数选择器动态计算**：
   - 严禁硬编码任何 4 字节十六进制选择器（如 `0x095ea7b3`）。
   - 所有选择器（`token0()`, `token1()`, `factory()`, `fee()`, `decimals()`, `symbol()`）必须在运行时通过 `compute_selector` 用 keccak-256 动态生成。
3. **严格限速与审计**：
   - 单端点请求间隔 $\ge 5.0\text{ 秒}$（即速率 $\le 0.2\text{ 次/秒}$）。
   - 全局调用上限 `--max-calls` 默认 500 次，达到上限时优雅中止。
   - 必须经由 `BscRpcClient` 发起请求，确保每一笔 RPC 调用计入 `reports/RPC_REQUEST_AUDIT.jsonl`。
4. **无历史状态假设**：
   - 免费端点不支持 `eth_call` 历史状态覆盖，所有调用统一在 `"latest"` 区块状态执行。
5. **增量合并与原子落盘**：
   - 结果写入 `data/bsc_pool_meta.json` 时采用增量合并策略，并写入临时文件后通过 `os.replace` 原子替换，防止写入中断导致损坏。
