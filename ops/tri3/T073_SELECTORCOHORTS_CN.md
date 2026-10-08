# T073 调用选择器队列（Call-Selector Cohorts）重现 Revert 机制歧视普查

## 1. 任务背景与第一性原理边界

### 1.1 任务定位与区分说明
本普查（T073）聚焦于对 Arbitrum 链上真实已签名交易的 `call-selector`（调用选择器前 4 字节）划分队列（Cohort: `from -> to -> selector -> tx_type`），专门用于辨识与区分反复 Revert（recurrent revert）的发生机制。
本任务与 **T016 全局发送方节律与线性字节码审计（whole-actor cadence linear bytecode audit）** 存在本质区别：
- **T016**：以 `from -> to` 参与方（Actor）为粗粒度，审计入块节奏、时间间隔分布与合约静态字节码反汇编；
- **T073**：立足于离线解码的真实签名 calldata（4 字节 call-selector 与 EOA recovery），剥离出特定调用选择器层面的行为差异与 revert 极差，不依赖未证实的字节码线性推断。

### 1.2 事实边界与禁令准则
1. **反造假与反粉饰准则**：脚本与文档中严格禁止硬编码任何结论性句子，所有判定句由判据变量动态拼装；结论为负是预期且完全可接受的客观事实，不进行任何形式的粉饰。
2. **拒绝形容词替代计算**：任何比较与评估均给出确切数值与差值，凡无法精确折算之处，均显式标明原因（如 `UNABLE_TO_CONVERT_REASON_NO_INTERNAL_ABI_TRACE`）。
3. **退化判据隔离**：对于样本量不足（$n < 30$）或分母为 0 的队列，自动显式标注 `DEGENERATE`，并彻底排除出极差与总体裁决，禁止混入综合统计。
4. **公开路由与多 EOA 严格分离**：同一公开路由/目标合约（如 `0x8876...`）被多个独立 EOA 调用时，必须保持各个 EOA 独立队列，严禁主观推断并合并为单一 controller。
5. **Sent Value 与净利润严格隔离**：签名交易中包含的非零 ETH value 仅代表发送方在调用时支付的主网原生资产（sent value），在缺乏内部调用 trace 和转账闭环证据前，绝对不判定为套利收益或 recipient 结算。
6. **Selector 保持原始 4 字节**：未经过官方 ABI 严格反查的 selector 严格保持 raw 4-byte 十六进制表示，禁止仅凭 4 字节哈希碰撞库强行猜测函数名标签。
7. **数据窗口与受限范围**：
   - 观测窗口为 2 个有效源边界分段（7910.448097357 秒，约 2.197347 小时），跨分段的 nonce gap 予以容忍忽略；
   - 普查范围严格限定于选定的 top 12 target scope（涵盖数据集涉及的 4 个目标合约发往的 32,157 笔交易），不推广至全链或 EOA 的全部外部活动。

---

## 2. 数据源与证据链追溯（Provenance）

### 2.1 原始输入文件与哈希清单
- 原始签名交易文件：
  - 路径：`ops/t2/census/T006e_primary/heads_signed.jsonl`
  - SHA256：`1563058d9cb8877f90104a3671079ce6b3e16c7be602710dddac3c3eb40e1b0b`
  - 字节大小：96,159,567 字节（包含 32,157 行已签名原始交易）
