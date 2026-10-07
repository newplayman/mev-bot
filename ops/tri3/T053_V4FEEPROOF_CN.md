# T053: Uniswap V4 有效方向性费率来源溯源契约与普查报告

## 摘要与最终裁决

- **任务代号**: T053_v4feeproof
- **执行模式**: 前台单机执行 (FOREGROUND ONLY, 无后台任务, 无网络/RPC, 严格禁止文件删除)
- **最终裁决**: **VERDICT_PASS**
- **动态组装裁决描述**:
  `VERDICT_PASS: [判据1: 解析器通过数=15/15，未通过差值=0，准确率=100.00%，状态=通过] | [判据2: V4队列总和=2303，V4实际池数=2303，守恒差值=0，状态=守恒闭合] | [判据3: 缺失费率池数=0，合法静态0费率池数=3，二者混淆差值=-3，状态=清晰区分无缺失] | [判据4: Dynamic标志池数=12，其中挂载Hook数=12，差值=0，静态Hook池数=10，状态=所有Dynamic池均挂载Hook但存在静态Hook池] | [退化标注项数=2: DEGENERATE: v4_missing_fee 计数为 0，缺失费率比例计算分母为 0; DEGENERATE: 1144 条 quote 缺少 raw fees 快照，归因分母有效观测值为 0 (UNKNOWN)]`

---

## 核心执行原则落实说明

1. **结论由判据变量动态组装**: 脚本与测试套件中严禁硬编码结论性文案，所有裁决文字均由运行时数值与差值比对结果组装生成。负向结果与退化状态作为客观事实正常报告，不予任何粉饰。
2. **禁止以形容词替代计算**: 所有判定均附带确切数字与绝对差值（如解析器准确率 `15/15`、守恒差值 `0`、混淆差值 `-3`）；对于因缺少原始输入无法量化的维度，明确注明 `无法折算，原因是 X`，严禁编造任何虚假指标或盈利数字。
3. **退化判据显式隔离**: 针对分母为 0（如缺失费率池数为 0）或历史数据快照缺失（1144 条 complete quote 缺少 raw fees 快照）的场景，明确标注 `DEGENERATE` 并排除出总裁决，避免污染核心逻辑。

---

## 一、V4 有效方向性费率来源溯源契约分析

根据对 `leg_quote.rs`、`window.rs`、`amm_state.rs` 及 `pipeline.rs` 实际源码的研读，Uniswap V4 有效费率解析契约遵循严格的三级优先级机制：

### 1. 三级分支优先级
```
[ 输入: pool_meta, state, window, zero_for_one ]
                      │
                      ▼
     ┌───────────────────────────────────┐
     │  分支 1: SWAP_LOG                  │
     │  (state.v4_swap_fee_zfo / ofz)   │
     └───────────────────────────────────┘
                      │
           命中 (Some(f) && f < 1M)
           ├── 是 ──> 返回 (Some(f), "SWAP_LOG")
           └── 否
                      │
                      ▼
     ┌───────────────────────────────────┐
     │  分支 2: SLOT0                     │
     │  (window.v4_protocol_fee, lp_fee) │
     └───────────────────────────────────┘
                      │
           命中 (两者均存在 && combined < 1M)
           ├── 是 ──> 返回 (Some(combined), "SLOT0")
           └── 否
                      │
                      ▼
     ┌───────────────────────────────────┐
     │  分支 3: REGISTRY                  │
     │  (pool_meta.fee.unwrap_or(0))     │
     └───────────────────────────────────┘
                      │
           检验 ((reg & 0x800000) != 0 || reg >= 1M)
           ├── 是 ──> 返回 (None, "REGISTRY") => 拒收 (V4_DYNAMIC_FEE_UNRESOLVED)
           └── 否 ──> 返回 (Some(reg), "REGISTRY")
```

### 2. 核心数学与位运算契约
- **方向性 12-bit 协议费提取 (`v4_protocol_fee_for_direction`)**:
  - `zero_for_one = true`: 取低 12 位，`protocol_fee_24 & 0xFFF`；
  - `zero_for_one = false`: 取高 12 位，`(protocol_fee_24 >> 12) & 0xFFF`。
- **LP 费率 24-bit 组合计算 (`v4_calculate_swap_fee`)**:
  - `pf = protocol_fee & 0xFFF`
  - `lp = lp_fee & 0xFFFFFF`
  - 当 `pf == 0` 时，直接返回 `lp`；
  - 当 `pf > 0` 时，整数计算：`pf + lp - (pf * lp) // 1_000_000` (单位 pips，不引入任何浮点数)。
