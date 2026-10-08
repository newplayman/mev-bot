# T-010W A 阶段三腿引擎接入接口中间规范 (API_INTERIM.md)

**发布时刻**：2026-10-08 14:59Z  
**版本状态**：INTERIM (供 B / C 离线回放与影子任务立即消费)  
**基准代码**：`39f4ec21` (T023c 闭包冻结候选)  
**执行合约基准**：`3b680a29` (ArbExecutorV2)  
**设计定位**：离线引擎三腿（A → B → C → A）路由、报价、去重、守卫与集成接口契约  

---

## 1. 核心决策与边界声明

1. **合约现状明确**：
   - 核对 commit `3b680a29` 上的 `contracts/ArbExecutorV2.sol`：
     - `struct ArbPlan` 硬编码包含仅两腿：`bytes legA`, `bytes legB`，两币：`address tokenQuote`, `address tokenBase`；
     - `onMorphoFlashLoan` 与 `_executeArbCore` 仅硬编码两腿顺序执行 (`out1 = _executeLeg(...)`, `out2 = _executeLeg(...)`)，无循环执行逻辑；
     - `executeArbGuarded` 守卫提取仅限 `poolA`, `poolB`。
   - **结论**：当前实盘合约 `ArbExecutorV2` **不支持 3 跳/任意多跳**。本阶段离线回放与影子评估聚焦于**引擎端候选发现率、净利测算与端到端耗时**；实盘发送前必须由 Codex/主脑完成最小合约升级，本任务不改/不发/不部署合约。

2. **发现率口径严格区分**：
   - **拓扑存在（Topological Existence）**：在白名单与 token 连通图内存在合法闭环 $P_1(A \to B) \to P_2(B \to C) \to P_3(C \to A)$；
   - **因果状态下净利合格（Causal Profitable）**：在当前块/父块真实池状态（reserves, tick window, sqrtPrice）与税/费/gas 扣除下，$\text{gross} - \text{gas} - \text{tax} > \text{minProfit}$；
   - **严禁混淆**：P3 普查中对手历史净利（$1584.87/22.64h，约 $69.99/h）是对手历史已实现额，**不是我方 EV**。不可用拓扑存在代替有效净利，亦不可用当前某一特定单点负报价否定三腿整体路线。

---

## 2. 路由身份与规范化表示 (Route Identity & Canonical Form)

### 2.1 规范化定义
每个三腿候选由三个池与三个代币组成闭环：
- 代币序列：$T_0 \to T_1 \to T_2 \to T_0$
- 池子序列：$P_0, P_1, P_2$，其中：
  - $P_0$ 交换 $T_0 \to T_1$
  - $P_1$ 交换 $T_1 \to T_2$
  - $P_2$ 交换 $T_2 \to T_0$
- 借贷资产（Quote Asset）：$T_0$（优先支持 WETH 或高流动性稳定币）。

### 2.2 去重与旋转规则
1. **三池互异约束**：
   - 必须满足 $P_0 \neq P_1$ 且 $P_1 \neq P_2$ 且 $P_0 \neq P_2$；
   - 若出现两池相同，直接拒绝（避免同一交易内重入状态计算异常及虚假自环）。
2. **三代币互异约束**：
   - 必须满足 $T_0 \neq T_1$ 且 $T_1 \neq T_2$ 且 $T_0 \neq T_2$；
   - 若出现代币重复，退化为两腿或无效自环，直接过滤。
3. **同向旋转去重**：
   - 顺时针旋转：$(P_0, P_1, P_2)$、$ (P_1, P_2, P_0)$、$ (P_2, P_0, P_1)$ 属于同一几何环路。
   - **规范表示键（Canonical Key）**：
     取池 ID 字典序最小者作为首位，即：
     $$\text{canonical\_pools} = \operatorname{min\_rotation}(P_0, P_1, P_2)$$
     在拓扑发现阶段，以该规范键去重，避免重复枚举 3 次。
   - **注记**：若针对不同起始资产 $T_0$ 存在借贷可用性差异，可衍生子任务，但在拓扑闭包阶段必须同向旋转去重。
4. **反向不合并**：
   - 逆向环路 $(P_0, P_2, P_1)$ 即 $T_0 \to T_2 \to T_1 \to T_0$；
   - 其每腿交易方向 `zero_for_one` 完全反转，对应不同的价格差与流动性分布，**严禁与顺向环路合并**，必须作为独立候选参与评估。

---

## 3. Touched-Pool 闭包接入与拓扑图枚举

