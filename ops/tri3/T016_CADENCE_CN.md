# T016: 真实发送方入块节律、分段特征与回执关联普查设计 (ops/tri3)

## 1. 目标与背景

本普查（T016 Cadence）针对 Arbitrum One 观测窗口内按 revert 次数排序前 4 名（Top 4 by revert）的高频发送方，深入分析其入块节律（cadence）、分段到达特征、区块跨度、Feed 到达间隔、连续块运行分布、Nonce 连续性与 4 字节函数选择器复用。

### 1.1 三项核心约束落地原则
1. **零硬编码结论句（动态拼装原则）**：
   - 严禁在脚本或报告中预先写死任何定性或结论性文本。
   - 所有结论句均由判据变量（如 `tx_per_hour`, `revert_rate`, `dominant_sel_ratio`, `is_degenerate` 等）根据实际计算数值动态拼装。
   - 结论为负或中立（如 UNKNOWN）是完全接受且预期的科学发现，绝不粉饰。
2. **禁止用形容词替代计算（数值与差值原则）**：
   - 严禁脱离数值使用“一致 / 印证 / 接近 / 优于 / 充裕 / 稳健”等修饰词。
   - 任何比较或判定必须紧随确定数值与差值（例如：`匹配率=100.00% (已匹配=2866/2866, 差值=0)`）。
   - 遇无法折算指标（如分母为零或时跨接近零），显式声明：`"无法折算，原因是 X"`。
3. **判据退化自检与隔离（DEGENERATE 原则）**：
   - 当样本量过小（$n < \text{min\_samples}$，默认 5）或时间跨度 $\Delta t \le 0$ 时，显式标记 `is_degenerate = True` 与 `status = "DEGENERATE"`。
   - 退化判据自动排除出顶层总判，不得混入最终裁决。

---

## 2. 数据输入与基准定义

### 2.1 依赖原件路径（严格同级/同链目录引用）
- 喷射核算主账：`../mev-bot-artifacts/ops/t2/census/T006e_primary/actual_spray_accounting.json`
- 官方 Feed 签名叶序列：`../mev-bot-artifacts/ops/t2/census/T006e_primary/heads_signed.jsonl`
- 回执原件集合（**严格排除 heads_signed**）：
  - `../mev-bot-artifacts/ops/t2/census/T006e_primary/pairs_receipts.jsonl`
  - `../mev-bot-artifacts/ops/t2/census/T006e_primary/heads_0..8.jsonl`（排除空的 `heads_4..8.jsonl`）
  - `../mev-bot-artifacts/ops/t2/census/T006e_primary/remaining_0..5.jsonl`
- 窗口分段边界：`../mev-bot-artifacts/ops/t2/feed/T002-logs/segmented-window-boundaries.json`

### 2.2 基础统计口径与时间分母
- **总观测时长**：严格取自 `segmented-window-boundaries.json` 的有效前缀时长求和：
  $$\Delta T = 6577.433967120\,\text{s} + 1333.014130237\,\text{s} = 7910.448097357\,\text{s} \approx 2.197346694\,\text{h}$$
  中间包含 $1070.785298910\,\text{s}$ 未观测间隙，已显式排除，不视为连续窗口。
- **消息与区块分母**：
  - 全部 L2 块消息总数：$77606$ 块。
  - 普通交易活跃块数：$77147$ 块。
  - 显式系统 Header 块数（无普通签名交易）：$459$ 块。
  - 普查费用与覆盖率计算基准以 $77606$ 消息总数为统一分母。

---

## 3. 分析算法与量化指标设计

### 3.1 Top 4 Revert 发送方提取与哈希关联
从 `actual_spray_accounting.json` 中读取 `top10_by_revert[:4]`，并与回执库按 `tx_hash`（小写 hex）进行精确 Join：
1. **Actor 0**: `0xad88609d8bb153ee84acb8265a4445b4fb60f6a1` $\to$ 合约 `0xa8f012faac1c999fa6ee47e4b00c1eea62d35ecb`
2. **Actor 1**: `0x337c2539784f42bdf989ba8bb03d20a95c4b1b6e` $\to$ 合约 `0xa8f012faac1c999fa6ee47e4b00c1eea62d35ecb`
3. **Actor 2**: `0x835df89eee7c6654079babf00b8fbb724a1ba427` $\to$ 合约 `0xc4dddf1ee0708dca794c9417f00398eb67497c78`
4. **Actor 3**: `0x0a45dcd332083d412c047f7a20ce804a3fc32c25` $\to$ 合约 `0xc4dddf1ee0708dca794c9417f00398eb67497c78`

