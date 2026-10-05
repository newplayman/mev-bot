# rh_quote

`rh_quote` 是对 live engine local2 报价路径（基于 commit `a6ba740` 即 final11 生产 oracle）的 **Bit-Exact（逐位一致）** Rust 纯函数移植库。

本 crate 基于 `rh_core`（AMM 状态类型与 V2 数学）以及 `rh_fastpath`（TickMath、SwapMath 及 V3/V4 tick step loop 算法），完整移植了 `local_prescreen_estimate` 及其传递调用的全部报价与预筛逻辑。

---

## 1. 变更说明：向 rust_fastpath 提出的修改 (Change requested of rust_fastpath owner)

为了使纯 Rust 库（如 `rh_quote`）能够在脱离 Python/PyO3 C-API 动态链接环境的情况下直接复用 `rust_fastpath` 的纯 Rust 核心算子（`tickmath`, `swapmath`, `local_quote` step loop 等），我们对 `rust_fastpath` 做了最小侵入式修改：

1. **Cargo.toml**:
   - 添加 `[features]`：`default = ["python"]`，`python = ["dep:pyo3"]`。
   - 将 `pyo3 = { version = "0.22", features = [...] }` 标记为 `optional = true`。
2. **src/lib.rs**:
   - 为 PyO3 导出函数、`#[pymodule]` 宏及 `conversion.rs` 包装模块添加 `#[cfg(feature = "python")]` 门控条件编译。
3. **兼容性保证**:
   - `rust_fastpath` 在默认 feature 下行为、对外 Python 接口及 `cargo test` 完全不变；
   - 允许下游通过 `rh_fastpath = { path = "../rust_fastpath", default-features = false }` 引入纯 Rust 依赖，免去 libpython 运行时链接依赖。

---

## 2. 移植函数清单与 Python 源码对照 (commit a6ba740)

所有函数逻辑均严格按 commit `a6ba740` 下 `tools/shadow/local_quote.py` 与 `tools/shadow/local_state.py` 实现：

| Rust 函数 / 类型 | 所在 Rust 模块 | Python 源文件与行号 (a6ba740) | 说明 |
| :--- | :--- | :--- | :--- |
| `LocalTickWindow`, `clamp_tick_window` | `src/tick_window.rs` | `tools/shadow/local_state.py#L32-L73` | 只读 TickWindow 查询与边界夹紧截断 |
| `UnsupportedV3Variants` | `src/unsupported.rs` | `tools/shadow/local_quote.py#L35-L66` | 过滤带有 hook/不支持特性的 V3 变体配置 |
| `model_family` | `src/leg_quote.rs` | `tools/shadow/local_quote.py#L69-L87` | 协议类型解析 (v2, v3, v4, unsupported) |
| `v4_effective_fee_pips` | `src/leg_quote.rs` | `tools/shadow/local_quote.py#L90-L101` | V4 有效费率计算（识别 0x800000 动态标志） |
| `v4_hooks_nonzero` | `src/leg_quote.rs` | `tools/shadow/local_quote.py#L104-L106` | 判断 V4 是否包含非零钩子地址 |
| `v4_calculate_swap_fee` | `src/leg_quote.rs` | `tools/shadow/local_quote.py#L109-L119` | V4 LP 费与协议费合并计算 |
| `v4_protocol_fee_for_direction` | `src/leg_quote.rs` | `tools/shadow/local_quote.py#L122-L131` | 解析 V4 双向协议费率 |
| `quote_leg_v2` | `src/leg_quote.rs` | `tools/shadow/local_quote.py#L134-L162` | V2 单腿恒定乘积报价 |
| `quote_leg_v3_v4` | `src/leg_quote.rs` | `tools/shadow/local_quote.py#L165-L270` | V3/V4 单腿离散流动性报价（复用 fastpath 步进循环） |
| `_quote_one_leg` (`quote_one_leg`) | `src/leg_quote.rs` | `tools/shadow/local_quote.py#L273-L330` | 路由单腿报价至 V2 或 V3/V4 |
| `local_quote_two_leg` | `src/two_leg.rs` | `tools/shadow/local_quote.py#L333-L417` | 双腿闭环套利组合报价与毛利计算 |
| `_mid_out_per_in` (`mid_out_per_in`) | `src/two_leg.rs` | `tools/shadow/local_quote.py#L420-L450` | 单腿边际中间价计算 |
| `_leg_fee_fraction` (`leg_fee_fraction`) | `src/two_leg.rs` | `tools/shadow/local_quote.py#L453-L476` | 单腿费率折算 |
| `_promising_directions` (`promising_directions`) | `src/two_leg.rs` | `tools/shadow/local_quote.py#L479-L525` | 边际价差方向筛选（判断方向 0 或 1 是否有望套利） |
| `search_optimal_size` | `src/two_leg.rs` | `tools/shadow/local_quote.py#L528-L627` | 黄金分割法搜索最优套利头寸大小 |
| `quote_units_to_usd_*` | `src/prescreen.rs` | `tools/shadow/local_quote.py#L630-L644` | 代币单位折算为美元（高精度 Banker's rounding） |
| `compute_net_profit_usd` | `src/prescreen.rs` | `tools/shadow/local_quote.py#L647-L690` | 扣除 Gas 与 L1 费用后的净利润计算 |
| `prescreen_margin_usd` | `src/prescreen.rs` | `tools/shadow/local_quote.py#L693-L701` | 计算基于 bps 及绝对下限的预筛安全裕度 |
| `prescreen_drop_bucket` | `src/prescreen.rs` | `tools/shadow/local_quote.py#L704-L717` | 丢弃原因聚合与归类 |
| `partial_grid_reason` | `src/prescreen.rs` | `tools/shadow/local_quote.py#L720-L731` | 网格评估不完整原因判定 |
| `is_partial_grid_interior` | `src/prescreen.rs` | `tools/shadow/local_quote.py#L734-L751` | 网格内部点缺失拓扑判定 |
| `prescreen_decide` | `src/prescreen.rs` | `tools/shadow/local_quote.py#L754-L880` | 基于网格估值的裁决判定与 Holdout 采样 |
| `local_prescreen_estimate` | `src/prescreen.rs` | `tools/shadow/local_quote.py#L883-L1134` | 生产级双向网格套利估值全流程 |

