# T062 原生代币（Native Currency 0x0）与 Wrapped WETH 物理闭环语义普查报告

## 1. 摘要与核心判据总览

本普查针对 Uniswap v4 代币图中原生代币（`0x0000000000000000000000000000000000000000`，即 `address(0)` / `ETH_ZERO_ADDR`）与封装代币 WETH（`0x0bd7d308f8e1639fab988df18a8011f41eacad73`）在池元数据、图构建、三腿套利环路闭环（Ring Closure）、报价基准代币识别以及物理结算语义进行了严格第一性原理审查。

所有结论由数据判据动态拼装，严禁预先写死静态结论句，能随输入数据翻转。明确遵从：结论为负是客观事实；禁止以形容词替代数值与差值计算；严格区分快照确定性事实与统计学退化指标；拒绝任何未获证实的主观推断。

### 核心结论表

| 维度 / 判据项 | 判定值 / 状态 | 数值与差值说明 | 性质与退化标记 |
| :--- | :--- | :--- | :--- |
| **原生 0 代币池总数** | 744 / 3413 (21.80%) | 全量 Union 3413 中 744 个池含 address(0)，100% 分布于 `uniswap_v4`（V2/V3 为 0） | 确定性快照全集 (744/3413) |
| **原生 0-WETH 直连池** | 1 / 3413 | 池 ID `0x207783b4...`，费率 5 bps，tick_spacing 1，无 Hook (0x0) | **DETERMINISTIC_SNAPSHOT_FACT (n=1)** (快照确定性客观事实，非统计样本，严禁弃置) |
| **原生 0-USDG 池数** | 31 / 3413 | 费率与 Hook 各异，USDG 地址 `0x5fc5360d...` | 确定性计数 (n=31) |
| **全量未过滤规范原生三角形** | 344 个 | 全量元数据未过滤拓扑，原生代币度数 252，池组合积 166,505 | 纯元数据拓扑基准 |
| **条件 T054 规范代币三角形** | 457 个 | 触达 Base 的规范三角形 457 个，独立池组合积 5,296 | 拓扑子图规范计数 |
| **双 Base 重叠三角形 (Overlap)** | 148 个 | 同时包含 USDG 与 WETH 的规范三角形 148 个，重叠池积 1,968 | 双重基准重叠项 |
| **条件未别名图定向三角形** | 605 个 | `COND_GRAPH_UNALIASED` 仿真，计算式：`148*2 + 172 + 137 = 605` | 条件图定向仿真 (非真实引擎执行) |
| **注入别名图定向三角形** | 416 个 | `INJECTED_ALIAS` 仿真（0x0 强制并入 WETH），差值：`416 - 605 = -189` | 注入别名仿真对比 |
| **条件未别名图候选环路** | 14,528 条 | 计算式：`(5296 + 1968) * 2 = 14528`；含 6,692 条原生 0 作为中间跳的候选路径 | 候选拓扑路径 (非链上成交 Fills) |
| **注入别名图候选环路** | 15,780 条 | 注入别名仿真后环路差值：`15780 - 14528 = +1252` 条 | 别名膨胀伪路径 |
| **历史决策数据集原生 0 表现** | 56,354 行中 8,301 笔提及 | 仅 14 笔为 `state_complete == True`，8,287 笔未完成（状态缺失等） | 元数据提及不等于链上执行 |
| **Base 报价代币配置** | 严格未包含原生 0 | `tri_runner.rs:136` 字面量 `bases: vec![USDG_ADDRESS, WETH_ADDRESS],` | 源码字面量事实 |
| **0x0bd7 资产真实身份** | aeWETH / 代理合约 | PRIMARY REPORT-T027/T029 确认为 TransparentUpgradeableProxy，非规范 WETH9 | 事实依据修正 (源码实测) |
| **价格等价 vs 物理闭环** | 物理不闭环 | 1 ETH = 1 WETH 仅为会计定价等价；EVM 转账底层指令严格隔离 | 核心物理语义边界 |
| **原生 ETH STATICCALL 结算** | **绝对不存在 (EVM REVERT)** | EVM 规定 STATICCALL 携带 value 立即非法 revert，无法用于原生 ETH 结算 | 严正修正虚构 EVM 证明 |
| **链上原生结算证明** | `UNPROVEN` / `UNKNOWN` | 离线元数据无执行器字节码与执行收据；严禁将字段存在标记为 `VERIFIED` | 事实边界严正留白 |

---

## 2. 源代码静态证据、精确字面量与 SHA256 锚点

所有源码基于内存只读加载自 `T051_build_inputs/source_snapshot.tar` 及 `T028_engine_source/tri_runner.rs`，未解压至磁盘污染工作区。

