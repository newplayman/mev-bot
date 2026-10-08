# T010W-A4 分母资格、Phase Timing 字段规范与 T018 统计口径说明书

> **版本**：v1.0-stage4-frozen  
> **设计基准**：严格继承 T018 / R20-Gate-Check 纪律，拒绝形容词替代计算，动态拼接结论，退化样本显式隔离。

---

## 1. 分母资格判定准则 (Denominator Eligibility)

在评估 3-leg 环路候选产生速率（`candidates/h`）、$q_{b+1}$ 终态模拟成交率（`fill_rate`）以及每小时总毛利（`gross/h`）时，**分母定义必须极其严苛**。
只有在数据完备、无分叉、无跨块混用、状态与税率确定的情况下产生的候选，才具备进入“有效统计分母”的资格。

### 1.1 绝对排除项（INELIGIBLE 判定）
任何候选记录若命中以下任一条件，一律判定为 **不合格候选 (INELIGIBLE)**，必须立即排除出有效分母：

| 错误代码 | 触发场景 | 排除原因与物理事实 |
| :--- | :--- | :--- |
| `UNKNOWN_FEE_OR_TAX` | 遇到未知代币转移税（Transfer Tax）或未收录的 V2/V3 池手续费率 | 无法精确计算实际到账代币数量，任何毛利预测均属于虚构 |
| `UNKNOWN_GAS` | 缺少三腿执行 gas 消耗模型或 gas 价格为 UNKNOWN | 净利润与可行性无法闭环，严禁用假设 gas 代替实测 |
| `REORG_OR_FORK` | 所在区块属于短分叉重组孤块或未上链孤块 | 分叉区块上的交易不会在主链发生，属于无效环境 |
| `INSUFFICIENT_TICKS` | V3 池离散 Tick 数据未覆盖输入规模所需的必要区间 | 无法进行精确跨 tick 滑点计算，数据不完备 |
| `INCONSISTENT_BLOCK_HASH` | 环路中三池状态来源于不同区块哈希或链头不一致 | 跨块混用状态破坏状态原子性，属于虚假环路 |

### 1.2 判据退化防护 (DEGENERATE Protection)
为了防止在极端样本不足或异常工况下得出虚假的统计结论：
1. **样本量退化门槛**：
   - 观测窗口内若有效分母候选数 $N_{\text{eligible}} < 30$，系统必须显式输出判定状态为 `DEGENERATE`；
   - 若 $N_{\text{eligible}} == 0$，成交率与毛利率禁止输出 $0.0\%$ 或默认通过，必须显式输出 `DEGENERATE: ZERO_ELIGIBLE_DENOMINATOR`；
2. **隔离原则**：
   - 任何标记为 `DEGENERATE` 的统计项必须独立列出，**严禁混入总裁决（Overall Verdict）**；
   - 报告中必须明确说明退化原因，禁止掩盖或通过假设插值填充。

---

## 2. 统计指标计算方程式 (Integer & Ratio Conservation)

所有宏观指标严格遵循第一性原理数学计算，**禁止使用形容词（如“优于”、“充裕”、“稳健”）替代具体数值**，必须输出实际数值与差值 ($\Delta$)。

### 2.1 候选速率 (Candidates Per Hour)
$$\text{candidates\_per\_hour} = \frac{N_{\text{eligible}}}{T_{\text{duration\_sec}} / 3600.0}$$
- 当 $T_{\text{duration\_sec}} \le 0$ 时，报告标记为 `DEGENERATE: INVALID_DURATION`。

### 2.2 $q_{b+1}$ 末态模拟成交率 (Simulated Fill Rate)
$$\text{fill\_rate}_{qb+1} = \begin{cases} \text{DEGENERATE}, & \text{if } N_{\text{eligible}} < 30 \\ \frac{N_{\text{simulated\_filled}}}{N_{\text{eligible}}}, & \text{if } N_{\text{eligible}} \ge 30 \end{cases}$$
- **成交定义**：候选在 $q_b$ 计算时预期毛利 $>0$，且在紧接着的下一个 canonical 区块 $b+1$ 终态 $q_{b+1}$ 重新回测时，依然无滑点击穿、未发生流动性枯竭且重测毛利仍 $>0$。
- **未成交定义**：在 $q_{b+1}$ 状态下因价格移出区间、流动性耗尽或竞对交易先入导致利润变为负值或抛出 revert。

### 2.3 每小时模拟毛利 (Simulated Gross Per Hour)
$$\text{gross\_per\_hour} = \frac{\sum_{i \in \text{Filled}} \text{gross\_profit}(i)}{T_{\text{duration\_sec}} / 3600.0}$$
- **严禁事项**：**绝对禁止拿对手套利者的链上获利金额算作我方的可执行期望价值（EV）**。必须以本地三腿精确定价引擎在真实终态储备下重算的结果为唯一依据。

---

## 3. Phase Timing 字段完整 Schema

每个 3-leg 候选从产生到 $q_{b+1}$ 结算，完整生命周期包含如下精确纳秒级（Nanoseconds, UNIX epoch）时间戳字段：