- 链上真实回执来源文件（提取有效回执且无错误）：
  - `pairs_receipts.jsonl`：SHA256=`56b904b7ac8ef4436fff59d9d301d0cff58a07ee74136f177af41f182e471e57`，提取回执 1,501 笔
  - `heads_0.jsonl`：SHA256=`aa779b394d6cdbad6597b19c68d8c26bbdd558647b49094698041abbd8461301`，提取回执 2,760 笔
  - `heads_1.jsonl`：SHA256=`77ceb0df9c55d045d614138e68cfbafe36d4df6c3746c100dd9aee7b7aa0f0ba`，提取回执 2,637 笔
  - `heads_2.jsonl`：SHA256=`6ee3a0335e23be875e533c373a0058b88d223c28df7b39ea30e70a6cbb54d6d6`，提取回执 2,698 笔
  - `heads_3.jsonl`：SHA256=`174c8c7f3b5581f185ef0a3cbe8277259f9fc7c08a945d820ef0d381fcddb3c6`，提取回执 2,668 笔
  - `remaining_0.jsonl`：SHA256=`055106b3bc4f526279f9435b6f00e2343ec22030f252cfb69b61dbdb8fe0d10b`，提取回执 4,000 笔
  - `remaining_1.jsonl`：SHA256=`055c0e17ee447b99c8f2ba16a964041aa8935c17d7bbf1cfcaee23ee1859bf5c`，提取回执 4,000 笔
  - `remaining_2.jsonl`：SHA256=`0630ba81c19b8dc9bbcf4f4897fba9dd0a962a9c3eef586616421e905fc1a6c4`，提取回执 4,000 笔
  - `remaining_3.jsonl`：SHA256=`d750c18fc47e1d5292419c8f192b0051b1fbc9c8828b81ee063bb9b4007b8db3`，提取回执 4,000 笔
  - `remaining_4.jsonl`：SHA256=`5c225026df0ddf73449339e1e9a37c95b6c23ae5882b52478546b533cb2220ea`，提取回执 4,000 笔
  - `remaining_5.jsonl`：SHA256=`4fcce9f3bf4a9fe39a25b121e7d8000305d21a50cbf83db649ecb498f395b00c`，提取回执 1,000 笔
- 局部索引交叉校验文件：
  - `T006e_actual/tx_index.jsonl`（包含 1,501 笔部分索引）
  - 与 `heads_signed.jsonl` 重合 149 笔，校验项目：`from`, `to`, `nonce`, `selector`, `tx_type`, `value`
  - 校验不一致笔数：0（完全一致，差值 0）

### 2.2 解码与回执身份关联覆盖率
- 原始签名交易解码总数：32,157 笔（100.0000%）
- 解码失败笔数：0 笔
- 回执匹配成功笔数：32,157 笔（100.0000%）
- 回执缺失笔数：0 笔
- 链上回执 `from` 与 EIP-155 / EIP-1559 签名恢复 `from` 严格比对：32,157 笔全部一致，不匹配数为 0。

---

## 3. 总体统计与分母守恒检验

### 3.1 核心指标汇总表

| 指标项 | 数值 | 判定 / 说明 |
| :--- | :--- | :--- |
| **观测时间窗口** | 7910.448097357 秒（约 2.1973 小时） | 2 个有效分段源边界 |
| **全量签名交易分母** | 32,157 笔 | $N = 32157$ |
| **回执成功匹配数** | 32,157 笔 | 匹配覆盖率 100.0000%，缺失 0 笔 |
| **Status 0 (Revert) 笔数** | 3,827 笔 | 总体 Revert 率为 11.8998% |
| **Status 1 (Success) 笔数** | 28,330 笔 | 总体成功率为 88.1002% |
| **Status Other 笔数** | 0 笔 | 无非 0/1 异常状态 |
| **分母守恒校验** | $32157 - (3827 + 28330 + 0) = 0$ | **严格守恒（差值 0）** |
| **累计总 Gas 消耗** | 103,151,709,645,248,000 wei | 约 0.103152 ETH |
| **Revert 交易 Gas 消耗** | 6,192,374,648,076,000 wei | 占总 Gas 比例为 6.0032% |
| **非零 ETH Sent Value 笔数** | 9,698 笔 | 累计 2,179,147,171,950,493,859,425 wei（约 2179.15 ETH） |
| **Sent Value 利润折算状态** | 无法折算 | 原因：`UNABLE_TO_CONVERT_REASON_NO_INTERNAL_ABI_TRACE` |
| **目标合约覆盖数** | 4 个 | 属于选定 top 12 范围 |
| **独立调用选择器数** | 339 个 | 原始 4 字节十六进制，无猜测标签 |
| **聚合队列（Cohorts）总数** | 4,888 个 | 键：`from -> to -> selector -> tx_type` |
| **非退化队列数 ($n \ge 30$)** | 190 个 | 纳入机制歧视与极差计算 |
| **退化队列数 ($n < 30$)** | 4,698 个 | 显式标记 `DEGENERATE` 并隔离 |

