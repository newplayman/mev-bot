# Uniswap V2 链上原始日志零 RPC 真实费率反推规格与方法论 (R14-V2FEE Round 2)

## 1. 背景与问题定义

在 Robinhood Chain (Chain ID: 4663) 注册表（`data/pool_registry.json`）中收录的 1,763 个 V2 恒定乘积池中：
- 1,158 个池的 `factory` 字段为 `0x0`（链上直接调用 `factory()` 返回失败或未实现）；
- 557 个池属于主要工厂合约 `0x8bceaa40b9acdfaedf85adf4ff01f5ad6517937f`；
- 其余池分散在其他第三方或衍生工厂合约中。

在全量生产日志（72,740 Swap / 36,209 Sync）实跑中暴露了两处关键逻辑缺陷：
1. **聚合误判冲突**：主要工厂 `0x8bceaa40...` 的 34,930 笔样本中，34,929 笔给出的可行上限为 $f_{\text{max}} = 30$，仅 1 笔因成交略低出现 $f_{\text{max}} = 31$。第 1 轮实现要求所有样本的点费率完全单一（`len(fee_dist) == 1`），导致该工厂被误判为 `INCONSISTENT` 而被排除；
2. **非恒定乘积曲线漏判与误写零费率**：工厂 `0xc802a440...`（例如 Solidly 等稳定币曲线池）在输入时输出高于恒定乘积公式，第 1 轮实现将负费率/不可行样本静默丢弃，同时将曲线平坦区 $f_{\text{max}} = 0$ 的样本推断为 0 费率写入费率表；
3. **活跃度混淆**：factory `0x0` 的 1,158 个池窗口内交易极少（$\le 1$ 笔），此前与"数据矛盾/退化"混同。

本项目在第 2 轮对推断算法（`tools/v2_fee_infer.py`）进行了全面数学升级与体系重构。

---

## 2. 核心数学模型与事件约束

### 2.1 事件时序与储备重构 (Method Step 1)

根据标准 Uniswap V2 配对合约（`UniswapV2Pair.sol`）的实现逻辑，每次调用 `swap(uint amount0Out, uint amount1Out, address to, bytes data)` 时：
1. 校验输入输出合法性，乐观转出输出代币；
2. 计算实际到账输入量 `amount0In`、`amount1In`；
3. 执行恒定乘积 $K$ 不变式检查；
4. 调用内部函数 `_update(balance0, balance1, _reserve0, _reserve1)`，**先触发 `Sync(uint112 reserve0, uint112 reserve1)` 事件**，写入当前最新储备；
5. 最后触发 `Swap(address sender, uint256 amount0In, uint256 amount1In, uint256 amount0Out, uint256 amount1Out, address to)` 事件。

在全节点按 `(blockNumber, transactionIndex, logIndex)` 排序后的日志流中：
- **Swap 后储备 $(r_0', r_1')$**：精确等于**同一交易内紧邻该 Swap 之前的 Sync 事件**所记录的储备值；
- **Swap 前储备 $(r_0, r_1)$**：由代币守恒关系回推：
  $$r_0 = r_0' - \text{amount0In} + \text{amount0Out}$$
  $$r_1 = r_1' - \text{amount1In} + \text{amount1Out}$$

### 2.2 交叉校验与异常样本排除

推断引擎实施严格的三重交叉过滤：
1. **同交易紧邻匹配**：Swap 之前必须存在同一区块且同一交易索引的 Sync 事件，否则标记 `no_paired_sync` 排除；
2. **单向交易约束**：仅保留严格单向输入的 Swap（`amount0In > 0` 且 `amount1In == 0`，或反之；同时仅单一方向有正输出量）。双向输入或零量样本标记 `two_sided_swap` / `zero_amount` 排除；
3. **前序 Sync 交叉比对**：若该池在此交易前已有被捕获的上一条 Sync 事件 $(r_0^{\text{prior}}, r_1^{\text{prior}})$，则强制校验：
   $$(r_0, r_1) == (r_0^{\text{prior}}, r_1^{\text{prior}})$$
   若两者不相等，说明两笔 Swap 间存在其他储备扰动或税费损耗，样本标记 `cross_check_mismatch` 剔除。

### 2.3 非恒定乘积 (Non-Constant Product) 检测与格点判定 (Method Step 2)

对单向输入样本（以 Token0 进、Token1 出为例，即 $a_0 = \text{amount0In}, a_1 = \text{amount1Out}$，输入前储备 $r_{\text{in}} = r_0, r_{\text{out}} = r_1$）：
定义手续费基准格点分母 $D = 10000$（覆盖 1 bp 精度）。