### 3.1 闭包接入点
在 `rh_replay/src/pipeline.rs` 的 `touched_pair_closure` (L2729–2751) 旁边扩展 `touched_tri_closure`:
- **输入**：`touched: &HashSet<PoolId>`（当前块日志触及的白名单池）
- **数据结构**：基于 `self.wl.pool_meta` 与代币邻接表构建 `token_to_pools: HashMap<[u8; 20], Vec<(PoolId, [u8; 20])>>`（记录 token 的出边池与对应邻接 token）。
- **枚举算法**：
  1. 对每个触及池 $P_t \in \text{touched}$，其连接代币为 $(A, B)$；
  2. 枚举第三代币 $C \in \text{tokens}$，查找是否存在白名单池 $P_{BC}$ 连接 $(B, C)$，且存在白名单池 $P_{CA}$ 连接 $(C, A)$；
  3. 过滤出满足 $P_t \neq P_{BC} \neq P_{CA}$ 且 $A \neq B \neq C$ 的三元组；
  4. 检查三池是否均在 `self.store.states` 中处于就绪（ready）状态；
  5. 规范旋转去重后输出 `Vec<TriangularCandidate>`。

---

## 4. 报价器与准入栅栏 (Quoter & Fences)

### 4.1 报价器调用链 (Exact Quoting)
复用 `rh_quote/src/leg_quote.rs:227` 的 `quote_one_leg`:
1. **第一腿**：
   ```rust
   let leg1 = quote_one_leg(meta0, state0, windows, tok_quote, amount_in, v2_fee, &mut fee1, &mut ticks1, word_steps);
   if !leg1.ok { return fail(format!("LEG1_{}", leg1.reason)); }
   ```
2. **第二腿**：
   ```rust
   let leg2 = quote_one_leg(meta1, state1, windows, tok_b, leg1.amount_out, v2_fee, &mut fee2, &mut ticks2, word_steps);
   if !leg2.ok { return fail(format!("LEG2_{}", leg2.reason)); }
   ```
3. **第三腿**：
   ```rust
   let leg3 = quote_one_leg(meta2, state2, windows, tok_c, leg2.amount_out, v2_fee, &mut fee3, &mut ticks3, word_steps);
   if !leg3.ok { return fail(format!("LEG3_{}", leg3.reason)); }
   ```
4. **毛利计算**：
   $$\text{gross\_profit} = \text{leg3.amount\_out} - \text{amount\_in}$$

### 4.2 严格准入与 Fail-Closed 规则
1. **V4 Hook 限制**：
   - 引用 `rh_quote/src/leg_quote.rs:22` `v4_hooks_nonzero`；
   - 若三池中有任何一个为 V4 池且 hooks 字段非零且未被信任，**立即拒绝** (`V4_HOOKS_NONZERO_UNTRUSTED`)。
2. **V4 动态费率**：
   - 若 `fee & V4_DYNAMIC_FEE_FLAG != 0` 且未从 slot0/swap-log 获得确切费率，**立即拒绝** (`V4_DYNAMIC_FEE_UNRESOLVED`)。
3. **转账税（Tax Fence）**：
   - 引用 `rh_plan/src/tax.rs:13` `classify_base_tax`；
   - 环路中涉及的全部 3 个代币 ($T_0, T_1, T_2$) 必须在 `tax_cache` 中有记录；
   - 状态必须为 `KNOWN` 且各项 `tax_deficit_bps` 严格等于 0.0；
   - 若出现 `UNKNOWN`、`STALE`、`NONZERO`，**立即全闭拒绝** (`PLAN_TAX_FAIL_CLOSED`)。
4. **状态就绪（Quote-State Fence）**：
   - V3/V4 池本地 tick window 必须 `initialized == true`；
   - 若跨越 tick window 上下界且无法确定深度，返回 `TICK_WINDOW_OUT_OF_BOUNDS`，拒绝该尺码，严禁估算。

---

## 5. 特性开关与集成隔离 (Feature Flag)

为了确保不破坏主线两腿评估逻辑，提供独立 feature 开关：
- 配置项：`enable_three_leg: bool` (默认 `false`)
- 最大三腿预算：`max_tri_candidates_per_block: usize` (默认 `64`)
- 当 `enable_three_leg == false` 时，三腿拓扑枚举与报价完全旁路，保持原有两腿执行开销不变。

---

## 6. 数据结构合同摘要 (Integration Schema)

消费方（B/C 任务）可依赖以下 JSON 格式进行候选流与结果记录：

```json
{
  "$schema": "http://json-schema.org/draft-07/schema#",
  "title": "ThreeLegCandidate",
  "type": "object",
  "required": [
    "route_id",
    "canonical_key",
    "pools",
    "tokens",
    "direction",
    "amount_in",
    "gross_profit",
    "net_profit",
    "fences_passed",
    "status"
  ],
  "properties": {
    "route_id": { "type": "string" },
    "canonical_key": { "type": "string" },
    "pools": {
      "type": "array",
      "items": { "type": "string" },
      "minItems": 3,
      "maxItems": 3
    },
    "tokens": {
      "type": "array",
      "items": { "type": "string" },
      "minItems": 3,
      "maxItems": 3
    },
    "direction": { "type": "string", "enum": ["CLOCKWISE", "COUNTER_CLOCKWISE"] },
    "amount_in": { "type": "string" },
    "gross_profit": { "type": "string" },
    "net_profit": { "type": "string" },
    "fences_passed": { "type": "boolean" },
    "status": { "type": "string" }
  }
}
```