---

## 4. 机制辨析与动态拼装裁决

### 4.1 判据拼装裁决明细（由判据变量动态生成）

1. **选择器级别 Revert 极差与机制辨析（Disparity Verdict）**：
   > **动态判定文本**：在 190 个非退化队列（n >= 30）中，最高 revert 率为 1.0000，最低 revert 率为 0.0000，极差差值为 1.0000（> 0.5000）。数据表明失败并非全合约均匀分布，而是高度集中于特定 (from, to, selector, tx_type) 调用队列。

2. **公开路由多 EOA 独立分离裁决（Multi-EOA Separation Verdict）**：
   > **动态判定文本**：在覆盖的 4 个目标合约中，调用者最多的合约 `0x8876789976decbfcbbbe364623c63652db8c0904` 拥有 4407 个独立 EOA，未将其粗暴合并为单一 controller，完整保持同一公开路由/目标合约下多 EOA 的独立辨识。

3. **发送资产与利润判定边界裁决（Sent Value Boundary Verdict）**：
   > **动态判定文本**：全部 32157 笔交易中非零 ETH 发送笔数为 9698，累计发出的 ETH 数值为 2179147171950493859425 wei。根据第一性原理，签名交易中的 value 为 EOA 发送的主网资产（sent_value），在缺乏内部调用 trace 的前提下，无法折算为净利润或 recipient 结算收益（折算状态：UNABLE_TO_CONVERT_REASON_NO_INTERNAL_ABI_TRACE）。

4. **函数选择器猜测禁令裁决（Selector Function Naming Verdict）**：
   > **动态判定文本**：数据集共解析出 339 个独立选择器，全部保持原始 4 字节十六进制标识；在无官方 ABI 严格反查条件下，未依据 4 字节哈希库进行猜测性命名（推测状态：UNRESOLVED_RAW_4BYTE_ONLY）。

5. **分母守恒裁决（Denominator Conservation Verdict）**：
   > **动态判定文本**：总入块交易分母为 32157，其中 status0 (revert) 为 3827，status1 (成功) 为 28330，status_other 为 0，三者之和与总分母差值为 0（严格满足分母守恒）。

---

## 5. 目标合约与高频队列特征审计

### 5.1 目标合约层级概览

| 目标合约地址 | 包含交易量 | 独立 EOA 数 | 是否单一 EOA | 多 EOA 分离策略 |
| :--- | :--- | :--- | :--- | :--- |
| `0x8876789976decbfcbbbe364623c63652db8c0904` | 28,392 | 4,407 | False | 严格按 EOA 独立划分队列 |
| `0xa8f012faac1c999fa6ee47e4b00c1eea62d35ecb` | 2,488 | 16 | False | 严格按 EOA 独立划分队列 |
| `0xc4dddf1ee0708dca794c9417f00398eb67497c78` | 857 | 2 | False | 严格按 EOA 独立划分队列 |
| `0x0d9187d447dd0387ad6cd0e04309e5ce4d8ec6f3` | 420 | 5 | False | 严格按 EOA 独立划分队列 |

### 5.2 Revert 笔数排名前 5 队列明细

1. **队列 `0xad88...->0xa8f0...->0x09c5eabe->2`**：
   - 笔数：1,551 笔（Revert 1,162 笔，Success 389 笔，Revert 率：74.9194%）
   - Swap Proxy：389 笔（均为 status1 时触发）
   - Revert Gas：1,183,391,362,358,000 wei；Status1 Gas：2,677,522,950,760,000 wei
   - 跨度：区块 82647960 ~ 82736026（覆盖 1,550 个独立区块，跨分段 0 与 1）
   - 退化状态：非退化（$n = 1551 \ge 30$）