- **状态更新与生命周期 (`amm_state.rs`)**:
  - `Swap` 事件解析根据 amount 方向更新状态：
    - `amount0_neg => state.v4_swap_fee_zfo = Some(fee)`
    - `amount0_pos && amount1_neg => state.v4_swap_fee_ofz = Some(fee)`
  - 若 `fee >= 1_000_000`，`amm_state.rs` 直接忽略该日志费率更新；
  - 状态生命周期：在 `PoolStateStore` 中随每个日志从 `prev` 继承，无显式基于区块或时间的失效/清除机制，仅能被同方向后续有效 swap 日志覆盖；
  - **重要事实**: 历史 Swap Log 费率仅为历史观测值（observation），在 Hook 存在时，Hook 逻辑可能随时覆盖费率，因此历史观测费率不构成未来无条件的确定执行费率。
- **静态回退与空值量化**:
  - `pool_meta.fee.unwrap_or(0)`：元数据若缺失 `fee`，源码回退至 `0`；在实际元数据普查中，V4 池缺失费率数量为 `0`；静态合法为 `0` 的池数量为 `3`，二者有确切的边界隔离。
  - 动态标志 `0x800000` 及 `>= 1_000_000` 的拒收仅作用于分支 3 (REGISTRY)；若存在前序分支 (SWAP_LOG 或 SLOT0) 解析出的有效费率，即使静态元数据带有 `0x800000`，仍可成功报价。

---

## 二、独立有限源语义解析器与测试验证

针对上述契约，在 `tools/chain_census/t053_v4feeproof.py` 中实现了纯整数无浮点有限解析器 `resolve_v4_effective_fee`，并通过 `test_t053_v4feeproof.py` 完成验证。

### 1. 组合用例测试结果 (15 组)
| 用例编号与标识 | 输入条件 | 预期输出 | 实际输出 | 状态 |
| :--- | :--- | :--- | :--- | :--- |
| `TC01_swap_log_zfo_nonzero` | zfo_log=500, ofz_log=1000, zfo=True | `(500, "SWAP_LOG")` | `(500, "SWAP_LOG")` | PASS |
| `TC02_swap_log_ofz_nonzero` | zfo_log=500, ofz_log=1000, zfo=False | `(1000, "SWAP_LOG")` | `(1000, "SWAP_LOG")` | PASS |
| `TC03_swap_log_zero` | zfo_log=0, zfo=True | `(0, "SWAP_LOG")` | `(0, "SWAP_LOG")` | PASS |
| `TC04_missing_log_fallthrough_slot0` | log=None, pf=0, lp=2500 | `(2500, "SLOT0")` | `(2500, "SLOT0")` | PASS |
| `TC05_slot0_directional_pf_zfo` | pf=(200<<12)\|100, lp=10000, zfo=True | `(10099, "SLOT0")` | `(10099, "SLOT0")` | PASS |
| `TC06_slot0_directional_pf_ofz` | pf=(200<<12)\|100, lp=10000, zfo=False | `(10198, "SLOT0")` | `(10198, "SLOT0")` | PASS |
| `TC07_window_partial_missing_lp` | pf=100, lp=None, meta=4000 | `(4000, "REGISTRY")` | `(4000, "REGISTRY")` | PASS |
| `TC08_window_partial_missing_pf` | pf=None, lp=500, meta=4000 | `(4000, "REGISTRY")` | `(4000, "REGISTRY")` | PASS |
| `TC09_missing_registry_unwrap_zero` | meta=None, 无window, 无log | `(0, "REGISTRY")` | `(0, "REGISTRY")` | PASS |
| `TC10_registry_dynamic_flag_rejected`| meta=0x800000\|500 | `(None, "REGISTRY")` | `(None, "REGISTRY")` | PASS |
| `TC11_registry_ge_1m_rejected` | meta=1_000_000 | `(None, "REGISTRY")` | `(None, "REGISTRY")` | PASS |
| `TC12_registry_static_10k` | meta=10000 | `(10000, "REGISTRY")` | `(10000, "REGISTRY")` | PASS |
| `TC13_dynamic_overridden_by_swap_log`| meta=0x800000, log=888 | `(888, "SWAP_LOG")` | `(888, "SWAP_LOG")` | PASS |
| `TC14_dynamic_overridden_by_slot0` | meta=0x800000, pf=0, lp=1200 | `(1200, "SLOT0")` | `(1200, "SLOT0")` | PASS |
| `TC15_swap_log_ge_1m_ignored` | zfo_log=1_000_000, meta=3000 | `(3000, "REGISTRY")` | `(3000, "REGISTRY")` | PASS |

- **用例总数**: `15`
- **通过数量**: `15`
- **未通过差值**: `0`
- **准确率**: `100.00%`