---

## 3. 保留的历史特性与关键设计 (Quirks Preserved)

1. **CPython `long_true_divide` 逐位一致性**:
   - 在 `quote_units_to_usd` 中，原 Python 代码执行 `units / (10**decimals)`。当 `units` 为大整数（如超大 `U256`）时，CPython 源码的 `float_from_py_long` 算法先从大整数商直接提取 53 位 IEEE 754 尾数，再依据最低位与余数执行最近偶数舍入（Banker's rounding）。
   - 若直接将 `U256` 转换为 `f64` 后再做除法，会出现 1 ULP 的双重舍入误差。
   - `rh_quote::types::cpython_int_div_signed` 实现了等价的二进制位移与商求取，保证了所有美元折算结果与 CPython 逐位 100% 一致。
2. **`search_optimal_size` 的 `-1` Sentinel 特性**:
   - Python 代码中 `best_p = -1`。在黄金分割及探针迭代中，仅当 `p > best_p` 时更新最优毛利。
   - 若所有探测点的毛利均为负（例如利润全为负或不可行返回的 `-10**18`），`best_p` 不会被负利润覆盖，最终返回 `best_x = 0, best_p = -1`。Rust 实现严格保留了这一哨兵值语义。
3. **Uniswap V4 动态费率标志 (`0x800000`) 隔离**:
   - Uniswap V4 动态费率池的池元数据中会标记 `fee_pips & 0x800000 != 0`。此标志不能直接输入底层 tick step loop（否则会导致 `1_000_000 - fee_pips` 溢出）。
   - 移植代码通过 `v4_effective_fee_pips` 正确捕获该状态，在动态费率未解析时返回 `None` 并报 `V4_DYNAMIC_FEE_UNRESOLVED`，不破坏底层计算。
4. **确定性时钟注入**:
   - 原 Python 代码中使用了 `time.perf_counter_ns()` 与 `time.monotonic_ns()` 计算耗时与窗口老化时长。
   - `rh_quote` 通过 `Clock` trait 与 `MockClock` 使得时钟完全可控；在向量生成器中同步 monkeypatch Python 时钟，确保所有跨系统向量对比位精度一致。

---

## 4. 差异化测试与验证 (Differential Vectors)

通过 `rh_quote/tools/gen_vectors.py` 从 commit `a6ba740` pristine oracle（解压至 `/tmp/a6ba740_oracle` 严禁 fastpath 污染）生成向量：

1. **确定性检验**:
   - 连续运行生成器两次，产生的所有 `.json` 文件 sha256 绝对一致：
     - `leg_vectors.json`: `0834d94371d9bcf9f5c4e97bba780d8e8827b58cb180aa8770ca7394bb5bb3a9` (8.72 MB)
     - `two_leg_vectors.json`: `04328990211751bde9fe2b8810955966e85ed531e04449a3343daa4e3bdb78e0` (3.59 MB)
     - `prescreen_vectors.json`: `08eb769c9e333ba680336417bf9397bda92832c46639d3eb8b9071085672f8d6` (2.87 MB)
     - 总大小: 15.18 MB (< 20 MB)。
2. **测试结果**:
   - `tests/leg_vectors.rs`: `leg 20000/20000 passed`
   - `tests/two_leg_vectors.rs`: `two_leg 3000/3000 passed`
   - `tests/prescreen_vectors.rs`: `prescreen 1000/1000 passed`
   - `tests/unit_tests.rs`: `9 passed; 0 failed`
   - 全测试集 100% 通过（24,000 / 24,000 用例逐位一致）。

---

## 5. 潜在风险与注意事项 (Open Risks)

1. **浮点库实现跨平台微小差异 (libm vs standard)**:
   - 黄金分割常数 `(5.0f64.sqrt() - 1.0) / 2.0` 在 x86_64 与 aarch64 (Apple Silicon) 下与 CPython 的 IEEE-754 双精度浮点表现一致。但若未来引入更复杂的超越函数（如 `ln`, `exp`），不同平台的底层 libm 可能存在 1 ULP 的尾数漂移。当前已通过预设常数及对齐舍入规避。
2. **动态费率与未支持钩子**:
   - 当前针对含复杂第三方 hook 的 V4 池，策略按 Python 现行逻辑标记为 `UNSUPPORTED_PROTOCOL` 或按 `hooked_policy` 处理，未直接在本地执行合约模拟。