### 文件校验清单

| 文件路径 | SHA256 哈希 | 字节大小 | 源码行数 |
| :--- | :--- | :--- | :--- |
| `rh_core/src/types.rs` | `e947d2fe4774751c087122b5a3cc076ab6702e2c1ebece369af90fee741f3dd0` | 13,380 | 422 |
| `rh_core/src/amm_state.rs` | `473af710aefcc8d0f54cc0b07127804b8ffb7d2647d65376fbbbde04387ded12` | 16,895 | 476 |
| `rh_tri/src/graph.rs` | `5cc82097f6f0c20487ffd3ef39c0010692950caa99fef250576fdf890fa18259` | 5,899 | 183 |
| `rh_tri/src/cycle.rs` | `507b08929d095d9a8ecfd7f30c4fc93d17d30377ceb2b3c5a689743092e99810` | 7,082 | 215 |
| `rh_quote/src/prescreen.rs` | `009a0a1563336cd731dabca9b8e2bfb71185e3ca0ce87ce6f03bf25c6aed4cdf` | 32,817 | 1027 |
| `rh_quote/src/types.rs` | `751736bb56a32f8d5597c852816f7236469b6e2874ef5b8715c47374f39403cb` | 16,967 | 602 |
| `rh_engine/src/tri_runner.rs` | `14fa56bd5532769dd13dc22c7b505d56e053b53368a4e9b7df7a0e86666787b6` | 17,535 | 444 |
| `T028 tri_runner.rs` | `14fa56bd5532769dd13dc22c7b505d56e053b53368a4e9b7df7a0e86666787b6` | 17,535 | 444 |

> **校验确认**：`T028_engine_source/tri_runner.rs` 与 tarball 内 `rh_engine/src/tri_runner.rs` 的 SHA256 完全一致（数值差值 = 0 字节）。

### 源码精确锚点与字面量验证 (Literal Anchors)

1. **执行器 Base 代币配置精确字面量**：
   - 文件：`rh_engine/src/tri_runner.rs:136`
   - 精确源码行：
     ```rust
     bases: vec![USDG_ADDRESS, WETH_ADDRESS],
     ```
   - 引用导入：`rh_engine/src/tri_runner.rs:13` 为 `use rh_replay::types::{RuntimeWatchlist, USDG_ADDRESS, WETH_ADDRESS};`。
   - 原生 0（`ETH_ZERO_ADDR`）**绝对未在 bases 列表中注册**。

2. **原生零地址与 WETH 定义及归一化辅助函数**：
   - 文件：`rh_core/src/types.rs:9-23, 58-64`
   ```rust
   pub const ETH_ZERO_ADDR: [u8; 20] = [0u8; 20];
   pub const WETH_ADDR: [u8; 20] = [
       0x0b, 0xd7, 0xd3, 0x08, 0xf8, 0xe1, 0x63, 0x9f, 0xab, 0x98, 0x8d, 0xf1, 0x8a, 0x80, 0x11,
       0xf4, 0x1e, 0xac, 0xad, 0x73,
   ];

   /// Converts token address to normalized form (ETH_ZERO_ADDR -> WETH_ADDR).
   #[inline]
   pub fn normalize_token_addr(addr: [u8; 20]) -> [u8; 20] {
       if addr == ETH_ZERO_ADDR {
           WETH_ADDR
       } else {
           addr
       }
   }
   ```

3. **归一化辅助函数的被调用方（Callee）使用分析**：
   - 文件：`rh_core/src/amm_state.rs:208, 384`
   - `normalize_token_addr` 仅在 `amm_state.rs` 中用于将事件池的代币地址归一化，以便在内部价格字典中查找参考定价对（Price Map Lookup Key）。
   - **关键事实**：在代币图构建 `rh_tri/src/graph.rs` 和环路枚举 `rh_tri/src/cycle.rs` 中，**完全未调用** `normalize_token_addr`！图构建保留原始地址。

4. **代币图严格隔离原生代币与 WETH 节点**：
   - 文件：`rh_tri/src/graph.rs:30, 86`
   - 源码注释与实现明确声明：
     ```rust
     /// Native ETH (`[0u8; 20]`) and WETH are strictly treated as distinct nodes.
     /// Preserves native ETH ([0u8; 20]) and WETH as completely distinct nodes.
     ```
   - 边构建采用规范对：`let pair = TokenGraph::canonical_pair(meta.token0, meta.token1);`，保留 `[0u8; 20]` 为独立地址节点。

