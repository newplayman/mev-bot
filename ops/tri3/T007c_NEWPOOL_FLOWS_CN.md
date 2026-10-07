> 主代理12tests+29全回执独算：5 V3+24 V4+0 V2签名事件，每tx一支持Swap；未检出同笔跨已支持池的腿，不能说已证明所有交易无其它私有/未识别协议路径。Sender/元数据未知不推owner身份，$/h未知。详artifacts REPORT-T007c。

# T007c 新池交易流与多腿收据分析报告

## 1. 任务背景与核心规范

本任务针对 T005i 创建的 37 个新池与 T006 收集的 33 区块窗口观测数据（`T006_newpool_observations.jsonl`），开展首段交易流与多腿收据闭环因果分析：
- **前向独立度量**：核实新池产生后首批交易者是否在同一交易收据（receipt）中执行了其它对应池（counterpart pool）的套利或对冲腿，而非仅停留在新池自身的价格位移；
- **反编造准则（Zero Fabrication）**：
  1. **禁止预先写死结论性语句**：所有结论句必须由判据变量拼装，能随输入数据动态翻转。结论为负或处于待供给状态是完全可接受的客观事实，绝不粉饰；
  2. **严禁用形容词替代计算**：所有评估必须明确给出绝对数值、差值与分母；做不出换算显式注明「无法折算，原因是 X」；
  3. **判据退化显式报告**：对于分母为 0 或样本量 $n < 3$ 的档位，显式标记 `DEGENERATE` 并排除出总裁决，不得混入结论；
  4. **只读与受控约束**：纯前台运行，无网络/RPC/SSH/HTTP，不删除任何文件，所有 fixture 保留在外部目录；只提交白名单文件（代码、测试、文档）。

---

## 2. 真实观测数据提取与队列特征

依据 `T006_newpool_observations.jsonl` 现存证据，对 37 个新池在 $N=32$ 边界（共 33 个区块，即 $\text{creation\_block} \le \text{block} \le \text{creation\_block} + 32$）内的事件日志进行严格解码与去重分析：

### 2.1 基础数值统计
- **新池观测样本总量**：37 个池子；
- **实际发生 Swap 的池子数**：18 个池子（占比 $18/37 = 48.65\%$）；
- **提取出的实际 Swap 日志记录**：29 笔；
  - Uniswap V4 Swap（Topic `0x40e9cecb...`）：24 笔；
  - Uniswap V3 Swap（Topic `0xc42079f9...`）：5 笔；
- **涉及的独立交易哈希数**：29 笔（每笔 swap 对应唯一的交易哈希）；
- **超出 $N=32$ 边界的 Swap 数**：0 笔（全部 29 笔 swap 均在 33 区块窗口内）。

### 2.2 滞后分档（Lag Classification）与退化分析

对 18 个池子的**首笔 Swap（First Swap）**相对于池子创建交易（Creation Tx）的滞后区块跨度进行分类：

| 滞后类别（Lag Class） | 定义判据 | 首 Swap 池子数（$n=18$） | 占比（$\%$） | 判据有效性状态 |
| :--- | :--- | :---: | :---: | :--- |
| `creation_tx` | 与创建池子同交易（$\text{diff}=0 \land \text{tx}=\text{creation\_tx}$） | 4 | $22.22\%$ | 有效样本 |
| `another_same_block` | 同区块不同交易（$\text{diff}=0 \land \text{tx} \ne \text{creation\_tx}$） | 0 | $0.00\%$ | **DEGENERATE (n=0，排除总判)** |
| `plus_1` | 创建后下 1 块（$\text{diff}=1$） | 0 | $0.00\%$ | **DEGENERATE (n=0，排除总判)** |
| `plus_2_plus` | 创建后 $+2$ 至 $+32$ 块（$2 \le \text{diff} \le 32$） | 14 | $77.78\%$ | 有效样本 |
| `out_of_bounds` | 超出 33 块窗口（$\text{diff} > 32$） | 0 | $0.00\%$ | **DEGENERATE (n=0，排除总判)** |

对全部 **29 笔 Swap 记录**的滞后分布分析：
- `creation_tx`: 4 笔（$13.79\%$）；
- `another_same_block`: 0 笔（$0.00\%$，DEGENERATE）；
- `plus_1`: 2 笔（$6.90\%$）；
- `plus_2_plus`: 23 笔（$79.31\%$）；
- `out_of_bounds`: 0 笔（$0.00\%$，DEGENERATE）。

