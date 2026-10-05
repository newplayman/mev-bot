# rh_core

`rh_core` 是从现有实盘交易引擎 Python 模块到 Rust 的比特级对齐（bit-exact）移植库。
作为 `rh-hotpath` 的核心组件，它负责在毫秒/微秒级热路径上维护 AMM 池状态快照、进行双池套利价差初筛判定，并执行精确的 Uniswap V2 恒定乘积整数数学运算。

---

## 模块构成

1. **`amm_state`** (`tools/shadow/amm_state.py`)
   - `classify_log_venue`: 基于 topic0 快速判定 EVM 日志来源（V2 Sync、V2 Swap、V3 Swap 两种变体、V4 Swap）。
   - `PoolState`: 单个 AMM 池的最新状态快照（价格、储备量、流动性、tick、区块高度、tx_index、更新序号及日志计数）。
   - `PoolStateStore::update_from_log`: 零网络纯内存状态更新机。包含 `(block, logIndex)` 单调防回滚门禁、日志级去重、V2 Swap 在同区块同交易内的 Sync 储备继承、以及 V4 双向 swapFee 独立追踪与前滚。
2. **`detect`** (`tools/shadow/detect.py`)
   - `judge_pair`: 双池套利机会初筛裁判。计算 `gap_bps`、`hurdle_bps` 与 `excess_bps`，判定价差超额是否落于合法区间 `(0, MAX_EXCESS_BPS_DEFAULT]` 且满足两池交易量门槛。
   - `MispriceSignal`: 裁判信号结构体，包含便宜池/昂贵池划分、费率、成交量与区块纳秒时间戳。
3. **`v2_math`** (`tools/shadow/amm_math/v2_math.py` & `tools/v2_quote_adapter.py`)
   - `resolve_v2_fee`: 费率解析器。优先匹配 `config/v2_fee_table.toml` 工厂表（含 verified 状态），未命中时降级读取注册表 `fee` 字段（基点 bps），缺失则返回 `UNSUPPORTED_V2_FEE_UNKNOWN`。
   - `compute_v2_amount_out` / `get_v2_amount_out`: Uniswap V2 `getAmountOut` 整数公式实现，内部使用 1024 位宽整数运算 (`ruint::Uint<1024, 16>`)，在 `U256::MAX` 极限储备与输入下杜绝溢出并保证向下取整与 Python 整数除法完全一致。
4. **`types`**
   - 提供 256 位无符号大整数 `ruint::aliases::U256`。
   - 提供 `u256_to_f64`：严格实现 IEEE 754 向偶数舍入（round-to-nearest-even），保证与 Python `float(int)` 的浮点比特模式完全一致。
   - 提供 `parse_hex_float`：无损解析 Python `float.hex()` 字符串，直接还原 IEEE 754 原始 64 位比特。
   - 定义高效借用型日志输入结构体 `LogRef`（`topics` 使用 `SmallVec<[[u8; 32]; 4]>` 避免堆内存分配）。

---

## 差异化测试套件 (Differential Vectors)

测试套件由 `rh_core/tools/gen_vectors.py` 确定性生成，直接以 Python 原版代码为 Oracle 基准生成期望输出，并通过固定随机种子保证可复现：

- **`v2_math.json`**: 20,000 个测试用例，覆盖工厂解析各分支（已验证、未验证、注册表降级、非法费率、缺失工厂）、边界情况（0 输入、0 储备、1、2^64-1、2^112-1、2^256-1 最大整数）及大规模随机组合。
- **`detect.json`**: 20,000 个裁判用例，覆盖等价池（价差 0）、负价/零价排除、超额正好为 0（价差等于摩擦）、超额正好在 50000 bps 上限、超额超限、成交量在 1000 USD 阈值边缘等边界。
- **`amm_state.json`**: 215 组真实捕获与合成日志序列（共计 1,177 条 EVM 日志），覆盖真实 V4 捕获日志、真实多区块混合日志、乱序/回退日志、重复日志、标记 `removed=True` 日志、未知池与不可解码日志。