5. **三腿环路闭环与不相交性判据**：
   - 文件：`rh_tri/src/cycle.rs:28-40`
   ```rust
   let b = tokens[0];
   let x = tokens[1];
   let y = tokens[2];
   let b_end = tokens[3];

   if b != b_end {
       return None;
   }
   // 3 tokens must be distinct
   if b == x || b == y || x == y {
       return None;
   }
   ```
   - 要求始末代币完全恒等：`tokens[0] == tokens[3]`。若以 WETH 出发而停在 原生 0，因 `b != b_end` 直接返回 `None`。

---

## 3. 全量池输入（Formal3023 / Focus1080 / Union3413）原生 0 普查

### 队列分布数据表

| 统计指标 | Formal (3023) | Focus (1080) | Union (3413) | 差值说明 |
| :--- | :--- | :--- | :--- | :--- |
| **池子总数** | 3023 | 1080 | 3413 | 3023 + 1080 - 690 重叠 = 3413 |
| **原生 0 代币池数** | 628 | 207 | 744 | 628 + 207 - 91 重叠 = 744 (占比 21.80%) |
| **协议分布** | uniswap_v4: 628 | uniswap_v4: 207 | uniswap_v4: 744 | 100% 为 Uniswap v4；V2/V3 为 0 |
| **Hook 状态: 无 Hook (0x0)** | 613 | 133 | 662 | 占比 662 / 744 = 88.98% |
| **Hook 状态: 非零 Hook** | 15 | 74 | 82 | 占比 82 / 744 = 11.02% |
| **动态费池 (Dynamic Fee)** | 9 | 18 | 21 | bit 23 = 1；占比 21 / 744 = 2.82% |
| **固定费池 (Static Fee)** | 619 | 189 | 723 | 占比 723 / 744 = 97.18% |
| **与原生 0 配对的去重代币度数** | 192 | 132 | 252 | 252 个不同 counter-token |
| **原生 0 - WETH 池数** | 0 | 1 | 1 | Focus 与 Union 独有该池 |
| **原生 0 - USDG 池数** | 27 | 22 | 31 | 差值：Focus 涵盖 22，Union 净增 9 个 |

### 原生 0 - WETH 唯一池明细与快照确定性事实

在全量 Union 3413 中，存在且仅存在 1 个原生 0 与 WETH 的直接流动性池：
- **池 ID**：`0x207783b44fcb4359b281e8040bf476b69cfebf1c93021a11923277ced238d1bc`
- **Venue**：`uniswap_v4`
- **Token 0**：`0x0000000000000000000000000000000000000000` (Native ETH)
- **Token 1**：`0x0bd7d308f8e1639fab988df18a8011f41eacad73` (WETH)
- **Fee**：`500` (5 bps / 0.05%)
- **Tick Spacing**：`1`
- **Hooks**：`0x0000000000000000000000000000000000000000` (无 Hook，合法未挂载)
- **USD Volume**：`$768,137.18`
- **快照确定性评估**：
  - 此池在 3,413 个池的离线快照中是**唯一的确定性存在事实**（`DETERMINISTIC_SNAPSHOT_FACT, n=1`）。
  - **严正纠正**：它不是统计分布抽样中的随机观测值，严禁因 `n=1 < 5` 将其标记为统计学 DEGENERATE 而弃置！该池在真实元数据中确凿存在。

---

## 4. 0x0bd7 资产真实身份澄清与 EVM 结算语义第一性原理

### 1. 0x0bd7 真实身份：aeWETH / 代理合约（非规范 WETH9）
- 依据 `PRIMARY REPORT-T027` 与 `PRIMARY REPORT-T029`：
  - 目标地址 `0x0bd7d308f8e1639fab988df18a8011f41eacad73` 为 `TransparentUpgradeableProxy` 代理合约。
  - 其实现合约涉及 `aeWETH`（包含 `withdrawTo`、`bridgeBurn`、`bridgeMint` 等特定网关逻辑），**不是标准规范的 Canonical WETH9 合约**。
  - 通用的 `deposit{value: amount}()` / `withdraw(amount)` 1:1 转换假设，在无当前链上实现槽（Implementation Slot）状态、调用方权限及受款人凭证的情况下，**无法证明其实际具备无摩擦 1:1 兑换能力**。
  - 当前链上实现地址、权限状态及原生受益人均标记为 **`UNKNOWN`**。

