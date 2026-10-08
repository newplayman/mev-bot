# T009: UniswapX 端到端前向订单评估与运行时前置条件粘合报告

## 1. 评估背景与核心架构

本评估模块 (`tools/chain_census/t009_uniswapx_forward_eval.py`) 针对真实捕获的前向订单数据集 (`T009_uniswapx_v3_forward/captures.jsonl`) 执行端到端完整求值。本评估旨在将 UniswapV3 AMM 几何流动性报价与链上同区块高度 (Same-Head) 的运行时前置条件严格粘合，杜绝过去单腿重试或虚构利润保证的局限。

### 核心处理链路
```
captures.jsonl (前向捕获原始流)
  ├── 1. 完整换行前缀冻结 (captures_frozen.jsonl + SHA-256 原子基准)
  ├── 2. 独立规范 ABI 解码与 EIP-712 哈希 / Cosigner 签名恢复
  ├── 3. EIP-1898 严格观测解码 (Chain 4663, Pre/Post Header 一致性, 6-Getter RPC 结构)
  ├── 4. 同 Head 原始 runtime_calls 逐项核验 (Permit2 eth_getCode, nonceBitmap, ERC20 balance, allowance)
  ├── 5. 源码 Keccak 动态计算 Fill 事件与 4-Topic/32-Byte 严格身份交叉印证
  ├── 6. 全量所选 V3 候选池报价 (非仅最高 L, 寻找最大实际产出, 统计仅限实际报价池 n>=2)
  ├── 7. 6-Word Slot0 未知解锁状态否决 (未认证 Venue 绝不可作为 LIVE 实盘候选)
  ├── 8. 同 Head 确切需求计算 (NonlinearDutchDecayLib, Cosigner Override, ExclusivityLib 严格 0-Override)
  ├── 9. Native 原生资产隔离 (严禁静默别名 WETH, 标记 CONDITIONAL_GEOMETRY_ONLY)
  └── 10. 动态判据组装与退化报告 (纯数值与差值驱动，零硬编码死字，负面结论客观反映)
```

---

## 2. 数据集原子冻结与规范验证

为了保证评估产物、汇总统计与外部引用消费的高度稳定与复现性，评估引擎在运行之初提取并持久化完整的换行前缀：

- **原始捕获路径**: `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_uniswapx_v3_forward/captures.jsonl`
- **原子冻结路径**: `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_uniswapxforwardeval/captures_frozen.jsonl`
- **冻结文件 SHA-256**: 独立计算并生成 `captures_frozen.jsonl.sha256`，杜绝动态抓取造成的 Report 与 Summary 记录数不一致问题。
- **独立解码与校验指标**:
  - 样本总体: $n = 26$
  - 拥有观测捕获数据 (Observations Capture): $n_{\text{cap}} = 22$
  - 缺失观测捕获（早期网络超时或未配置直连 V3 metadata）: $n_{\text{nocap}} = 4$
  - 规范 ABI Tuple 解码并重新编码恒等性核对: $n_{\text{abi}} = 26$，差值 $= 0$
  - 独立 EIP-712 OrderHash 吻合: $n_{\text{eip712}} = 26$，差值 $= 0$
  - 协签者 (Cosigner) 签名独立恢复吻合: $n_{\text{cosigner}} = 26$，差值 $= 0$
  - 时间戳状态: 缺失捕获记录由于无链上 Head 时间戳，严格标记 `is_expired = None`，杜绝伪造为有效 `False`；具备 Head 的记录中已过期样本 $n_{\text{exp}} = 0$。

---

## 3. 同 Head 运行时前置条件 (Runtime Prerequisites) 诊断

在同 Head 下对原始 `runtime_calls` 实施逐项字段的严格校验：

1. **Permit2 字节码同 Head 验证 (`eth_getCode`)**:
   - 对 `permit2_code_capture` 检查 `method == "eth_getCode"`、目标地址为 `0x000000000022d473030f116ddee9f6b43ac78ba3`、`blockHash == head_hash`、`requireCanonical == True`。
   - 字节码缺失或为空时，严禁通过实盘认证 (`PERMIT2_BYTECODE_MISSING_OR_EMPTY`)。
   - 在提供运行时调用的样本中，通过验证数 $n_{\text{p2\_code}} = 15$。