```json
{
  "$schema": "https://json-schema.org/draft/2020-12/schema",
  "title": "W3LegCandidatePhaseTiming",
  "type": "object",
  "required": [
    "candidate_id",
    "block_number",
    "block_hash",
    "timing_ns",
    "eligibility",
    "states"
  ],
  "properties": {
    "candidate_id": {
      "type": "string",
      "description": "候选唯一UUID或哈希标识符"
    },
    "block_number": {
      "type": "integer",
      "description": "候选触发所在的 Canonical 区块高度"
    },
    "block_hash": {
      "type": "string",
      "pattern": "^0x[0-9a-fA-F]{64}$",
      "description": "候选触发所在的 Canonical 区块哈希"
    },
    "timing_ns": {
      "type": "object",
      "required": [
        "t_ws_receive_ns",
        "t_log_parse_ns",
        "t_poolgetter_req_ns",
        "t_poolgetter_resp_ns",
        "t_gate_pass_ns",
        "t_enum_start_ns",
        "t_enum_end_ns",
        "t_quote_start_ns",
        "t_quote_end_ns",
        "t_candidate_emit_ns"
      ],
      "properties": {
        "t_ws_receive_ns": {
          "type": "integer",
          "description": "本地 WebSocket 收到触发消息帧的时间戳"
        },
        "t_log_parse_ns": {
          "type": "integer",
          "description": "解析完成触发日志的时间戳"
        },
        "t_poolgetter_req_ns": {
          "type": "integer",
          "description": "向本地 Nitro 8548 发起只读 PoolGetter 批量拉取的时间戳"
        },
        "t_poolgetter_resp_ns": {
          "type": "integer",
          "description": "收到 PoolGetter 状态数据的时间戳"
        },
        "t_gate_pass_ns": {
          "type": "integer",
          "description": "通过同 Hash 校验与动态 Tick 范围准入的时间戳"
        },
        "t_enum_start_ns": {
          "type": "integer",
          "description": "启动 3-leg 闭包拓扑图遍历枚举的时间戳"
        },
        "t_enum_end_ns": {
          "type": "integer",
          "description": "完成环路闭包枚举的时间戳"
        },
        "t_quote_start_ns": {
          "type": "integer",
          "description": "启动本地三腿高精度定价引擎的时间戳"
        },
        "t_quote_end_ns": {
          "type": "integer",
          "description": "完成三腿定价计算的时间戳"
        },
        "t_candidate_emit_ns": {
          "type": "integer",
          "description": "组装候选实体并写入 Journal 队列的时间戳"
        },
        "t_qb1_receive_ns": {
          "type": "integer",
          "description": "收到下一个 Canonical 区块 b+1 头的时间戳（可选）"
        },
        "t_qb1_eval_ns": {
          "type": "integer",
          "description": "在 b+1 终态完成模拟成交回测的时间戳（可选）"
        }
      }
    },
    "eligibility": {
      "type": "object",
      "required": ["is_eligible", "status_code"],
      "properties": {
        "is_eligible": { "type": "boolean" },
        "status_code": {
          "type": "string",
          "enum": [
            "ELIGIBLE",
            "UNKNOWN_FEE_OR_TAX",
            "UNKNOWN_GAS",
            "REORG_OR_FORK",
            "INSUFFICIENT_TICKS",
            "INCONSISTENT_BLOCK_HASH"
          ]
        },
        "rejection_detail": { "type": "string" }
      }
    },
    "states": {
      "type": "object",
      "required": ["qb_state_hash", "pools"],
      "properties": {
        "qb_state_hash": { "type": "string" },
        "qb1_state_hash": { "type": "string" },
        "pools": {
          "type": "array",
          "items": { "type": "string" },
          "minItems": 3,
          "maxItems": 3
        }
      }
    }
  }
}
```

---

## 4. 结论组装规则（禁止硬编码结论）

所有在报告和日志中呈现的结论性文字，**严禁在代码中写死任何静态肯定或否定句**。
所有语句必须采用参数化动态模板组装：

```python
# 示例：动态结论拼接逻辑（禁止静态字符串）
def assemble_verdict_summary(eligible_count: int, filled_count: int, n_threshold: int = 30) -> str:
    if eligible_count == 0:
        return f"分母退化（DEGENERATE）：有效候选数为 0，无法计算 qb+1 成交率与收益率。"
    if eligible_count < n_threshold:
        ratio = filled_count / eligible_count
        return f"样本量不足退化（DEGENERATE）：有效候选数 n={eligible_count} < 门槛 {n_threshold}，当前样本内成交比为 {ratio:.4f}（{filled_count}/{eligible_count}），已隔离排除出总判。"
    fill_rate = filled_count / eligible_count
    diff = fill_rate - 0.20 # 假设门槛 20%
    direction = "达到或超过" if diff >= 0 else "低于"
    return f"有效候选数 n={eligible_count}，qb+1 模拟成交数 {filled_count}，实测成交率为 {fill_rate * 100:.2f}%，较基准阈值 20.00% {direction} {abs(diff) * 100:.2f}%。"
```
- 明确：**结论为负（如成交率为 0%、有效分母不足、延迟超标）是预期且完全可接受的数据事实，严禁粉饰**。