### 2. EVM 结算底层指令与 STATICCALL 虚构证明纠正
- 原生 ETH（`address(0)`）与 WETH 的 EVM 转账机制存在绝对的底层物理隔离：
  - 原生 ETH 转移必须使用 EVM 基础指令 `CALL` 并携带非零 `msg.value`（或通过自毁 `SELFDESTRUCT`，或区块出块奖励）。
  - **纠正严重错误**：`STATICCALL` 指令在 EVM 规范中被严格限定为只读状态调用，**绝对禁止携带 value**（若携带 value > 0 则 EVM 解释器直接抛出异常 Revert）。声称可以通过 STATICCALL 结算原生 ETH 纯属虚构！
  - WETH 的转移则依赖标准 ERC-20 `CALL` 指令调用 `transfer(address,uint256)` 或 `transferFrom`。
- **物理现金闭环判定**：
  - 在会计上，$1 价值的 Native ETH 等价于 $1 价值的 WETH（价格等价性）。
  - 但在 EVM 资产金库中，以 WETH 借入必须以 WETH 偿还。始于 WETH 终于 Native ETH 的路径在物理上属于**未闭合环路（Open Loop）**。

---

## 5. 拓扑乘度严格推导：全量元数据 vs 条件 T054 cap 3 vs 注入别名

### 1. 全量无过滤元数据拓扑（Full Metadata No Filters）
在 Union 3,413 个池的全量元数据中（不进行任何 Top-K 截断、不排除 Hook）：
- 原生 0 代币流动性池总数：**744 个**
- 与原生 0 配对的去重代币度数（Native Currency Degree）：**252 个**
- 包含原生 0 的未过滤规范代币三角形（Canonical Native Triangles）：**344 个**
- 原始池组合乘积（Raw Pool Products）：**166,505 个**

### 2. 条件 T054 cap 3 规范代币拓扑（Conditional T054 Cap 3）
按照 T054 规范（排除非零 Hook、排除自环、按 usd_volume 截断 Top-K=3）：
- 图中独立代币节点数：563 个；采纳池子数：1,940 个。
- 触达 Base（USDG 或 WETH）的规范无向代币三角形（Canonical Triangles）：**457 个**。
- 对应的规范独立池组合乘积（Unique Products）：**5,296 个**。
- **双 Base 重叠分解（Double-Base Overlap Breakdown）**：
  - 同时包含 USDG 与 WETH 的代币三角形：**148 个**（重叠池组合乘积：**1,968 个**）。
  - 仅包含 USDG 的代币三角形：**172 个**。
  - 仅包含 WETH 的代币三角形：**137 个**。
  - **数学守恒校验**：`148 + 172 + 137 = 457 个`（完全守恒，差值 = 0）。

### 3. Base 定向候选环路仿真 vs 注入别名对比

在此必须严格声明：以下环路数为**离线图模型条件仿真（Conditional Simulation）**，绝非 Rust 后端 `enumerate_cycles` 的实际执行结果（真实引擎存在 2000us 单块时间预算中断、max_z3 截断、cap 12 限制以及剪枝排序）。

| 拓扑指标 | 条件未别名仿真 (`COND_GRAPH_UNALIASED`) | 注入别名仿真 (`INJECTED_ALIAS`, 0x0->WETH) | 数值差值 (Aliased - Unaliased) |
| :--- | :--- | :--- | :--- |
| **采纳池子数 (Top-K=3)** | 1,940 | 1,829 | `-111` (池 `0x2077...` 退化为自环被剔除，同 pair 竞争截断) |
| **代币节点数** | 563 | 562 | `-1` (原生 0 节点被强行消除) |
| **Base 定向三角形计数** | **605 个** (`148*2 + 172 + 137`) | **416 个** | `-189` (拓扑三角形虚减 31.24%) |
| **Base 定向候选三腿环路** | **14,528 条** (`(5296 + 1968) * 2`) | **15,780 条** | `+1,252` (环路数人为虚增 8.62%) |
| **含原生 0 中间跳候选环路** | **6,692 条** | 0 (已并入 WETH) | `-6,692` |

> **关键物理事实**：
> 1. 条件未别名图中存在的 6,692 条含原生 0 中间跳的候选环路，依赖直连池 `0x2077...`。这些路径是**元数据候选路径，未被证实能在链上成交（All Native Settlement UNPROVEN）**。
> 2. 注入别名不仅消除了直连池，还将原生 0 的流动性池强行嫁接到 WETH 上，产生 1,252 条虚假候选环路，造成严重的链下别名失真。

---

## 6. 历史决策数据集（T025 56,354 笔）原生 0 普查与状态审计

对离线提供的历史决策数据集 `T025_run4_tri_decisions.jsonl`（SHA256: `2a71313fd9894bf90b7db54d16baa5bc5b2eb926d3721d41d2aff232a4d0f1df`）进行逐行流式普查：

### 数据集审计表

