# T007n 报价预估与无签名模拟原生出金差异归因及全标识人口普查报告

## 1. 执行准则与方法论原则

本普查报告立足于事实驱动与第一性原理，严格遵循以下工程与统计规范：
1. **结论由判据变量装配，严禁写死结论**：所有判定（如门禁状态、Calldata 篡改、差异幅度）均由底层布尔变量与定量差值动态装配，随输入数据翻转而翻转；明确告知「结论为负是可接受、甚至预期的结果，不要粉饰」。
2. **禁止用形容词替代计算**：所有定性陈述均紧随具体数值与绝对/相对差值；凡无法折算的因果归因（如对手抢跑、Hook额外抽税），必须明确声明「无法折算，原因是缺少同区块竞品交易的链上 Trace 与 Mempool 记录，严禁无证据归因」。
3. **判据退化自检与隔离**：分母接近 0 或某档样本量 $n < 5$ 时显式标记 `DEGENERATE` 并从总裁决中隔离，严禁污染整体评估。
4. **互斥时间线隔离（q+1 与 q+2 互斥不得累加）**：Offset +1 与 Offset +2 代表两个互斥的无签名反事实模拟分支，其原生出金与条件 USD 估值各自独立核算，严禁进行跨 Offset 累加。
5. **零信任全标识与底层真实性约束**：
   - 已知执行器地址严格锁定为 `0x742a5a4734c8fd002c7d0a4a6c868873cb34718d`。
   - 双 RPC 状态（`eth_call.ok` 与 `debug_trace_call.ok`）必须精确为 `True`。
   - 事件日志严格校验：Topic0 必须精确匹配；索引地址 Topic1 与 Topic2 必须满足高位 12 字节严格零填充；数据区必须为完整的 4 个 32 字节字，Direction 满足高位 31 字节严格零填充；`amountIn` 与 `minProfit` 根据 9c 合约实际源码定义为 `uint256`（允许大于 128 位）。
   - 严禁盲信外层标注的 profit 字段，若缺失 Raw Log 或字段与 Plan 声明不符，必须归入 `UNKNOWN`，严禁计入出金。
   - 彻底废除 `DEFAULT_DECIMALS` 默认字典与 `refUSD1`/`0` 假设。若代币未在配置中声明精度或价格，标记为无法折算并置入 `UNKNOWN`。

---

## 2. 真实 9c 源码与采集器底层结构核验

在执行数据对比前，直接核验底层代码与只读证据链条，杜绝凭空推测：

### 2.1 合约实现核验（ArbExecutorV2.sol）
- **文件路径**: 主仓库只读源码或产物目录 `primary_9c_ArbExecutorV2.sol`（注：节点源码 tar 包 `node-source-9c6884f0f1c923ffa84c197da8913b9856125939.tar.gz` 内不含 contracts 目录，合约来自主仓库 git show 与只读产物副本）。
- **SHA-256 校验和**: `1ea5f71b909ffb7a855c8cf435dbe607a64befcafa5a2eba78dcc36e6f9b86bd`
- **源码关键区间 (Spans)**:
  - **行 411**: `uint256 balanceBefore = _balanceOf(plan.tokenQuote);`
  - **行 419**: `IMorphoBlue(MORPHO_BLUE).flashLoan(flashToken, plan.amountIn, abi.encode(plan));`
  - **行 422**: `uint256 balanceAfter = _balanceOf(plan.tokenQuote);`
  - **行 423**: `require(balanceAfter >= balanceBefore + plan.minProfit, "INSUFFICIENT_PROFIT");`
  - **行 426**: `uint256 realizedProfit = balanceAfter - balanceBefore;`
  - **行 427 - 434**:
    ```solidity
    emit ArbExecuted(
        plan.tokenQuote,
        plan.tokenBase,
        plan.direction,
        plan.amountIn,
        plan.minProfit,
        realizedProfit
    );
    ```
- **出金性质第一性原理界定**:
  - `realizedProfit` 严格为归还闪电贷本金之后（minus loan principal）的合约内代币余额差值（`balanceAfter - balanceBefore`）。
  - **非现金声明与未认证警告**：该事件为 `eth_call` 无签名状态模拟中释放的计数器整数（event-declared integer）；链上部署字节码未经形式化独立认证（deployment bytecode not independent attested）。**严禁将此事件输出解读为已入账之真实现金**。

