# T062 原生代币（Native Currency 0x0）与 Wrapped WETH 物理闭环语义普查报告

## 1. 摘要与核心判据总览

本普查针对 Uniswap v4 代币图中原生代币（`0x0000000000000000000000000000000000000000`，即 `address(0)` / `ETH_ZERO_ADDR`）与封装代币 WETH（`0x0bd7d308f8e1639fab988df18a8011f41eacad73`）在池元数据、图构建、三腿套利环路闭环（Ring Closure）、报价基准代币识别以及物理结算语义进行了严格第一性原理审查。

所有结论由数据判据动态拼装，严格遵守无形容词替代计算原则与退化检测规范。

### 核心结论表

| 维度 / 判据项 | 判定值 / 状态 | 数值与差值说明 | 退化标记 (Degeneracy) |
| :--- | :--- | :--- | :--- |
| **原生 0 代币池总数** | 744 / 3413 (21.80%) | 全量 Union 3413 中 744 个池含 address(0)，全部分布于 `uniswap_v4` | 充足 (n=744 >= 5) |
| **原生 0-WETH 直连池** | 1 / 3413 | 池 ID `0x207783b4...`，费率 5 bps，tick_spacing 1，无 Hook | **DEGENERATE** (n=1 < 5，样本过小排除出总判) |
| **原生 0-USDG 池** | 31 / 3413 | 费率与 Hook 各异，USDG 地址 `0x5fc5360d...` | 充足 (n=31 >= 5) |
| **实际图拓扑三角形数** | 605 个 | 实际后端未别名（Unaliased）图，Base = `[USDG, WETH]` | 充足 (n=605 >= 5) |
| **注入别名图三角形数** | 416 个 | 注入别名（0x0 -> WETH），差值：`416 - 605 = -189` 个 | 充足 (n=416 >= 5) |
| **实际图候选三腿环路数** | 14,528 条 | 包含 6,692 条原生 0 作为中间跳（Intermediate Hop）的环路 | 充足 (n=14528 >= 5) |
| **注入别名图候选环路数** | 15,780 条 | 注入别名仿真后环路差值：`15780 - 14528 = +1252` 条 | 充足 (n=15780 >= 5) |
| **Base 报价代币包含原生 0** | 否 (`False`) | `tri_runner.rs:136` 仅配置 `[USDG, WETH]`，原生 0 无法作为始末 Base | 离散判定 (布尔值) |
| **价格等价 vs 物理闭环** | 物理不闭环 | 1 ETH = 1 WETH 仅为会计估值等价，EVM 资产底层指令不同 | 离散判定 (语义区分) |
| **执行器 / 存管证明** | `UNKNOWN` | 离线元数据无执行器字节码与链上执行收据，拒标合成 `VERIFIED` | 证明缺失，客观标留 |

---

## 2. 源代码静态证据与 SHA256 锚点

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

### 源码精确锚点 (Code Anchors)

1. **原生零地址与 WETH 定义及归一化函数**：
   - 文件：`rh_core/src/types.rs:9-23`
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

2. **状态更新中的归一化使用范围**：
   - 文件：`rh_core/src/amm_state.rs:208-211, 384-385`
   - `normalize_token_addr` 仅在 `amm_state.rs` 中用于将事件配对解析为标准定价对（价格字典键索引），**并不**在代币图构建与环路搜索中替换节点。

3. **代币图严格隔离原生代币与 WETH 节点**：
   - 文件：`rh_tri/src/graph.rs:30, 86`
   - 注释与实现明确声明：
     ```rust
     /// Native ETH (`[0u8; 20]`) and WETH are strictly treated as distinct nodes.
     /// Preserves native ETH ([0u8; 20]) and WETH as completely distinct nodes.
     ```
   - 边建图采用规范对：`let pair = TokenGraph::canonical_pair(meta.token0, meta.token1);`，保留 `[0u8; 20]` 为独立地址节点。

4. **三腿环路闭环与不相交性判据**：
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
   - 规则要求始末代币完全恒等：`tokens[0] == tokens[3]`。若以 WETH 出发而停在 原生 0，因 `b != b_end` 直接返回 `None`。

5. **执行器 Base 代币配置**：
   - 文件：`rh_engine/src/tri_runner.rs:136`
   ```rust
   bases: vec![USDG_ADDRESS, WETH_ADDRESS],
   ```
   - 原生 0 (`ETH_ZERO_ADDR`) **未**包含在 `bases` 中。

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

### 原生 0 - WETH 唯一池明细

