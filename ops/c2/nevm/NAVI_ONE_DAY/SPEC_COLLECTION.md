# NAVI 单日只读采集与指标界定规范 (SPEC_COLLECTION.md)

> **任务标识**：NAVI_ONE_DAY_READONLY_AUDIT  
> **任务截止**：2026-10-14T16:05:40Z (唯一单次历史日只读离线/候选规划，结束后待命，严禁日跑续期)  
> **网络模式约束**：本单纯离线无网络，不调用生产 RPC/HTTP，不改变在跑进程或源码，仅提供自包含候选实现与规范。

---

## 1. 核心指标与时间因果严格定义

本规范仅针对用户明确指定的两项核心指标进行采集与界定，坚决剔除任何 cashflow 竞品收益扩线与交易研究。

### 1.1 指标一：HF < 1 至实际清算延迟分布 (Health Factor Breach-to-Liquidation Delay)
1. **时间因果与时点区别**：
   - **首次观测跌破时点 ($t_{\text{observed}}$)**：链下监控或索引器首次轮询到借款人头寸 Health Factor (HF) < 1.0 的链上时间戳。
   - **实际跌破时点 ($t_{\text{actual}}$)**：链上预言机价格更新或利息累加导致头寸 $HF < 1.0$ 的理论精确时点。
   - **区间截断 (Interval Censoring)**：$t_{\text{actual}} \in (t_{\text{prev\_check}}, t_{\text{observed}}]$。必须记录轮询采样间隔 $\Delta t_{\text{interval}}$，严禁将轮询延迟视为真实清算延迟的一部分。
2. **延迟计算公式**：
   $$\text{Delay}_i = t_{\text{liq\_event}, i} - t_{\text{observed}, i}$$
   - **对齐基准**：必须在同一借款人地址 (`borrower`) 或同一协议头寸 ID (`obligation_id`) 下对齐。
   - **右截断界定 (Right-Censored)**：在观测日内 $HF < 1$ 但未被清算的借贷头寸，必须保留为右截断样本，标记为 `delay > T_window_end - t_observed`。**严禁从分母中丢弃未清算头寸，严禁将未清算设为 0 或无穷大**。
3. **零延迟造假红线**：
   - 仅凭成功的 `LiquidationEvent` 绝对无法逆推 $HF$ 何时首次破 1。
   - **若现有缓存无法取得借贷账户的连续或历史 HF 序列，该指标严格判定为 UNKNOWN，严禁捏造 delay = 0**。

### 1.2 指标二：失败 PTB 数 (Failed Liquidation PTBs)
1. **判定条件 (两者必须同时满足)**：
   - **MoveCall 命中 NAVI 清算函数**：PTB 的指令集（Programmable Transaction Block commands）中包含对 NAVI 借贷核心清算模块的调用，如 `0x1e4a13a0494d5facdbe8473e74127b838c2d446ecec0ce262e2eddafa77259cb::...::liquidate`；
   - **实际执行失败**：链上执行状态明确为 `effects.status != SUCCESS`（包含 `MoveAbort`、`ExecutionError` 等异常）。
2. **禁止逆向推导**：
   - 严禁从“未生成 LiquidationEvent”直接判定为清算失败交易。
3. **检出边界与漏检界定 (Coverage & Cohort Bounded)**：
   - 在免费公开 GraphQL/RPC 端点（单日 ≤ 600 请求）限制下，无法对全网单日几十万个 Checkpoint 进行全量交易指令扫描。
   - **限定清算者群体 (Sender Cohort)**：以已知成功清算交易的发起者地址集（如 2026-10-12 的 Top 清算者 `0xa635...`, `0x55ba...`）为检索范围，通过 `transactions(filter: { sentAddress })` 检索其失败交易。
   - **漏检界定**：本指标界定为 **Known-Cohort Failed PTBs**，必须如实声明其不代表全网所有第三方未知清算者的失败尝试。全网失败总量标记为 **UNKNOWN**。

---

## 2. 完整历史 UTC 日基准与 Checkpoint 锚定