### 3.2 逐段 (Segment 0, Segment 1) 与综合指标计算
对于每个发送方，分别在 Segment 0、Segment 1 及全体数据集上独立计算以下指标：
1. **交易量与结果**：
   - 交易总数 $n$、成功笔数 $\text{status}_1$、revert 笔数、revert 比例。
2. **单块交易密度与分布**：
   - 覆盖独立区块数 $\text{blocks\_count}$。
   - 单块最大交易数 $\max(\text{tx\_per\_block})$。
   - 块内交易数频数分布（1 笔、2 笔、3 笔、$\ge 4$ 笔）。
3. **区块跨度分位数（Block Gap Quantiles）**：
   - 对触达的升序去重区块序列，计算相邻块差：$\Delta \text{block}_k = \text{block}_{k+1} - \text{block}_k$。
   - 统计分位数：Min, P25, P50 (中位数), P75, P90, P95, P99, Max, Mean。
4. **Feed 到达时间间隔分位数（Feed Arrival Time Gap Quantiles）**：
   - **分段隔离**：Feed 消息到达单调时钟 `mono_ns` 的相邻差值严格限制在**同一段内**计算，彻底剔除跨段时隙（$1070.785\,\text{s}$）对局部到达间隔的污染。
   - $\Delta t_i = (\text{mono\_ns}_{i+1} - \text{mono\_ns}_i) / 10^9$ 秒。
   - 统计分位数：Min, P25, P50, P75, P90, P95, P99, Max, Mean。
5. **连续区块运行分布（Consecutive Block Run Distribution）**：
   - 连续区块游程定义为连续递增区块序列：$\text{block}_{k+1} = \text{block}_k + 1$。
   - 统计游程长度 $L$ 的频数分布直方图、最大游程长度 $\max(L)$ 与平均游程长度。
6. **Nonce 连续性（Nonce Contiguity）**：
   - 按执行顺序校验 $\Delta \text{nonce}_i = \text{nonce}_{i+1} - \text{nonce}_i$。
   - 连续步进（$\Delta = 1$）比例；
   - 突变跳跃（$\Delta > 1$）定位（记录跳跃前后的段号、块号、Nonce 差值）；
   - 跨段与目标限制解释：明确突变原因为跨段空窗，或 EOA 向 12 个选中合约以外的其他地址发起交易（外部交易不在观测集内）。
7. **4 字节选择器复用（Selector Reuse）**：
   - 解析 RLP 原始交易 `raw_signed_hex` 提取 calldata 前 4 字节函数选择器。
   - 统计选择器分布频次、主导选择器名称、主导选择器复用占比。

---

## 4. 证据边界与非因果推断原则

1. **目标范围边界（Scope Limitation）**：
   - 普查数据集仅包含发送方向 12 个选定合约（Selected 12 Contracts）提交的入块签名交易。
   - 该 EOA 向全网其他合约或普通 EOA 转账的交易数据标记为 `UNKNOWN_OUTSIDE_SCOPE`。
2. **高频试单形态与盲发/通道解耦**：
   - 实测高频与高 revert 比例仅表明发送方在进行高频试单。这种入块形态**在几何形态上与反应式尝试（reactive attempts）或盲式条件尝试（blind conditional attempts）均相容**。
   - **严格非因果推断声明**：严禁仅依据入块节律、时间分位数或选择器复用推断以下属性：
     - 盲发属性（Blindness）：`UNKNOWN`；
     - 触发因果（Cause）：`UNKNOWN`；
     - 排序器私有通道（Private Channels）：`UNKNOWN`；
     - 共同控制人（Common Controller）：`UNKNOWN`。

---

## 5. 产物交付与自动化规范

- 核心工具：`tools/chain_census/t016_cadence.py`
- 单元测试：`test_t016_cadence.py`（包含 gapfilter / multipleperblock / nonceloss / outsideunknown / dynamicinputcounts 5 项针对性测试）
- 产物输出目录：`../mev-bot-artifacts/ops/t2/census/T016_cadence`
  - `cadence_summary.json`：包含完整的数值字典、分位数、判据变量与动态结论。
  - `cadence_report.md`：依据计算数据格式化的 Markdown 普查报告。