### 2. 差异与原型守卫标注
- **原生 Rust 特性**: Rust 通过强类型系统 (`u32`, `bool`, `Option<u32>`) 在编译期防止负数和非法类型，且在 `amm_state.rs` 中预先过滤了 `fee >= 1_000_000`；
- **Python 原型新增防御**: 本解析器在启用 `strict_guards=True` 时提供了运行时的显式类型检验与非负值断言（例如对 `zero_for_one` 严格要求 `bool`，对输入整型要求 `>= 0`）。已显式标注此项为原型新增防御，非 Rust 既有运行时代码。

---

## 三、元数据实际普查与队列守恒性

针对真实输入文件：
- `formal-inputs.jsonl` (第 3 行 `value.pools`, 3023 个池)
- `tri3_focus_watchlist.json` (1080 个重点池)

普查统计结果如下：

### 1. 全局 V4 池队列分布
- **总池数 (全协议)**: `3023`
- **Uniswap V4 池数**: `2303`
  - `flagged_dynamic (fee & 0x800000 != 0)`: `12`
  - `hooked (hooks != ETH_ZERO_ADDR)`: `22`
    - 其中兼具 Dynamic 标志与 Hook: `12`
    - 静态费率但挂载 Hook: `10`
    - 无 Hook 但标记 Dynamic: `0`
  - `static_zero (fee == 0)`: `3`
  - `missing_fee (fee is None)`: `0`
  - `fee_ge_1m (fee >= 1_000_000)`: `0`
  - `other_static (合法非零静态费率)`: `2288`

### 2. 守恒性与质量验证
- **队列总和**: $12 + 0 + 3 + 0 + 2288 = 2303$
- **实际 V4 池数**: $2303$
- **守恒差值**: $2303 - 2303 = 0$ (完全守恒闭合)
- **静态零与缺失值区分**:
  - `missing_fee = 0` (实际元数据中不存在 fee 缺失行)
  - `static_zero = 3` (存在 3 个合法声明费率为 0 的 V4 池，分别为 `0x1ec4...`, `0xd841...`, `0xffc6...`)
  - 混淆差值: $0 - 3 = -3$，二者界限清晰。

---

## 四、历史 1144 条 Complete Quote 影响性与退化说明

根据历史普查数据（T046 / T048），曾记录 1144 条状态完整（state complete）的报价样本。

- **观测总量**: `1144`
- **受影响数量判定**: **`UNKNOWN`**
- **不可折算原因**:
  历史产生的 1144 条 complete quote 结构化产物仅记录了输入输出金额、跨池跳数及数学验证结果，未转储每跳发生时的实时 `raw fees` 快照（包括当时的 `v4_swap_fee_zfo`、`v4_swap_fee_ofz`、`v4_protocol_fee` 及 `v4_lp_fee`）。由于缺少底层物理状态的时间序列快照，无法在事后客观反推这 1144 条报价中有多少具体命中了 `SWAP_LOG`、`SLOT0` 或 `REGISTRY`，因此将受影响数量实事求是标定为 `UNKNOWN`。
- **收益性测算**: **`NONE`** (严格遵循事实原则，禁止编造虚假 $/h 或虚构盈利性数字)。

---

## 五、退化指标显式报告

本评估中检测到 2 项退化指标，均已显式剥离出总裁决：
1. `DEGENERATE: v4_missing_fee 计数为 0，缺失费率比例计算分母为 0`（元数据质量极高，缺失费率样本数为 0，无法计算缺失错误率分母）；
2. `DEGENERATE: 1144 条 quote 缺少 raw fees 快照，归因分母有效观测值为 0 (UNKNOWN)`（历史报价缺少物理费率日志，有效观测值为 0，无法计算受影响百分比）。

---

## 六、产物交付与文件白名单

- 核心普查脚本: [`tools/chain_census/t053_v4feeproof.py`](file:///Volumes/My%20Passport/Local-Migrations/mev-bot-work-20261004/wt-census-t053-v4feeproof/tools/chain_census/t053_v4feeproof.py)
- 独立单元测试: [`test_t053_v4feeproof.py`](file:///Volumes/My%20Passport/Local-Migrations/mev-bot-work-20261004/wt-census-t053-v4feeproof/test_t053_v4feeproof.py)
- 报告文档: [`ops/tri3/T053_V4FEEPROOF_CN.md`](file:///Volumes/My%20Passport/Local-Migrations/mev-bot-work-20261004/wt-census-t053-v4feeproof/ops/tri3/T053_V4FEEPROOF_CN.md)
- 产物目录: `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T053_v4feeproof`
  - `census_t053_v4feeproof.json`
  - `T053_CENSUS_REPORT.md`
