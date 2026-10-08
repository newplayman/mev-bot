# TASK STATUS: T010 Ramses Tri Closure (三池三币闭环兑换状态审计)

## 1. 任务概述与规范修正说明
- **任务名称**: `T010_RAMSES_TRI_CLOSURE`
- **继承基线**: Commit `11170027455d9af9ca221f220425b37b4d52ec80`
- **规范修正 (Spec Correction)**:
  - 修复先前将 Top 1 误解为按 `liquidity` 选出单池的歧义（不同代币单位的 $L$ 不可直接比较排名）。
  - 明确 Top 1 是历史记录的第一组三池三币闭环（Triangular Cycle）。
  - 原单池交付（`T010_ramsesswapclosure/` 及相关代码测试）完整保留，未被覆盖。
- **真实三池**:
  1. `0x6bbaaa39eaa3dd49a8d2721798b120f2f25cdff0`
  2. `0x9b977d504d94cf1efbee30531392545fa55349ab`
  3. `0xcec34dbf52dbea7b78204c0cb2e7277335b8a5f3`
- **固定起始/结算代币**: `0x5fc5360d0400a0fd4f2af552add042d716f1d168`

---

## 2. 状态同 Hash 证明与 ABI Canonical Decode
- **Chain ID**: 4663 (`0x1237`)
- **Block Hash**: `0xaad14e15f7636cf800ee422bffc839a07c10df3c7aecb15f43c724e254181e85`
  - `head.hash == samehash_post_header.hash`，`diff = 0`。
- **源码文件比对**:
  - 3 个池底层 34 个 `.sol` 文件逐一比对 SHA256，差异集合大小为 0（`diff = 0`）。
- **独立重编译状态**: `NOT_RUN`（忠实记录源元数据事实）。
- **feeProtocol 语义与边界**:
  - ABI 为 `uint24`，链上实际读取值均为 `50000`（5.0%），分母为 `1_000_000`。
  - 源码证明协议费切分自手续费，不影响用户输入输出。若使用 Uniswap V3 的 uint8 解码器会触发边界溢出。

---

## 3. 三腿闭环兑换计算实证 (Actual State)
- **总判决**: `STATUS=EVALUATED; TOTAL_SIZES=10; SUCCESSFUL_WITHIN_BOUND=9; PROFITABLE=0; UNPROFITABLE=9; NEUTRAL=0; UNKNOWN_BOUNDARY=1; DEGENERATE=0`
- **单区间不变量 (Single Interval Invariant)**:
  - 9 档在边界内成功计算；
  - 1 档（正向 10000000）第 2 腿触及边界触发 `UNKNOWN_BOUNDARY_EXCEEDED`，严格返回 `None`，不产生假亏；
  - 纯数学 Gross 均为整数减法（`final_output - start_input`），因交易手续费摩擦呈现负数，不粉饰，符合客观规律；
  - 税费、Gas、执行器持续保持 `UNKNOWN`（`TAX_UNPROVEN_GAS_UNPRICED`），严禁宣称为可交易净 EV。

---

## 4. 全套测试执行结果 (Pytest)
- **测试命令**: `pytest tests/test_t010_ramses_swap_closure.py tests/test_t010_ramses_tri_closure.py -p no:cacheprovider -o tmp_path_retention_count=1000000 -o tmp_path_retention_policy=all`
- **退出状态码 (Exit Code)**: `0`
- **测试结果摘要**:
  - 原单池测试: 14 passed
  - 新三腿闭环测试: 8 passed
  - 总计: `22 passed in 0.07s`
- **覆盖特性**:
  - 闭环 Token 链接与方向自动推导
  - 坏顺序与断裂拓扑异常拒绝
  - Synthetic 正负 Gross 完全翻转
  - 某 Leg 跨界 None 严格传播
  - 同 Hash 篡改检测与 feeProtocol uint24 边界
  - 整数截断与退化判定排除

---

## 5. 产物目录与文件路径
主产物目录：`/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T010_ramsestriclosure`
- `REPORT_T010_RAMSES_TRI_CLOSURE_CN.md` (完整中文审计报告)
- `t010_ramses_tri_closure_summary.json` (审计汇总 JSON)
- `t010_ramses_tri_finite_quote.json` (三腿有限区间双向报价表)
- `t010_ramses_tri_math_matrix.json` (底层源码定位与数学矩阵)
- `t010_ramses_tri_actual_vs_synthetic.json` (实证 vs Synthetic 场景分表)
- `raw_inputs/` (原始三池状态与元数据快照)