2. **队列 `0x337c...->0xa8f0...->0x09c5eabe->2`**：
   - 笔数：458 笔（Revert 432 笔，Success 26 笔，Revert 率：94.3231%）
   - Swap Proxy：26 笔
   - Revert Gas：448,373,506,138,000 wei；Status1 Gas：204,102,410,152,000 wei
   - 跨度：区块 82648104 ~ 82735936（覆盖 456 个独立区块，跨分段 0 与 1）
   - 退化状态：非退化（$n = 458 \ge 30$）

3. **队列 `0x835d...->0xc4dd...->0x83a69488->0`**：
   - 笔数：435 笔（Revert 411 笔，Success 24 笔，Revert 率：94.4828%）
   - 交易类型：Legacy (Type 0)
   - Swap Proxy：24 笔
   - Revert Gas：558,416,104,188,000 wei；Status1 Gas：249,569,207,640,000 wei
   - 跨度：区块 82647960 ~ 82735936（覆盖 435 个独立区块）
   - 退化状态：非退化（$n = 435 \ge 30$）

4. **队列 `0x8aeaca1e...->0x8876...->0x3593564c->0`**：
   - 笔数：367 笔（Revert 367 笔，Success 0 笔，Revert 率：100.0000%）
   - 交易类型：Legacy (Type 0)
   - Swap Proxy：0 笔
   - Revert Gas：220,950,420,000,000 wei
   - 退化状态：非退化（$n = 367 \ge 30$）

5. **队列 `0x8aeaca1e...->0x8876...->0x3593564c->2`**：
   - 笔数：367 笔（Revert 367 笔，Success 0 笔，Revert 率：100.0000%）
   - 交易类型：EIP-1559 (Type 2)
   - Swap Proxy：0 笔
   - Revert Gas：221,689,450,000,000 wei
   - 退化状态：非退化（$n = 367 \ge 30$）

> [!NOTE]
> 可以观察到 `0x8aeaca1e...` 分别使用 Type 0 与 Type 2 发送完全相同的 selector `0x3593564c`，其 revert 率均为 100.0000%（各 367 笔全部 revert），无任何标准 Swap 事件产生，表明该特定调用在当前链状态下属于确定性条件失败（如前置状态断言未满足）。

### 5.3 成功笔数排名前 3 队列对比（高成功率对照组）

1. **队列 `0x573a...->0x8876...->0x3593564c->2`**：
   - 笔数：1,040 笔（Revert 2 笔，Success 1,038 笔，Revert 率：0.1923%）
   - Swap Proxy：1,038 笔（与 Success 笔数 1:1 吻合）
   - 退化状态：非退化（$n = 1040 \ge 30$）

2. **队列 `0xbc7d...->0x8876...->0x3593564c->2`**：
   - 笔数：988 笔（Revert 3 笔，Success 985 笔，Revert 率：0.3036%）
   - Swap Proxy：985 笔
   - 退化状态：非退化（$n = 988 \ge 30$）

3. **极差比对意义**：
   - 同样调用 `0x8876...` 合约的 `0x3593564c` 选择器，`0x573a...` 的 Revert 率仅为 0.1923%，而 `0x8aeaca1e...` 的 Revert 率高达 100.0000%，极差达 99.8077%；
   - 这一确切数值与极差证明：**Revert 的发生机制并非源于选择器本身或目标合约接口的全局不可用，而是由具体调用者传入的动态参数、执行时机或内部断言条件严格支配**。

---

## 6. 产物交付与体积核验

### 6.1 产物文件列表
- `summary.json` (30.8 KB)：全局指标汇总与严格判定文本
- `cohorts_aggregate.json` (3.78 MB)：4,888 个调用队列的完整聚合统计
- `top12_by_count.json` (9.8 KB)：交易量前 12 队列
- `top12_by_revert.json` (9.7 KB)：Revert 笔数前 12 队列
- `target_scope_summary.json` (1.1 KB)：4 个目标合约与独立 EOA 分布
- `provenance_manifest.json` (4.9 KB)：输入数据源哈希与交叉比对记录

**产物目录总大小**：3.85 MB，严格控制在 50 MB 限制以内（实际仅占 7.7%）。