1. **选定基准日**：完整历史 UTC 日 `2026-10-12`（时间范围：`2026-10-12T00:00:00Z` 至 `2026-10-12T23:59:59.999Z`）。
2. **起止 Checkpoint 锚定**：
   - 依据已验证的链上数据点：
     - 起始 Checkpoint：`332984963`（时间：`2026-10-12T00:00:00Z` 邻域）
     - 终止 Checkpoint：`333357405`（时间：`2026-10-12T23:59:59Z` 邻域）
   - 查询范围向两侧适度外扩 10 个 Checkpoint，以确保边界交易零漏检。

---

## 3. 字段读取规范与最小公开 Probe 方案

未来若获准激活最小公开网络探索，必须在同一 600 请求总预算内执行 ≤ 10 次 Probe，验证字段可取性。

### 3.1 最小公开 Probe 设计 (<= 10 请求，严格限制)
| 序号 | Probe 目标 | 查询对象 | 请求类型 | 验证判定标准 |
| :--- | :--- | :--- | :--- | :--- |
| **P-01** | 验证清算事件明细字段 | `events(filter: { type: "...::LiquidationEvent" }, first: 1)` | GraphQL POST | 确认 `json` 字段中是否包含 `borrower`、`debt_amount`、`collateral_amount` |
| **P-02** | 验证 PTB 指令集展开 | `transaction(digest: "<sample_liq_digest>")` | GraphQL POST | 确认 `transactionJson` 是否能解出 PTB commands 及 MoveCall 函数名 |
| **P-03** | 验证 Sender 交易检索与失败状态 | `transactions(filter: { sentAddress: "0xa635..." }, first: 5)` | GraphQL POST | 确认能否过滤出 `status != SUCCESS` 的历史交易 |
| **P-04** | 验证 NAVI 头寸对象可读性 | `object(id: "<sample_obligation_id>")` | GraphQL POST | 确认是否能直接读出抵押/借款动态字段或需要全量解析 Storage |
| **P-05** | 验证 Checkpoint 边界连续性 | `checkpoint(sequenceNumber: 332984963)` | GraphQL POST | 确认时间戳与序列号严格单调递增 |

### 3.2 字段读取规范 (GraphQL Page Query)
- **事件查询**：
  ```graphql
  query {
    events(first: 50, filter: {
      afterCheckpoint: 332984963,
      beforeCheckpoint: 333357405,
      type: "0x1e4a13a0494d5facdbe8473e74127b838c2d446ecec0ce262e2eddafa77259cb::event::LiquidationEvent"
    }) {
      pageInfo { hasNextPage endCursor }
      nodes {
        timestamp
        json
        transaction { digest }
      }
    }
  }
  ```
- **交易与执行状态查询**：
  ```graphql
  query GetTxDetail($digest: String!) {
    transaction(digest: $digest) {
      digest
      sender { address }
      effects {
        status
        timestamp
        gasEffects { gasSummary { computationCost storageCost storageRebate } }
      }
      transactionJson
    }
  }
  ```

---

## 4. 运行预算与硬性门禁规范

1. **请求速率**：严格 $\le 0.1 \text{ rps}$（每次物理 HTTP 请求前必须保证间隔 $\ge 10.0$ 秒）。
2. **总请求预算**：单日历史采集全生命周期累计 $\le 600$ 次请求（包含 Probe、事件分页、交易详情与失败 PTB 检索，账本连续记录不重置）。
3. **单次 Payload**：响应体积 $\le 8 \text{ MiB}$，超出立即截断。
4. **硬性停止门禁 (GATE_STOP)**：
   - 遭遇任何 HTTP 429 或 4xx 错误，立即无条件终止（退出码 3），严禁自动重试，严禁更换 IP/代理绕行。
5. **系统资源限制**：
   - 执行进程必须在 U26D 以 `nice 10` 运行；
   - 内存占用严格 $\le 3 \text{ GiB}$；Mac 本机常驻 RSS 严格 $< 300 \text{ MB}$。
