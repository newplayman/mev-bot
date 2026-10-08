# T009: UniswapX 端到端前向订单评估与运行时前置条件粘合报告

## 1. 评估背景与核心架构

本模块 (`tools/chain_census/t009_uniswapx_forward_eval.py`) 针对真实捕获的前向订单数据集 (`T009_uniswapx_v3_forward/captures.jsonl`) 执行端到端完整求值。本评估旨在将 UniswapV3 AMM 几何流动性报价与链上同区块高度 (Same-Head) 的运行时前置条件严格粘合，杜绝过去单腿重试或虚构利润保证的局限。

### 核心处理链路
```
captures.jsonl (前向捕获)
  ├── 1. 独立规范 ABI 解码与 EIP-712 哈希 / Cosigner 签名恢复
  ├── 2. EIP-1898 严格观测解码 (Chain 4663, Pre/Post Header 一致性, 6-Getter RPC 结构)
  ├── 3. 同 Head 原始 runtime_calls 验证 (Permit2 nonceBitmap, ERC20 balance, allowance)
  ├── 4. 全量所选 V3 候选池报价 (非仅最高 L, 寻找最大实际产出)
  ├── 5. 同 Head 确切需求计算 (NonlinearDutchDecayLib, Cosigner Override, ExclusivityLib 严格 0-Override)
  ├── 6. Native 原生资产隔离 (严禁静默映射 WETH, 标记 CONDITIONAL_GEOMETRY_ONLY)
  └── 7. 动态判据组装与退化报告 (纯数值与差值驱动，零硬编码死字)
```

---

## 2. 数据集冻结与规范验证

- **捕获文件路径**: `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_uniswapx_v3_forward/captures.jsonl`
- **文件 SHA-256**: 在评估运行时刻独立冻结计算并持久化至产物报告。
- **独立解码与校验指标**:
  - 样本总体: $n = 15$
  - 规范 ABI Tuple 解码并重新编码恒等性核对: $n_{\text{abi}} = 15$，差值 $= 0$
  - 独立 EIP-712 OrderHash 吻合: $n_{\text{eip712}} = 15$，差值 $= 0$
  - 协签者 (Cosigner) 签名独立恢复吻合: $n_{\text{cosigner}} = 15$，差值 $= 0$
  - 拥有观测捕获数据 (Observations Capture): $n_{\text{cap}} = 11$
  - 缺失捕获（网络超时或未配置 direct V3 metadata）: $n_{\text{nocap}} = 4$

---

## 3. 同 Head 运行时前置条件 (Runtime Prerequisites) 诊断

在同 head 下对原始 `runtime_calls` 进行严格分析：

1. **Permit2 Nonce 状态与 API 状态背离**:
   - 调用方法: `nonceBitmap(address, uint256)` (Selector `0x4fe02b44`，目标合约 `0x000000000022d473030f116ddee9f6b43ac78ba3`)。
   - Calldata 严格匹配: `swapper` 与 `wordPos = nonce >> 8`。
   - 位判定: 提取第 `bitPos = nonce & 0xff` 位。
   - 结果: 在提供 raw runtime_calls 的 4 笔订单中，检测到 2 笔订单其对应的 nonce bit 已置位为 `1`（例如 Record 11，返回 word `0x1ff`，第 8 位为 1）。
   - 裁决: 虽然 API 标记状态为 `orderStatus: "open"`，但链上 Permit2 状态证实该订单已成交或已撤单 (`ALREADY_FILLED_OR_CANCELLED`)，直接否决其实盘可行性。
   - Clear Bit 判定: 仅当 bit 为 `0` 时判定为 `CLEAR_BIT_NONCE_AVAILABLE`；缺失 runtime_calls 时严格标为 `UNKNOWN_NOT_ZERO`，绝不假定为 0。

2. **ERC20 余额 (balanceOf) 与授权 (allowance)**:
   - 校验 selector `0x70a08231` 及 `0xdd62ed3e`，验证 target 为输入代币、owner 为 swapper、spender 为 Permit2。
   - 严格比较 `balance_raw >= effective_input_amount` 与 `allowance_raw >= effective_input_amount`。

3. **历史区块 Fill 事件交叉印证**:
   - 严格检索 `fill_context_capture` 中近 64 区块的 `eth_getLogs`，比对 topic `0x78ad7ec3fb12aa84333b2ac9449f87c1cb08e3ebf6111f44a107ef46639d6cf1`、orderHash、swapper，且 `log.blockNumber <= head.number` 及 `removed == False`。

4. **不支持的输入曲线与 Gas 调整**:
   - 当 `input.adjustmentPerGweiBaseFee != 0` 或 `input.curve` 包含非零相对金额时（例如 Record 11 相对金额为 `-257219497`），严格标记为 `UNKNOWN_CURVED_INPUT_UNSUPPORTED`，严禁静默套用 baseInput。

---

## 4. 全候选池报价与选优证明 (Best Output != Highest Liquidity)

评估模块遍历观测数据中的所有候选池，在安全当前 `tickSpacing` 内部（保守边界 `>=` 剔除，不依赖未证明的 tickBitmap）使用纯整数数学报价：