### 2.2 仿真采集器与 Calldata 审计（shadow_candidate_fillsim.py）
- **文件路径**: `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/p4/T018-logs/shadow_candidate_fillsim.py`
- **SHA-256 校验和**: `0fe077198e1fa9125dc88dd080395c0bcef6ba1453deba7652df10a54cd962f8`
- **重放方法论**: 采用 `requireCanonical: True` 块头对齐重放，直接透传 candidate 行记录的 `calldata`。
- **Calldata 篡改核验与 ABI 差异说明**:
  - 全量 104 次重放仿真中，`calldata_mutations_by_collector = 0`（篡改量精确为 0）。
  - 候选构建 Calldata 选择器为 `0x38c73b70`（`executeArbGuarded`，实际长度 1802/2058/2314 字符，包含 PoolGuard 校验）。
  - 模拟辅助 Calldata 选择器为 `0x5e24f239`（`executeArb`，实际长度 906/1034/1162/1418 字符，无 Guard 裸调用）。
  - 二者为完全不同的 ABI 定义与参数布局，无法且不应按字（word-by-word）进行差分比较；104 次重放仿真全部实际采用了保护态的 `0x38c73b70`。

---

## 3. 全量数据一致性与覆盖度审计

### 3.1 真实文件 SHA-256 清单
| 文件名 / 路径 | SHA-256 校验和 | 状态 |
| :--- | :--- | :--- |
| `primary_9c_ArbExecutorV2.sol` | `1ea5f71b909ffb7a855c8cf435dbe607a64befcafa5a2eba78dcc36e6f9b86bd` | 一致 (只读) |
| `primary_contract_profit_spans.json` | `5c58efa378e976def84b877e5212bf924511767b43bde0d4d342f75a7d038b99` | 一致 (只读未覆写) |
| `primary_largest_quote_differences.json` | `472c22497265b025162ba8d0f63965e3b17a28a80219ec03517c1f41dec07304` | 一致 (只读未覆写) |
| `shadow_candidate_fillsim.py` | `0fe077198e1fa9125dc88dd080395c0bcef6ba1453deba7652df10a54cd962f8` | 一致 |
| `plan_config.json` | `bde4fd80e964a9c048f02768b24af46d63fb7a036fdea0dadeda9df09551f6ba` | 一致 |
| `shadow_candidates.jsonl` | `896deae40c2ce9504d4ab422ca9eec70cb04b20b1d62631bbad00588ca16eb68` | 一致 |
| `fillsim.jsonl` | `6f58056ee41a2bf5934b68088d3e62af7eaa0f324459bb5198f39d5e0b347a81` | 一致 |
| `tracegas.jsonl` | `71087924fb2cf441879c42d218297f51b6df634c085520b2cfab0a212999aff7` | 一致 |
| `T007_baseline_partial_primary_raw.json` | `26b3be282f127cb4a2fa3ec497645f061e89df96b8e3eb333ba3ee4c13a69ef8` | 一致 |

### 3.2 运行生命周期与门禁全量拒绝声明
- **运行状态**: P4 停机窗口于墙钟时间戳 `1791425892.868735` 触发，引擎距最后进展耗时 `1434.672114844s`，无 60 分钟完整周期（无 innerfinal / no footer）。
- **门禁状态**: 全部 52 个候选方案的门禁结果均为 `GovernorNotOk`（`outcome = "refused"`, `reason = "GovernorNotOk"`），实际发送意向为 `0`（`notwouldsend`）。
- **仿真样本总量**:
  - 候选方案总数: 52 个方案（按序编号 seq 1 至 52）。
  - 重放仿真总行数: 104 行（每个候选包含 offset=+1 与 offset=+2 各 1 次）。
  - TraceGas 旁路记录: 104 行（通过 `(calldata_sha256, block_hash, from, to, value)` 100% 精确关联匹配，未发生数据冲突）。

---

## 4. Quoted 预估 vs Realized 模拟出金全景对比

### 4.1 按 Offset 互斥对比矩阵
> **注**：Offset +1 与 Offset +2 代表互斥的时间线，数值严禁相加。美元金额仅为基于 `plan_config.json` 报价的条件折算；未建模 L1 费用并不等于 L1 费用为零，不做任何净正收益宣称。