在全量 Union 3413 中，仅存在 1 个原生 0 与 WETH 的直接流动性池：
- **池 ID**：`0x207783b44fcb4359b281e8040bf476b69cfebf1c93021a11923277ced238d1bc`
- **Venue**：`uniswap_v4`
- **Token 0**：`0x0000000000000000000000000000000000000000` (Native ETH)
- **Token 1**：`0x0bd7d308f8e1639fab988df18a8011f41eacad73` (WETH)
- **Fee**：`500` (5 bps / 0.05%)
- **Tick Spacing**：`1`
- **Hooks**：`0x0000000000000000000000000000000000000000` (无 Hook，合法未挂载)
- **USD Volume**：`$768,137.18`
- **样本充分性评估**：n=1 < 5，标记为 **DEGENERATE**，不能作为通用全链规律的充分大样本。

---

## 4. Direct AMM Swap 边与 Wrap/Unwrap 转换的严格语义区别

在 MEV 与套利图语义中，必须严格区分以下两类操作：

### 1. Direct AMM Swap 边
- **代表实体**：池 `0x207783b4...`。
- **机制**：调用 Uniswap v4 `PoolManager.swap(...)`。
- **代币损耗与滑点**：必须支付池费率（5 bps = 0.05%），受池内恒定乘积/集中流动性价格曲线与 tick 深度约束，存在价格滑点。
- **图表示**：在代币图中属于标准的有向交易边 `(Native0 <-> WETH)`。

### 2. Wrap / Unwrap 转换
- **代表实体**：Canonical WETH9 合约（`0x0bd7d3...`）。
- **机制**：
  - Wrap：向 WETH9 合约发送 ETH 原生值并调用 `deposit{value: amount}()`。
  - Unwrap：调用 WETH9 合约 `withdraw(amount)`，接收原生 ETH 返回。
- **代币损耗与滑点**：恒定 1:1 兑换，无 AMM 流动性费用（Fee = 0 bps），无价格滑点。
- **系统要求**：需要执行器（Executor）具备专门的合约适配逻辑、显式提供 `msg.value` 并在执行步骤中处理 `address(this)` 的原生余额变动。
- **图状态**：在标准的 AMM 流动性池图中**不存在**所谓的 WETH9 Wrap/Unwrap 池。若在图中虚拟插入 0 费率的 Wrap 边，必须将其明确标为**注入仿真（Injected Synthetic Edge）**，绝不可假定后端自动化具备该通路。

---

## 5. 环路闭环物理语义 vs 法币价格等价

### 1. 法币/价格等价 (Fiat Parity)
- 在会计核算与链外估值中，$1 价值的 Native ETH 恒等于 $1 价值的 WETH（`1 ETH = 1 WETH`）。
- 这种价格等价性用于折算估值与美元计价。

### 2. 物理现金闭环 (Physical Cash Closure)
- EVM 运行时对于 `0x0` 与 `WETH` 的转账机制存在底层物理隔离：
  - 原生 ETH 结算依赖 EVM 基础指令 `CALL / STATICCALL / CREATE` 并携带 `msg.value`。
  - WETH 结算依赖 ERC-20 字节码指令 `CALL` 触发 `transfer(address,uint256)` 或 `transferFrom`。
  - WETH 合约的 ERC-20 `balanceOf` 无法查询到原生 ETH；向接收方调用 ERC-20 transfer 也无法履约原生 ETH 债务。
- **结论**：若套利初始借入资产为 WETH，最终产出必须精确为 WETH；若始于 WETH 而终于 Native ETH，在未执行物理 unwrap/swap 前，该现金环路在 EVM 内存与金库层面**处于未闭合（Open Loop）状态**。

---

## 6. 拓扑乘度对比：实际后端未别名 vs 注入别名仿真

按照 `rh_tri/src/graph.rs`（排除非零 Hook、排除自环、Top-K=3）和 `rh_tri/src/cycle.rs` 规则，在 Base 设为 `[USDG, WETH]` 下对比分析：

| 拓扑指标 | 实际后端未别名 (Unaliased) | 注入别名仿真 (0x0->WETH) | 数值差值 (Aliased - Unaliased) |
| :--- | :--- | :--- | :--- |
| **采纳池子数 (Top-K=3)** | 1,940 | 1,829 | `-111` (池 `0x2077...` 退化为自环被剔除，同 pair 竞争截断) |
| **图中独立代币节点数** | 563 | 562 | `-1` (原生 0 节点被合并消除) |
| **原生 0 节点度数** | 426 条池边 | 0 | `-426` |
| **WETH 节点度数** | 308 条池边 | 644 条池边 | `+336` (原生 0 的邻居强行合并至 WETH) |
| **代币三角形数 (Triangles)** | 605 个 | 416 个 | `-189` (拓扑三角形减少 31.24%) |
| **三腿候选环路数 (Cycles)** | 14,528 条 | 15,780 条 | `+1,252` (环路数人为虚增 8.62%) |
| **原生 0 充当中间跳环路数** | 6,692 条 | 0 (已全部并入 WETH) | `-6,692` |