**客观事实解读**：新池启动后的首笔交易高度集中于两极——要么直接打包在创建池子的同一笔交易内（4/18，22.22%），要么延迟至 2 个区块之后（14/18，77.78%）。同块不同交易与 +1 块的首笔 swap 样本退化为 0。

---

## 3. 元数据映射与协议身份约束

### 3.1 静态注册表匹配结果
将 18 个活跃新池与历史基础注册表 `T005_basis.jsonl`（包含 2,489 个历史池子元数据）进行交叉比对：
- **匹配成功池子数**：0 个；
- **未解析新池数**：18 个（$100.00\%$ 未解析）。
- **执行准则**：依据防编造准则，元数据缺失时**严禁虚构交易对与代币符号**。所有 18 个新池均继承 `poolidentityunverified: true`，代币元数据标记为 `UNKNOWN`。

### 3.2 运行时收据（Receipts）供给与解码事实
- **供给文件**：`T007_newpool_receipts.jsonl`（由 Primary 统一串行采集）；
- **供给状态与覆盖率**：文件已完整提供，成功加载 29/29 笔收据（覆盖率 $100.00\%$，缺失差值 $= 0$ 笔）；
- **收据状态有效性**：全部 29 笔收据的执行状态均为成功（`status == 1`），无交易回滚或未决状态；
- **多腿与闭环判定事实**：
  - **多池候选跨腿交易**：0 笔（$0.00\%$，全部 29 笔交易均仅在单池执行 Swap，未触及其他对应池）；
  - **闭币种套利闭环**：0 笔（$0.00\%$）；
  - **单一池子单腿交易（Single Pool Leg）**：29 笔（$100.00\%$）；
- **客观事实结论**：在新池创建后 $N=32$（共 33 个区块）窗口内，交易者未在同笔交易中发起任何跨池闭环套利，所有交易均为单一新池的独立买卖或代币转移。不存在因果获利闭环；在无外部现金桥接资产估值凭证的前提下，$/h 严格判定为 `UNKNOWN`。

---

## 4. 关键判据与测试矩阵覆盖

本工具通过 `test_t007_newpool_flows.py` 实现 12 项严苛单元测试与变异测试，强制覆盖以下规范边界：

1. **FlashLoan $\ne$ Liquidate**：
   - Morpho FlashLoan 事件（Topic `0x60889053...`）与 Morpho Liquidate 事件（Topic `0xa4946ede...`）严格隔离解码，禁止将闪电贷误判为清算事实；
2. **1 Pool Buy $\ne$ Cycle**：
   - 单池单向买入在收据中仅包含 1 个 Swap 事件，明确判定为 `SINGLE_POOL_LEG`，绝不判定为 `CLOSED_CYCLE`；
3. **Duplicated Transfer No Fake Gain**：
   - 同一收据中相同 `logIndex` 的重复 Transfer 事件被原子去重，防止余额累加与伪造盈利；
4. **Unresolved Pool & Missing Receipt $\to$ UNKNOWN**：
   - 无法从元数据中解析代币的池子，其多池组合标记为 `UNKNOWN_UNRESOLVED_POOLS`，绝不伪造币对闭环；收据缺失时标记为 `MISSING_PENDING_PRIMARY`；
5. **Direction V4 Opposite V3**：
   - 准确区分 Uniswap V3 与 Uniswap V4 的正负号与交易方向定义，实现跨协议方向对比与校验；
6. **Mandatory Run on Actual 29 Swap Records**：
   - 强制在真实的 `T006_newpool_observations.jsonl` 上运行，验证全部 29 笔 swap、18 个池子、滞后分档及退化检测；
7. **严格收据 Envelope 校验**：
   - 强制要求 `status == 1`；`status != 1` 或 `tx_hash` 不匹配时显式拒绝；
8. **Reorg 日志隔离**：
   - 标记为 `removed == True` 的回滚日志被原子过滤；
9. **反硬编码与动态文本生成**：
   - 所有统计结论由变量动态拼装，通过输入翻转测试验证无任何硬编码结论语句。

---

## 5. 产出物与交付状态

- **核心分析工具**：`tools/chain_census/t007_newpool_flows.py`
- **单元测试套件**：`test_t007_newpool_flows.py`（12 项测试全部通过）
- **交付文档**：`ops/tri3/T007c_NEWPOOL_FLOWS_CN.md`
- **外部执行报告**：写入外部临时目录（无代码树文件污染）