2. **Permit2 Nonce 状态与 API 状态背离**:
   - 调用方法: `nonceBitmap(address, uint256)` (Selector `0x4fe02b44`)。
   - 严格核验: 长度 138 字符 (Selector 10 + Owner 64 + WordPos 64)，前导 24 字符必须为干净 0，Owner 严格等于 `swapper`，WordPos 严格等于 `nonce >> 8`。
   - 位判定: 提取第 `bitPos = nonce & 0xff` 位。
   - 结果: 在具备 runtime_calls 的 15 笔订单中，检测到 10 笔订单其对应的 nonce bit 已置位为 `1` (`ALREADY_FILLED_OR_CANCELLED`)。
   - 裁决: 链上 Permit2 状态证实该订单已成交或已撤单，直接否决其实盘可行性。
   - 缺失保护: 仅当 bit 为 `0` 时判定为 `CLEAR_BIT_NONCE_AVAILABLE`；缺失 runtime_calls 或调用损坏时强制标为 `UNKNOWN_NOT_ZERO`，绝不假定为 0。

3. **ERC20 余额 (balanceOf) 与授权 (allowance)**:
   - 校验 selector `0x70a08231` 及 `0xdd62ed3e`，验证 target 为输入代币、owner 为 swapper、spender 为 Permit2，验证 24 字符干净零填充。
   - 比较 `balance_raw >= effective_input_amount` 与 `allowance_raw >= effective_input_amount`。
   - 返回结果若缺失强制报错，绝不把 missing result 当作 0。

4. **Fill 事件源码动态 Keccak 计算与 4-Topic/32-Byte 身份严格印证**:
   - 真实事件签名: `Fill(bytes32,address,address,uint256)`。
   - 源码动态哈希: `0x` + keccak(`b"Fill(bytes32,address,address,uint256)"`) = `0x78ad7ec0e9f89e74012afa58738b6b661c024cb0fd185ee2f616c0a28924bd66`（彻底废弃错误的静态硬编码哈希）。
   - 身份核验:
     - Log Address 必须等于 OrderInfo 中的 Reactor 合约地址。
     - Topics 长度严格等于 4: Topic 0 为 Fill 签名，Topic 1 为订单 OrderHash，Topic 2 为 Filler（24 零填充），Topic 3 为 Swapper（24 零填充且与订单一致）。
     - Data 长度严格等于 64 字符 (32 bytes uint256)，且数值严格匹配订单 Nonce。
     - 区块高度必须 `<= head_number` 且 `removed == False`。
   - 统计结果: 共有 $n_{\text{fill\_log}} = 17$ 笔订单经由近 64 区块历史 Fill 日志完全印证已成交。

5. **不支持特性排除**:
   - 非零输入曲线衰减或 BaseFee 调整订单 $n_{\text{curved}} = 3$，标记为 `UNKNOWN_CURVED_INPUT_UNSUPPORTED`，严禁静默当作 baseInput。
   - 多输出订单 $n_{\text{multi\_out}} = 0$；若存在多输出订单，强制标记 `UNKNOWN_MULTIPLE_OUTPUTS_UNSUPPORTED` 予以排除。

---

## 4. 全候选池报价与选优证明 (Best Output != Highest Liquidity)

评估模块遍历观测数据中的所有候选池，在安全当前 `tickSpacing` 内部（保守边界 `>=` 剔除，不依赖未证明的 tickBitmap）使用纯整数数学报价：

- **统计基准严格性**:
  最优池与最高流动性池的对比结论，**只针对实际成功报价池数 $\ge 2$ 的样本计算**，绝不把代币不匹配或被跳过的无效池计入分母。
- **有效报价池数 $\ge 2$ 的记录数**: $n_{\text{multi}} = 5$。
- **实际最佳产出池不同于最高流动性池的样本数**: $n_{\text{diff}} = 5$ (占比 $100.0\%$)。
- **典型实证 (Record 1)**:
  - 候选池 A (`0x18166f55578d20c526b1cfb3243003c1d1066aaa`): 费用 $= 500$ ($0.05\%$)，流动性 $L = 4,541,839,928,815,199,542$，实际 AMM 产出 $= 7,756,398,649$。
  - 候选池 B (`0x3a220c37d889313873c04e3afc94464b2766d6b6`): 费用 $= 3000$ ($0.30\%$)，流动性 $L = 5,215,397,649,476,080,614$，实际 AMM 产出 $= 7,755,860,451$。
  - **数值对比**: 候选池 B 的流动性 $L$ 显著高于候选池 A（差值 $+673,557,720,660,881,072$），但因费用较高，候选池 A 的实际兑出量反而高出 $+538,198$。
  - **结论**: 确证了必须全量报价全部所选池，按实际净兑出量选优，而非盲目选取最高流动性池。