| 维度 / 指标 | Offset +1 (q+1) | Offset +2 (q+2) | 说明 / 判据 |
| :--- | :---: | :---: | :--- |
| **总样本量 ($n$)** | 52 | 52 | 无样本丢失 |
| **执行成功 (`ArbExecuted`)** | 40 (76.92%) | 31 (59.62%) | 触发合约出金事件 |
| **状态越界跳过 (`ArbSkipped`)** | 12 (23.08%) | 21 (40.38%) | 命中 PoolGuard 拦截，保留观察值 S |
| **保留的 S 观测样本量** | 12 | 21 | sqrtPriceX96 / 储备量观测值独立保留 |
| **未决异常 (`UNKNOWN`)** | 0 (0.00%) | 0 (0.00%) | 0 格式解码异常 / 0 冲突 |
| **退化标记 (`is_degenerate`)** | `False` ($n \ge 5$) | `False` ($n \ge 5$) | 样本充足，参与总评 |
| **引擎 Quoted Gross (USD)** | $546.0603 | $70.8015 | 报价时基于报价块状态预估 |
| **模拟 Realized Gross (条件 USD)** | **$598.3199** | **$73.1540** | 模拟时目标块状态实际出金 |
| **毛收益差值 (`gross_discrepancy_usd`)** | **+$52.2596** (+$9.57%) | **+$2.3525** (+$3.32%) | 目标块状态转移差异 |
| **WETH 原生出金 (Realized wei)** | 230,310,750,130,163,207 | 27,179,775,343,812,910 | 0.2303 WETH vs 0.0272 WETH |
| **WETH 预估出金 (Quoted wei)** | 210,087,339,748,337,483 | 26,393,594,853,437,285 | 差值 +0.0202 WETH vs +0.0008 WETH |
| **USDG 原生出金 (Realized raw)** | 4,507,641 | 3,076,184 | 4.5076 USDG vs 3.0762 USDG |
| **USDG 预估出金 (Quoted raw)** | 4,390,236 | 2,750,651 | 差值 +0.1174 USDG vs +0.3255 USDG |
| **实际燃气消耗中位数** | 454,555 units | 454,555 units | 预估 474,834 units，差值 -20,279 units |

---

## 5. Seq 2、Seq 3 与最大差异事件核验

### 5.1 最大差异事件计算差值（Offset +1）
> 遵循第一性原则：仅列明计算差值与状态/区块字段，不臆测未经证明的因果机制。

| 候选 Seq | 订单编号 | 资产 | 报价块 $\to$ 目标块 | Quoted (USD) | Realized (USD) | 差异 (USD) | 字段记录说明 |
| :---: | :---: | :---: | :---: | :---: | :---: | :---: | :--- |
| **Seq 2** | `lr-rhengine1791425892-315-05ec04d9f3` | WETH | $82970169 \to 82970170$ | $127.7945 | $335.8397$ | **+$208.0452** | $\Delta$block=1, raw_profit_diff=+80690557136108983; 因果机制未获证明 (无同块 mempool trace 证据) |
| **Seq 3** | `lr-rhengine1791425892-195-c9a07a2b5f` | WETH | $82970170 \to 82970171$ | $335.8397$ | $179.7631$ | **-$156.0767** | $\Delta$block=1, raw_profit_diff=-60534509175325674; 因果机制未获证明 (无同块 mempool trace 证据) |
| **Seq 20** | `lr-rhengine1791425892-46-f718ebc002` | WETH | $82970190 \to 82970191$ | $10.2191$ | $8.0373$ | -$2.1819$ | $\Delta$block=1, raw_profit_diff=-846235918330011; 因果机制未获证明 |
| **Seq 15** | `lr-rhengine1791425892-101-e9595ec089` | WETH | $82970182 \to 82970183$ | $5.4593$ | $6.4137$ | +$0.9544$ | $\Delta$block=1, raw_profit_diff=+370170335953025; 因果机制未获证明 |
| **Seq 24** | `lr-rhengine1791425892-176-71ffcc2123` | WETH | $82970193 \to 82970194$ | $0.4292$ | $1.0593$ | +$0.6301$ | $\Delta$block=1, raw_profit_diff=+244382009556927; 因果机制未获证明 |

### 5.2 Seq 2 与 Seq 3 独立解码数值（对应 primary_largest_quote_differences.json）
- **Seq 2**:
  - 报价块: `82970169`，目标块 q1: `82970170`。
  - 池子对: `0x10cc6bd38112cac182db90b6a71d8bb5939526ba`, `0xcfe929e50bfb073bd97567951f706d5ede443cc4ef3dcf736f98345d8303be39`。
  - 本金输入: `3878511088853481472` wei (约 3.8785 ETH, 条件折算 $9999.9999999999996055 USD)。
  - 报价毛收益: `49565254006057806` wei ($127.7945 USD)。
  - 模拟毛收益: `130255811142166789` wei ($335.8397 USD)。
  - 差值: `+80690557136108983` wei (+$208.0452 USD)。