> **关键发现**：
> 1. 在未别名的实际后端中，原生 0 拥有 426 条池边，并且参与了 **6,692 条合法三腿环路**（例如 `WETH -> Native0 -> TokenX -> WETH`，通过池 `0x2077...` 真实完成了 AMM 兑换）。
> 2. 若粗暴地将原生 0 别名化（Aliased）为 WETH：
>    - 唯一的原生 0-WETH 直连池 `0x207783b4...` 变成了 `WETH-WETH` 自环（Self-pair），根据 `graph.rs:101-104` 被直接**排除**！
>    - 拓扑三角形从 605 减少至 416（减少 189 个）；
>    - 候选环路数由于池组合碰撞，虚增为 15,780 条（虚增 1,252 条）。这些虚增环路在链上无法物理闭环。

---

## 7. 执行器 Base 代币识别与 Net Gas 折算语义

### 1. Base 代币识别
- `rh_engine/src/tri_runner.rs:136` 仅指定了：
  ```rust
  bases: vec![USDG_ADDRESS, WETH_ADDRESS]
  ```
- 原生 0 代币**不是**配置的 Base 代币。
- 因此，任何以原生 0 作为起始和结算代币的环路（例如 `Native0 -> X -> Y -> Native0`），在 `tri_runner.rs` 中**根本不会被触发和枚举**。
- 原生 0 仅能作为两端为 USDG/WETH 的中间跳出现。

### 2. 金额单位与 Net Gas 扣减
- 在 `tri_runner.rs:284-330` 中：
  - 若 `base == USDG_ADDRESS`：按 6 位小数计算，Gas 费用按 ETH 价格换算为 USD 后转为 USDG 计价。
  - 若 `base == WETH_ADDRESS`：按 18 位小数计算，Gas 费用直接按 wei 计价（`median_gas_3leg * base_fee_wei`）。
- 若假设原生 0 为 Base：因其同为 18 位小数，Gas wei 计价公式形式相同，但由于其未在 `bases` 注册，代码中无此分支。
- **边界声明**：离线元数据中不计算任何虚构的机会 EV 或交易填充率。

---

## 8. 执行器字节码与存管证明边界

1. **执行器绑定状态**：`UNKNOWN`。
   当前离线输入（`formal-inputs.jsonl`, `tri3_focus_watchlist.json`, `source_snapshot.tar`）中，**未提供**链上执行合约字节码，亦未提供具备执行 Native ETH 存管/转账能力的合约 ABI 证明。
2. **拒绝合成 VERIFIED**：
   严格遵从原则，不可仅因元数据中包含字段名称就认定 EVM 具备该能力。在无链上存管与执行证明前，全部判定为 `UNKNOWN`。

---

## 9. 单元测试与验证命令执行记录

测试脚本：`test_t062_nativecurrency.py`

### 测试覆盖范围
1. `test_native0_valid_vs_missing_none_bool`：严格校验地址类型，阻断 None、布尔型、非法字符串。
2. `test_token_ring_identity_rejects_weth_as_native_without_conversion`：校验代币环路恒等性，拒认 WETH 为 Native 0。
3. `test_explicit_conversion_edge_requires_proof_fields_and_unknown_if_missing`：校验转换边证明字段，拒标合成 VERIFIED。
4. `test_cycle_multiplicity_exact_count_conservation`：校验全量 3413 池子集合的数学守恒。
5. `test_scenario_flip_alias_vs_noalias`：校验未别名（605 三角形/14528 环路）与别名（416 三角形/15780 环路）的翻转。
6. `test_degenerate_detection`：校验 n=1（原生 0-WETH 池）触发 DEGENERATE 标记。
7. `test_source_anchors_and_integrity`：校验内存读取与源码锚点完整性。
8. `test_dynamic_verdicts_no_hardcoded_conclusions`：校验判据字符串动态装配。

### 运行输出
```text
$ python3 test_t062_nativecurrency.py
........
----------------------------------------------------------------------
Ran 8 tests in 0.049s

OK
```
测试结果：8/8 全部通过，执行耗时 0.049 秒。