---

## 5. 6-Word Slot0 未认证 Venue 否决与余额/授权局限性

1. **6-Word Slot0 未知解锁状态否决**:
   - 观测数据中部分池的 `slot0` 返回 6 个 Word（缺少 UniswapV3 标准第 7 个 Word `unlocked`）。
   - 此时 `unlocked` 状态为 `UNKNOWN`，`is_uniswap_certified = False`。
   - 规则确立：即使该池在几何上产生了正产出，若最优池为 6-Word Slot0 未认证 Venue，**绝不可标记为 LIVE 实盘候选**，强制追加原因 `BEST_POOL_VENUE_SLOT0_6WORD_UNKNOWN_UNLOCKED`。
2. **“余额/授权足够 + Nonce 可用”仍然不足以作为 LIVE 候选**:
   - 数据实测表明：在 Record 10、13、16 等样本中，即便 Swapper 余额充足 (`bal_sufficient == True`)、授权充足 (`allow_sufficient == True`) 且链上 Nonce 位未被使用 (`clearbit == True`)，订单仍然因以下客观原因被完全排除：
     - 兑换金额超出当前 Spacing 内部容量 (`REJECT_EXCEEDS_SPACING_BOUNDARY`)，致使单腿 AMM 实际产出为 0；
     - 独占期内被严格 0-Override 阻止 (`EXCLUSIVE_BLOCKED_STRICT_0_OVERRIDE`)；
     - 产出不足以满足确切所需需求（差值为负）。

---

## 6. 竞争对手交易身份独立核对 (Primary Independent Identity Check)

参考同源独立核对文件 `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_uniswapxnativefunding/primary_independent_identity_check.json`：
- **交易样本数**: 10 笔真实竞争对手成交交易。
- **Top 交易接收方与 Filler 一致性**:
  - `top_to_equals_filler_count`: 9 笔 (占比 $90.0\%$)。
  - `top_from_equals_filler_count`: 0 笔 (占比 $0.0\%$)。
- **Top 交易原生价值**:
  - `top_value_total_wei`: 0 wei（所有 10 笔交易的顶级调用 ETH value 均为 0）。
- **原生代币结算规模**:
  - 原生结算交易数: 3 笔。
  - 所需原生代币总量: $11,334,834,766,300,761,234$ wei ($\approx 11.33$ ETH)。
- **核心结论**: 竞争对手填充者并非通过外部简单转账完成结算，而是通过专属路由合约直接作为 `top_to` 承接调用，且内部通过 Reactor 完成资金划转。对于 Native 产出订单，在缺失同 Head 下 fixed-head 代理实现溯源与资金池保证时，严格保持 `CONDITIONAL_GEOMETRY_ONLY`，严禁作为 LIVE 候选。

---

## 7. 动态判据合成与最终裁决

所有的裁决语句均由程序动态变量拼装生成，严禁写死任何结论。