验证运行：
```bash
# 向量生成（确定性验证：两次运行哈希必须一致）
python3 rh_core/tools/gen_vectors.py

# Rust 编译与测试验证
cd rh_core
cargo test --release
cargo clippy --all-targets -- -D warnings
```

---

## 继承的特性与怪异点 (Quirks Preserved)

为保证与线上 Python 引擎输出 100% 字节级一致，本库严格复刻了以下隐性行为与特性：

1. **`removed` 字段的处理**：在 `PoolStateStore.update_from_log` 中，Python 原版未对日志字典中的 `"removed": True` 做任何过滤或拦截，仍然正常解析并更新池状态。Rust 端口在 `LogRef` 中保留该字段，且在状态更新逻辑中保持相同行为，不做过滤。
2. **布尔值字符串大写 (`verified=True`)**：在 `resolve_v2_fee` 生成的 `source` 字符串中，Python 使用了 `(verified={entry['verified']})`，其 `str(bool)` 产出首字母大写的 `True`/`False`。Rust 端口在拼接 `source` 时显式输出 `"True"` 与 `"False"`，避免因 Rust 默认的 `"true"` 产生字符串比对分歧。
3. **`ratio ** 2` 浮点次方行为**：在 V3/V4 解析价格时，Python 使用 `(sqrt_p / (2**96)) ** 2`。在 CPython 实现中，该操作调用 C 标准库 `pow(ratio, 2.0)`，在特定临界值下与直接 `ratio * ratio` 存在末位尾数差异（由于两次相乘与幂函数内部舍入路径不同）。Rust 端口使用 `ratio.powf(2.0)` 确保与 Python 输出比特完全相同。
4. **单调时钟门禁中的缺失 `log_index` 处理**：当日志缺失 `logIndex` 字段时，Python 代码将其归一化为 `-1`。在对比 `(block, log_index) <= (prev.block, prev.log_index)` 时，缺失索引的日志不会覆盖已有索引的同区块日志。
5. **V2 Swap 储备继承约束**：V2 Swap 本身不直接包含池总储备，仅在同一区块、同一交易哈希、且 `log_index` 严格大于此前同交易 Sync 的条件下，才从前一个状态继承 `reserve0` 与 `reserve1`。如果交易哈希不匹配或跨区块，储备将被置为 `None`。
6. **V4 Swap 双向手续费独立保存与前滚**：根据 Swap 日志中交易者的转账方向（`amount0 < 0` 判定为 zeroForOne，`amount0 > 0 && amount1 < 0` 判定为 oneForZero），分别更新 `v4_swap_fee_zfo` 或 `v4_swap_fee_ofz`，并保留前一个状态中另一方向的最新手续费值。

---

## 开放风险与边界说明 (Open Risks)

1. **极端异常 tick 的解码**：对于非标准 ABI 或畸形日志，若 32 字节 tick 字段包含超出 `int24` 范围且超过 32 位有符号整数边界的数据，解码将按低 32 位有符号数读取。在合规的 Uniswap V3/V4 协议中（tick ∈ [-887272, 887272]），该行为是严格安全的。
2. **浮点运算架构依赖**：浮点比特一致性依赖于标准 IEEE 754 双精度行为及平台底层 libm `pow` 实现。在 macOS arm64 与 Linux x86_64 上已验证一致。

## Acceptance note (main brain, 2026-10-05)
- Target platform is Linux x86_64 (node host). Python's float `**` goes through the platform libm `pow`, so `detect.json` generated on macOS arm64 differs from the one generated on Linux; `v2_math.json` and `amm_state.json` are identical on both.
- Authoritative differential run = on the node host: `~/rh/live_venv_cc/bin/python rh_core/tools/gen_vectors.py` then `cargo test --release` → v2_math 20000/20000, detect 20000/20000, amm_state 215/215 sequences (1177/1177 logs) on 2026-10-05.
- Note: the crate `include_str!`s `config/v2_fee_table.toml` from the repo root, so builds need the repo's `config/` directory.
