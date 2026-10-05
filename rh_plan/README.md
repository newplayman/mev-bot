# rh_plan: ArbExecutorV2 实时计划与守卫推导引擎 (Rust Port)

`rh_plan` 是 ArbExecutorV2 实时交易计划（Live ArbPlan）构建、守卫状态推导（PoolGuard Derivation）及 ABI Calldata 编码的逐字节（bit-exact）Rust 移植库。

本 crate 为纯计算库，**不包含**任何私钥、密钥管理、签名算法或网络 RPC 依赖。

---

## 1. 核心模块与 Python 移植溯源对照

| Rust 模块 / 函数 | Python 源文件及行号 | 功能说明 |
| :--- | :--- | :--- |
| `rh_plan::plan::build_live_plan` | `tools/live/live_plan.py` L318–L677 | 计划构建核心入口与 13 项计划阶段准入拒绝校验 |
| `rh_plan::math::compute_gross_min_profit` | `tools/live/live_plan.py` L220–L248 | 毛利底线（minProfit）精确有理数/向上整取计算 |
| `rh_plan::math::compute_residual_bps` | `tools/live/live_plan.py` L517–L524 | 残余安全边际 bps 计算（支持 once 与 double 两种 gas 扣除模式） |
| `rh_plan::leg::classify_leg` | `tools/live/live_plan.py` L269–L290 | Leg 字节长度分类（20/32 字节 V3，96 字节 V2，160 字节 V4） |
| `rh_plan::leg::extract_leg_target_info` | `tools/live/arbplan.py` L649–L670 | 提取 leg 目标类型、地址及 pool_id（keccak-256） |
| `rh_plan::range_guard::resolve_plan_leg_direction` | `tools/live/range_guard.py` L50–L95 | 解析每条腿的交易方向（zeroForOne）、费用及目标信息 |
| `rh_plan::range_guard::compute_v3_v4_bounds` | `tools/live/range_guard.py` L98–L144 | V3/V4 sqrtPrice 动态守卫区间 [lo, hi] 整数平方根精确推导 |
| `rh_plan::range_guard::compute_v2_reserves_box` | `tools/live/range_guard.py` L146–L211 | V2 (reserve0, reserve1) 2D 矩形安全区间整数平方根精确推导 |
| `rh_plan::abi::encode_execute_arb_guarded` | `tools/live/arbplan.py` L598–L642 | `executeArbGuarded` ABI calldata 编码（选择器 `0x38c73b70`） |
| `rh_plan::abi::encode_execute_arb` | `tools/live/arbplan.py` L450–L505 | `executeArb` 模拟 calldata 编码（选择器 `0x5e24f239`） |

---

## 2. 算法设计与精度保证 (First Principles)

在 Python `range_guard.py` 中，V2/V3/V4 守卫边界采用 `decimal.Context(prec=80)` 计算开方与取整。
本 crate 利用严格的数论恒等式将实数域开方转换为了纯整数大数开方运算：

对于任意非负整数 $s_0$ 及有理数 $p/q > 0$：
- 向下取整：
  $$\lfloor s_0 \sqrt{p/q} \rfloor = \lfloor \sqrt{\lfloor s_0^2 p / q \rfloor} \rfloor$$
- 向上取整：
  $$\lceil s_0 \sqrt{p/q} \rceil = \lceil \sqrt{\lceil s_0^2 p / q \rceil} \rceil$$

该公式在离散整型域具有严格无偏一致性，消除了一切浮点截断与跨平台 libm 浮点实现差异。

---

## 3. 黄金基准验证结果

对照 `tools/live/golden/p2_golden_15dbb6e.jsonl`（包含 370 个成功用例与 13 个计划拒绝用例）：

- **成功用例（OK Cases）**：`370 / 370` 通过
  - `legA`, `legB`, `tokenQuote`, `tokenBase`, `direction`, `amountIn`, `minProfit`, `deadline`, `maxBlockNumber` 逐字段完全一致。
  - `guards` 数组长度、`kind`、`target`、`poolId`、`lo`、`hi`、`which` 逐字段完全一致。
  - `calldata_hex`（executeArbGuarded）逐字节完全一致。
  - `sim_calldata_hex`（executeArb）逐字节完全一致（前缀统一为 `0x5e24f239`）。
- **计划拒绝用例（Plan Refusals）**：`13 / 13` 通过
  - 13 条独立拒绝规则触发并比对 `reject_code`，全部一致。

---

## 4. 编译与测试命令

```bash
# 运行全部测试
cargo test --release -- --nocapture

# 运行代码规范检查
cargo clippy --all-targets -- -D warnings

# 发布版本构建
cargo build --release
```