- **样本总体**: $n = 26$
- **有效实盘候选数**: $n_{\text{live}} = 0$ (差值 $= 26$)
- **动态裁决句输出**:
  1. 样本总体 n=26，前向捕获覆盖 n_cap=22 (缺失 n_nocap=4)，独立规范ABI匹配 n=26 (差值=0)，EIP-712订单哈希吻合 n=26 (差值=0)，协签者签名恢复吻合 n=26 (差值=0)。
  2. 在提供 raw runtime_calls 的 n=15 笔订单中，Permit2 字节码在同 Head 经验证 n=15；Permit2 nonceBitmap 已置位 (已成交或已撤单) n=10；历史区块 Fill 事件经 exact 身份严格印证 n=17。缺失 runtime_calls 的记录均强制标为 UNKNOWN_NOT_ZERO，不可假设为 0。
  3. 发现 n=5 笔订单产出为 Native 原生代币 (0x000...000)；因缺失 fixed-head 代理实现溯源及资金池保证，严格标记为 CONDITIONAL_GEOMETRY_ONLY，绝不静默按 WETH 处理，排除出实盘候选。
  4. 发现 n=3 笔订单包含非零曲线输入衰减或 BaseFee 调整 (标记为 UNKNOWN_CURVED_INPUT_UNSUPPORTED)；发现 n=0 笔订单包含多输出 (标记为 UNKNOWN_MULTIPLE_OUTPUTS_UNSUPPORTED)。
  5. 有效报价池数 >= 2 的多池评估记录数 n_multi=5，其中实际最佳产出池不同于最高流动性池的样本数 n_diff=5 (占比 100.0%)，确证了全量报价（而非仅最高L）的必要性。
  6. 裁决结论：当前数据集下有效实盘候选数 n_live=0 (差值=26)。全部历史前向样本均由于已成交/已撤单、逾期失效、独占阻止、资金不足、Native桥接缺失或6-word slot0 未认证而被排除。此负面结论完全符合客观物理事实与评估预期，不予粉饰。

---

## 8. 测试套件覆盖报告

测试文件 `tools/chain_census/test_t009_uniswapx_forward_eval.py` 包含 17 个独立测试，覆盖所有核心边界条件：

1. `test_fill_event_topic_dynamic_keccak`: 验证 Fill 事件 Topic 由源码动态 keccak 计算并与规范哈希完全吻合。
2. `test_eip712_hash_and_cosigner_recovery_canonical`: 验证所有记录规范 ABI、EIP-712 哈希和 Cosigner 恢复 100% 通过。
3. `test_used_nonce_and_api_open_contradiction`: 验证 Permit2 nonce bit 置位揭示 API "open" 虚假状态。
4. `test_deadline_expired`: 验证区块时间戳超过 deadline 准确判定 EXPIRED。
5. `test_strict_0_override_exclusivity_blocked`: 验证独占期内 override_bps == 0 严格阻止非独占调用。
6. `test_input_curve_unsupported`: 验证非零输入曲线衰减标记为 UNKNOWN。
7. `test_no_native_alias`: 验证原生代币绝不静默当作 WETH。
8. `test_canonical_head_validation`: 验证 Header 哈希变异、requireCanonical!=True、布尔型 RPC ID 均被拒绝。
9. `test_wrong_runtime_owner`: 验证 calldata 中 owner 与 swapper 不匹配时不予采纳。
10. `test_multiple_pools_best_by_actual_output_not_liquidity`: 验证实际最佳产出池与最高流动性池分离的情况。
11. `test_partial_jsonl_prefix`: 验证部分/截断 JSONL 前缀安全运行。
12. `test_fill_log_exact_corroboration`: 验证 Fill 日志针对 Reactor、Swapper、Nonce 及区块高度的严格匹配。
13. `test_missing_timestamp_not_fake_expired_false`: 验证缺失捕获时间戳标记为 None，不伪造 False。
14. `test_sixword_slot0_cannot_be_live`: 验证 6-Word Slot0 未知解锁池无法获得 LIVE 认证。
15. `test_multiple_outputs_rejected`: 验证多输出订单被严格标记为不支持并拒绝。
16. `test_permit2_code_verification`: 验证 Permit2 字节码缺失或损坏时阻止认证。
17. `test_real_captures_execution_and_schema`: 验证真实捕获端到端执行、文件产出与 Schema。

**测试执行状态**: 17 passed in 0.56s (100% 通过)。

---

## 9. 产物交付清单

- 执行引擎: `tools/chain_census/t009_uniswapx_forward_eval.py`
- 单元测试: `tools/chain_census/test_t009_uniswapx_forward_eval.py`
- 规格文档: `ops/tri3/T009_UNISWAPX_FORWARD_EVAL_CN.md`
- 产物目录: `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_uniswapxforwardeval/`
  - `captures_frozen.jsonl`: 评估运行基准完整换行前缀快照
  - `captures_frozen.jsonl.sha256`: 快照完整性校验和
  - `forward_evaluation_report.json`: 完整评估明细报告
  - `schema_t009_forward_eval.json`: 产物 Schema 定义
  - `verdicts_summary.json`: 裁决汇总数据