- **Seq 3**:
  - 报价块: `82970170`，目标块 q1: `82970171`。
  - 池子对: 同上。
  - 本金输入: `3878511088853481472` wei。
  - 报价毛收益: `130255811142166789` wei ($335.8397 USD)。
  - 模拟毛收益: `69721301966841115` wei ($179.7631 USD)。
  - 差值: `-60534509175325674` wei (-$156.0767 USD)。
- **因果归因边界声明**:
  - 确凿事实仅为：目标块上的执行合约事件释放利润与报价时点的预估模型存在定量差值。
  - 严禁在无证据情况下归因于“竞品机器人夹子抢跑”或“Hook 隐式抽税”，因为本离线数据集未提供同区块 Mempool 竞争交易 Trace；任何未证明的因果机制均标记为 UNKNOWN。

---

## 6. 燃气消耗与 ABI 严密性审计

### 6.1 燃气预估 vs 实际开销比对
- **引擎预估燃气**: 474,834 units。
- **仿真 TraceGas 实际消耗中位数**: 454,555 units。
- **差值**: $454,555 - 474,834 = -20,279$ units（实际燃气低于预估 4.27%）。

### 6.2 ABI 编码、Topic 填充与数据规范校验
- **Topic0 签名核验**:
  - `ArbExecuted`: `0xaad62317a1adea53a1a5b6e3daf935218b8d5af1f8e60be144be4b7c89801be1`（精确匹配）。
  - `ArbSkipped`: `0xdabaccfdb5df33669c16964896b9676ba15a3c2c032512c61294124894b835ad`（精确匹配）。
- **严格填充与脏位核验**:
  - `ArbExecuted` Topic1 (`tokenQuote`) 与 Topic2 (`tokenBase`): 强制 12 字节（24 字符）零填充，未发现脏位。
  - `ArbExecuted` 数据区: 4 个 32 字节字，Direction 强制 31 字节零填充；`amountIn` 与 `minProfit` 允许完整 uint256 解析。
  - 严格校验下 `invalid_abi_count = 0`。

---

## 7. 最终裁决与不可粉饰声明

```json
{
  "all_gate_rejected_as_governor_not_ok": true,
  "calldata_mutations_by_collector": 0,
  "duplicate_count": 0,
  "invalid_abi_count": 0,
  "known_executor_address": "0x742a5a4734c8fd002c7d0a4a6c868873cb34718d",
  "mismatched_amount_in_count": 0,
  "mismatched_assets_count": 0,
  "mismatched_direction_count": 0,
  "mismatched_min_profit_count": 0,
  "total_candidate_plans": 52,
  "total_fillsim_rows": 104,
  "total_tracegas_rows": 104,
  "tracegas_joins_matched": 104,
  "verdict_status": "CONFIRMED_NON_SEND_SIMULATION_AUDITED"
}
```

### 总裁决陈述
1. **真实非发送审计通过**：全量 52 个候选方案均被风控门禁标定为 `GovernorNotOk`，未发送任何链上交易，现场安全无资金风险。
2. **重放高保真验证**：104 次重放仿真未发生任何 Calldata 篡改、未发生任何资产/方向/金额/最小利润错配、未发生任何 ABI 编解码脏位异常。
3. **差异本质确认**：Quoted 与 Realized 之间的数值差异（如 Seq 2 差异 +$208.05、Seq 3 差异 -$156.08）为跨区块状态转移导致的数值变化，具体微观交易因果未获直接证实（缺少 mempool trace 证据）。
4. **反事实不可折现**：所有模拟收益均为无签名离线模拟，未扣除实际广播手续费与 L1 Rollup 费用，严禁将其视为实际入账现金。

二级主验更正：2058/1162只适用于头部两笔；实际104 guarded长度1802:50、2058:26、2314:28；52 unused V1字段长度906:25、1034:11、1162:13、1418:3。原通用gas旁路仍未严格纳入requestgas到key、floatgas转int可通过且缺gas填0；本交付仅采本实际104逐raw证据主核的报价差异，不认证任意未来输入/费用解析器或全路径可发送性。