- **多候选池评估记录数**: $n = 9$。
- **最佳产出池不同于最高流动性池的样本数**: $n = 5$。
- **典型实证 (Record 1)**:
  - 候选池 A (`0x18166f55578d20c526b1cfb3243003c1d1066aaa`): 费用 $= 500$ ($0.05\%$)，流动性 $L = 4,541,839,928,815,199,542$，实际 AMM 产出 $= 7,756,398,649$。
  - 候选池 B (`0x3a220c37d889313873c04e3afc94464b2766d6b6`): 费用 $= 3000$ ($0.30\%$)，流动性 $L = 5,215,397,649,476,080,614$，实际 AMM 产出 $= 7,755,860,451$。
  - **数值对比**: 候选池 B 的流动性 $L$ 显著高于候选池 A（差值 $+673,557,720,660,881,072$），但因费用较高，候选池 A 的实际兑出量高出 $+538,198$。
  - **结论**: 确证了必须全量报价全部所选池，按实际净兑出量选优，而非盲目选取最高流动性池。

---

## 5. 独占性与确切需求输出计算

根据 `ExclusivityLib.sol` 与 `V3DutchOrderReactor.sol`：
- 若订单处于独占期内 (`head_number <= decay_start_block`) 且调用者非指定独占 Filler：
  - 若 `exclusivityOverrideBps == 0`，合约直接 revert `NoExclusiveOverride()`，严格判定为 `EXCLUSIVE_BLOCKED_STRICT_0_OVERRIDE`，需求置 0 且不可撮合。
  - 若 `exclusivityOverrideBps > 0`，按 $(decayed\_output \times (10000 + override\_bps) + 9999) // 10000$ 上调价格。
- 若独占期已过或无独占者，正常计算非线性荷兰衰减曲线。
- **数值剩余量 (raw AMM remaining)**:
  $\text{raw\_amm\_remaining} = \text{best\_raw\_amm\_output} - \text{exact\_required\_output}$。
  纯数值差值计算，杜绝虚构美元或年化收益率。在当前历史样本中，所有可报价样本的 AMM 产出均小于所需需求（差值为负，例如 Record 1 差值 $-20,365,456$）。

---

## 6. Native 原生资产隔离

- 当订单输出代币为原生代币地址 (`0x0000000000000000000000000000000000000000`) 时：
  - 严禁静默别名为 WETH (`0x0bd7d308f8e1639fab988df18a8011f41eacad73`)。
  - 需核验证明：固定 Head 下 Proxy Implementation 字节码与源码、WETH 封装路由提议、以及同 Head 原生资金储备。
  - 缺失上述溯源证明时，严格标记为 `CONDITIONAL_GEOMETRY_ONLY` / `UNKNOWN NativeBridge`，排除出实盘可行订单列表。

---

## 7. 动态判据合成与最终裁决

所有的裁决语句均由程序动态变量拼装生成，严禁写死任何结论。

- **样本总体**: $n = 15$
- **有效实盘候选数**: $n_{\text{live}} = 0$ (差值 $= 15$)
- **裁决结论**:
  当前前向捕获数据集下，有效实盘候选订单数为 0。全部前向样本均由于链上已成交/已撤单、逾期失效、独占阻止、AMM 输出不足、或 Native 桥接缺失而被排除。
  **结论为负是客观物理与链上事实的真实反映，完全可接受并符合预期，不予粉饰。**

---

## 8. 测试套件覆盖报告

测试文件 `tools/chain_census/test_t009_uniswapx_forward_eval.py` 包含 11 个独立测试，覆盖所有核心边界条件：

1. `test_eip712_hash_and_cosigner_recovery_canonical`: 验证 15 条记录规范 ABI、EIP-712 哈希和 Cosigner 恢复 100% 通过。
2. `test_used_nonce_and_api_open_contradiction`: 验证 Permit2 nonce bit 置位揭示 API "open" 虚假状态。
3. `test_deadline_expired`: 验证区块时间戳超过 deadline 准确判定 EXPIRED。
4. `test_strict_0_override_exclusivity_blocked`: 验证独占期内 override_bps == 0 严格阻止非独占调用。
5. `test_input_curve_unsupported`: 验证非零输入曲线衰减标记为 UNKNOWN。
6. `test_no_native_alias`: 验证原生代币绝不静默当作 WETH。
7. `test_canonical_head_validation`: 验证 Header 哈希变异、requireCanonical!=True、布尔型 RPC ID 均被拒绝。
8. `test_wrong_runtime_owner`: 验证 calldata 中 owner 与 swapper 不匹配时不予采纳。
9. `test_multiple_pools_best_by_actual_output_not_liquidity`: 验证实际最佳产出池与最高流动性池分离的情况。
10. `test_partial_jsonl_prefix`: 验证部分/截断 JSONL 前缀安全运行。
11. `test_real_captures_execution_and_schema`: 验证真实捕获端到端执行、文件产出与 Schema。

**测试执行状态**: 11 passed in 0.44s (100% 通过)。

---

## 9. 产物交付清单

- 执行引擎: `tools/chain_census/t009_uniswapx_forward_eval.py`
- 单元测试: `tools/chain_census/test_t009_uniswapx_forward_eval.py`
- 规格文档: `ops/tri3/T009_UNISWAPX_FORWARD_EVAL_CN.md`
- 产物目录: `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_uniswapxforwardeval/`
  - `forward_evaluation_report.json`
  - `schema_t009_forward_eval.json`
  - `verdicts_summary.json`