1. **恒定乘积上限与非 CP 检测**：
   在 $f = 0$（零手续费）下，恒定乘积理论最大输出为：
   $$\text{out}_{\text{calc}}(0) = \left\lfloor \frac{a_0 \cdot r_{\text{out}}}{r_{\text{in}} + a_0} \right\rfloor$$
   合约 Balance-Adjusted 判定为 $r_0' \cdot r_1' \ge r_0 \cdot r_1$。
   若观测输出 $a_1 > \text{out}_{\text{calc}}(0)$ 或 $K$ 判定不成立：
   表明池并非恒定乘积曲线（例如 Solidly 稳定池 $x^3 y + x y^3 = k$，其在平坦区输出显著高于 CP 曲线）。
   系统直接标记该样本为非 CP 违例，计算超出基点：
   $$\text{excess\_bps} = \frac{a_1 - \text{out}_{\text{calc}}(0)}{\text{out}_{\text{calc}}(0)} \times 10000$$
   池与工厂直接判定为 `NON_CONSTANT_PRODUCT`，**永不写入费率表**。

2. **可行费率区间与紧样本判定**：
   对于通过 CP 校验的样本，遍历候选费率 $f \in [0, 100]$：
   - 预期输出：$\text{out}_{\text{calc}}(f) = \lfloor \frac{a_0 \cdot (D - f) \cdot r_{\text{out}}}{r_{\text{in}} \cdot D + a_0 \cdot (D - f)} \rfloor$
   - 不变式条件：$(r_0' \cdot D - a_0 \cdot f) \cdot (r_1' \cdot D) \ge r_0 \cdot r_1 \cdot D^2$
   
   样本产生可行区间 $[0, f_{\text{max}}]$。
   若观测输出恰好满足 $\text{amountOut} == \text{out}_{\text{calc}}(f_{\text{max}})$，判定该样本为**紧样本**（Tight Sample，即标准路由器按确切费率计算并达成的无滑点成交）。

### 2.4 区间交集与分级裁决 (Method Step 3 & 4)

#### 1. 活跃度分级与状态定义
- `NON_CONSTANT_PRODUCT`：包含至少 1 笔 $f=0$ 时输出仍超出 CP 上限的非 CP 曲线样本；
- `INACTIVE`：观测到的 Swap 总数 $< 5$ 笔，表明采样窗口内缺乏交易活跃度，在工厂汇总中单独计数；
- `DEGENERATE`：仅用于"活跃但有效样本不足"（即 Swap 总数 $\ge 5$，但因缺少 Sync、前序校验不符等原因导致有效样本 $< 5$）；
- `BOUND_ONLY`：有效样本 $\ge 5$，但紧样本不足（紧样本众数计数 $< 5$）或紧样本众数不等于交集上界（$\text{tight\_mode} \ne \min(f_{\text{max}})$），仅给出数学可行区间上界，不生成点费率；
- `CONSISTENT_TIGHT`：有效样本 $\ge 5$，交集上界 $\min(f_{\text{max}}) > 0$，紧样本数 $\ge 5$ 且紧样本众数恰好等于交集上界 $\min(f_{\text{max}})$（即交集上界被大量精确成交触及）。推断费率即为紧样本众数。

#### 2. 工厂汇总与费率表输出策略
- 只有状态为 `CONSISTENT_TIGHT` 的工厂与独立池才允许写入 `config/v2_fee_table.inferred.toml`；
- TOML 表中 `source` 字段必须精确记录：
  `source = "inferred_from_logs: n_pools, n_swaps, min_f_max, tight_mode, tight_share"`；
- 属于 `ZERO_ADDR`（`0x0` 工厂）且自身为 `CONSISTENT_TIGHT` 的池，单列于 `[pool_overrides]` 中；其余不活跃或未经验证的池一律不写入。

---

## 3. 产物与配置规范

推断工具输出的 TOML 配置文件格式如下：
```toml
# Uniswap V2 Pair Fee Table (Inferred from On-Chain Raw Capture Logs)
# Generated automatically by tools/v2_fee_infer.py (Audit 14 R14-V2FEE Round 2)
# Only includes factories and pools with status == CONSISTENT_TIGHT.

[factories]
["0x8bceaa40b9acdfaedf85adf4ff01f5ad6517937f"]
fee_numerator = 30
fee_denominator = 10000
fee_bps = 30
source = "inferred_from_logs: n_pools=557, n_swaps=273, min_f_max=30, tight_mode=30, tight_share=0.978"
verified = false

[pool_overrides]
```

结构化推断报告 `reports/V2_FEE_INFERENCE.json` 包含：
- 全市场 V2 池覆盖情况与不活跃池（`INACTIVE`）计数；
- 每个工厂的池总数、不活跃池数、有效样本数、交集上界 $\min(f_{\text{max}})$、紧样本数与众数、众数占比、交集是否为空；
- 若检测到非恒定乘积，列出样本违例数与超出基点（bps）分布。
