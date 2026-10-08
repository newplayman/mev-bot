# T008 前向稀疏对度量台账与离线前向指标审计（离线分析）

## 1. 窗口有效性认证状态与原因

- **认证状态**：`WINDOW_INSUFFICIENT`（负向结论，不满足 1 小时完整窗口认证标准）。
- **判定标准与实际测量值**：
  - **窗口时长**：有效窗口认证要求实际测量时长 $\ge 3600.0$ 秒。当前历史数据来自被 P4 截断的运行（`baseline_p4_stopped`），实际摄取运行时长为 `1470.1194216750155` 秒，差值为 `-2129.8805783249845` 秒（不足 3600 秒）。
  - **Footer 产物覆盖**：检测到缺失 `results/supervisor_final.json`，且 manifest 中明确记录 `supervisor_final: null`。
  - **小时率推断结论**：因运行时长不足且缺失 footer，小时化推断率（`candidate/h`）不可外推，统一标记为 `UNKNOWN`。历史截断数据仅供有界 104 次调用之描述性分析访问。

## 2. 计划与调用总量及规范连接

- **评估计划数**：52 个（基于 `order_id` 与 `plan_built` 唯一标识）。
- **模拟调用总次数**：104 次（每个计划分别在 `target_block = quote_block + 1` 与 `target_block = quote_block + 2` 各执行 1 次固定状态模拟）。
- **规范连接（Canonical Plan Join）**：
  - 连接键：`(calldata_utf8_sha, target_block_hash, from, to, gas_limit_raw, value)` 与 `(order_id, quote_block, target_block, offset)`。
  - 数据源匹配率：104/104（100.0%），Fillsim 与 Tracegas 记录 1 对 1 精确匹配，未检测到未关联孤立调用。
  - 重复调用与冲突检测：检测到 0 处重复调用 ID 冲突，0 处同 `order_id` 冲突负载（calldata_sha 相同）。

## 3. 分 Offset 独立条件毛利与执行状态比例

> **核算守则**：offset=1（qb+1）与 offset=2（qb+2）为针对不同未来区块的独立固定状态模拟，非同笔执行。严禁跨 offset 累加毛利求和。

| Offset (目标块偏移) | 总调用次数 | Executed 数量 | Skipped 数量 | Executed 比例 | Skipped 比例 | 条件毛利 (USD) | 每小时速率 |
| :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| Offset 1 (`qb+1`) | 52 | 40 | 12 | 76.9231% | 23.0769% | 598.3199180669836493780745140703625 | UNKNOWN |
| Offset 2 (`qb+2`) | 52 | 31 | 21 | 59.6154% | 40.3846% | 73.1540430576299352777313192971250 | UNKNOWN |

- **原生币种毛利分类明细**：
  - Offset 1 (`qb+1`)：WETH 原生计量 0.230310750130163207（按每单 public `eth_price_usd_used` 换算），USDG 原生计量 4.507641（按 1.0 USD 换算）。
  - Offset 2 (`qb+2`)：WETH 原生计量 0.027179775343812910，USDG 原生计量 3.076184。
  - 两币种原生数量不可相加。
  - 差值分析：从 Offset 1 到 Offset 2，Executed 笔数减少 9 笔（40 → 31），条件毛利差值为 `-525.1658750093537141003431947732375` USD。

## 4. 门控与拒绝状态审计（Gate Refusals Audit）

- **引擎拒绝事件计数**：
  - `gate_GovernorNotOk`: 52 次
  - `rejected_plan`: 22 次
  - `sign_refused`: 4 次
- **Would Send 独立判定**：
  - 所有 52 个计划在引擎层均被 `gate_GovernorNotOk` 拦截，`orders_sent` 计数为 0。
  - 核心准则落实：绝不将被 `gate_GovernorNotOk` 拦截的候选计为“会发送（would send）”。

## 5. 费用与全包净值结论（Fees & All-In Net Verdict）

- **L2 Trace Gas**：
  - 覆盖率：104/104（100.0%）。
  - 总 root_gas_used 测得值：Offset 1 共 7,651,967 units；Offset 2 共 5,798,284 units。
  - 无法折算实际 USD 支出，原因是：历史基线环境为独立固定状态模拟，未提供实际动态优先费/执行上链收据。
- **L1 Total Fee**：标记为 `UNKNOWN`，原因是：离线模拟环境中未提供实际 L1 数据费凭证。
- **All-in Net/h**：标记为 `UNKNOWN`，原因是：缺乏 L1/L2 实测费用凭证，且有效窗口时长未达认证标准。

## 6. 路由分层与判据退化检查

- **两池路由与 Watchlist Pairindex 分层**：
  - 52 个计划涵盖 14 个独特两池路由。
  - 其中最高频路由为 `0x3b0cbf0603ecc67b5fc9bb4fbb6ac9e08d3b2f406b63d1662a36063a7fe5e866<->0x52e65b17fb6e5ba00ed806f37afcd2daa50271ca`（包含 21 个候选，匹配 Watchlist Pair 0）。
  - 次高频路由为 `0x3b0cbf0603ecc67b5fc9bb4fbb6ac9e08d3b2f406b63d1662a36063a7fe5e866<->0x7d06e23290b2167d515a03e1cb0fc3d08f7db642`（包含 10 个候选，匹配 Watchlist Pair 0）。
  - 其他 12 个路由候选样本量 $n < 5$（分别为 1~4 笔），均显式标记为小样本并排除出综合显著性推断。
- **判据退化报告**：
  - 未发生零分母退化（各 offset 样本分母为 52）。
  - 12 档小样本路由退化已单独隔离。