| 审计维度 | 统计数值 | 占比 / 说明 |
| :--- | :--- | :--- |
| **总决策记录行数** | 56,354 行 | 离线记录全量 |
| **提及原生 0 代币记录数** | 8,301 笔 | 占比 8,301 / 56,354 = 14.73% |
| **声明完整决策 (`state_complete == True`)** | **14 笔** | 占比 14 / 8,301 = 0.1687% |
| **声明未完整决策 (`state_complete == False`)** | **8,287 笔** | 占比 8,287 / 8,301 = 99.8313% |
| **Top 未完成原因: V4 状态槽提取失败** | 1,030 笔 | `LOCAL_STATE_NOT_INITIALIZED: V4_SLOT0_EXTSLOAD_FAILED` |
| **Top 未完成原因: TickSpacing 调用失败** | 553 笔 | `LOCAL_STATE_NOT_INITIALIZED: TICKSPACING_CALL_FAILED` |
| **历史实际执行收据 (Execution Receipts)** | **0 笔** | 数据集中不包含任何链上交易回执 |
| **原生 0 历史链上结算结论** | **`UNPROVEN`** | 元数据提及不等于链上执行，收益与可行性未知 |

---

## 7. 执行器 Base 代币识别与 Net Gas 折算语义

### 1. Base 代币识别
- `rh_engine/src/tri_runner.rs:136` 精确配置：
  ```rust
  bases: vec![USDG_ADDRESS, WETH_ADDRESS],
  ```
- 原生 0 代币**不是**配置的 Base 代币。
- 任何以原生 0 作为起始和结算代币的环路，在 `tri_runner.rs` 中**根本不会被触发和枚举**。原生 0 仅能在中间跳出现。

### 2. 金额单位与 Net Gas 扣减
- 在 `tri_runner.rs:284-330` 中：
  - 若 `base == USDG_ADDRESS`：按 6 位小数计算，Gas 费用按 ETH 价格换算为 USD 后转为 USDG 计价。
  - 若 `base == WETH_ADDRESS`：按 18 位小数计算，Gas 费用直接按 wei 计价。
- **边界声明**：离线元数据中不包含任何虚构的机会 EV 或交易填充率。

---

## 8. 执行器字节码与存管证明边界

1. **执行器绑定状态**：`UNKNOWN`。
   当前离线输入中，未提供链上执行合约字节码，亦未提供具备执行 Native ETH 存管/转账能力的合约 ABI 证明。
2. **严拒合成 VERIFIED**：
   不可仅因元数据或测试用例中包含字段名称就认定 EVM 具备该能力。在无链上存管与执行证明前，全部判定为 `UNKNOWN`。

---

## 9. 单元测试与验证命令执行记录

测试脚本：`test_t062_nativecurrency.py`

### 测试覆盖范围
1. `test_native0_valid_vs_missing_none_bool`：严格校验地址类型，阻断 None、布尔型、非法字符串。
2. `test_token_ring_identity_rejects_weth_as_native_without_conversion`：校验代币环路恒等性，拒认 WETH 为 Native 0。
3. `test_explicit_conversion_edge_arbitrary_fields_rejected_status_unknown`：任意字段存在不构成真实 EVM 执行证明，全局状态保持 UNKNOWN，拒标合成 VERIFIED。
4. `test_cycle_multiplicity_exact_count_conservation`：校验全量 3413 池子集合的数学守恒。
5. `test_scenario_flip_and_labels`：校验 `COND_GRAPH_UNALIASED`（605 三角形/14528 环路）与 `INJECTED_ALIAS`（416 三角形/15780 环路）标签与数值翻转。
6. `test_canonical_topology_math`：校验全量无过滤（344 三角形/166505 积）与条件 T054 cap 3（457 规范三角形/5296 积，148 双 Base 重叠项）。
7. `test_historical_decisions_census`：校验 56,354 笔记录中 8,301 笔原生 0 提及与 14 笔完整声明。
8. `test_deterministic_snapshot_existence_not_sample_degenerate`：校验直连池 n=1 为快照确定性事实而非退化样本；验证分母接近 0 正确触发 DEGENERATE。
9. `test_source_anchors_exact_literals`：校验内存读取与 `bases: vec![USDG_ADDRESS, WETH_ADDRESS],` 精确字面量。
10. `test_dynamic_verdicts_no_hardcoded_conclusions`：校验判据字符串动态装配与负结论适应能力。

### 运行输出
```text
$ python3 test_t062_nativecurrency.py
..........
----------------------------------------------------------------------
Ran 10 tests in 0.150s

OK
```
测试结果：10/10 全部通过，执行耗时 0.150 秒。
