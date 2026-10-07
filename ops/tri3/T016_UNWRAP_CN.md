# T016 真实同窗口 Spray Cash 原生 Unwrap 不确定性审计报告

## 1. 审计背景与输入证据

在同窗口（2.197 小时，共 32,157 笔入选交易）的套利交易资金流审计中，T006e 识别出 279 笔候选套利闭环，其中 146 笔进入纯净确定性闭环现金子集（`strict_plain_cash_subset`，包括 `0xad88609d...->0xa8f012fa...` 的 131 笔和 `0x337c2539...->0xa8f012fa...` 的 7 笔等）。

剩余 133 笔交易因存在未定资金流被归入待核实分类：
- `UNWRAPPED_NATIVE`: 101 笔
- `v4_not_in_plain_strict_scope`: 31 笔
- `missing_supported_legs`: 1 笔

本审计任务（T016）针对该 101 笔 `UNWRAPPED_NATIVE` 交易进行第一性原理的严密链上证据重算，查明：
1. 套利闭环在支持池（Uniswap V2/V3）上是否完整闭合；
2. ERC20 铸造（Mint）、销毁（Burn）与 WETH `Withdrawal` 事件足迹；
3. 提取本金（Principal Withdrawn）与循环利润（Cycle Profit）的数学分流；
4. 原生 ETH 最终受益人的链上证据边界与不确定性判定；
5. 禁止将全部销毁金额（Burn）计入所有者利润，禁止在缺乏预言机/外部显式变量时强行折算 USD。

### 显式输入源（只读，无网络/无RPC）
- **会计基线文件**: `ops/t2/census/T006e_primary/actual_spray_accounting.json`
- **回执输入源**:
  - `ops/t2/census/T006e_primary/pairs_receipts.jsonl`
  - `ops/t2/census/T006e_primary/heads_0.jsonl` 至 `heads_8.jsonl`（严格排除 `heads_signed.jsonl` 作为收据）
  - `ops/t2/census/T006e_primary/remaining_0.jsonl` 至 `remaining_5.jsonl`
- **池元数据**: `ops/t2/feed/T002-capture/formal-inputs.jsonl`（内含 `watchlist.json`，包含 3,023 个池元数据）
- **分类器依赖**: 通过 `sys.path` 引用 `wt-census-t005-profiles/tools/chain_census/attribution.py`

---

## 2. 101 笔 UNWRAPPED_NATIVE 诊断重算与证据核验

### 2.1 支持池闭环完整性核验
- **入选交易总数**: 101 笔
- **闭环完整性判定**:
  - 所有 101 笔交易均为在 Uniswap V2 与 Uniswap V3 之间完成的 2 腿或 3 腿严格连续、严格闭合的套利交易。
  - 所有交易闭环代币（Cycle Token）均为 WETH（`0x0bd7d308f8e1639fab988df18a8011f41eacad73`）。
  - `complete_plain_loop_count = 101`，`audited_count = 101`，差值 $\Delta = 101 - 101 = 0$。
  - 闭环完成率判定: `PASS`（100.0%）。

### 2.2 WETH Withdrawal 与 ERC20 Burn 事件足迹分析
在以太坊及 EVM 链上，标准 WETH9 在将 WETH 解包提取为原生 ETH 时，通常会触发:
`event Withdrawal(address indexed src, uint256 wad)`（Topic: `0x7fcf532c12081db2b3293def0d4045eeeb77f689f0d35689da3001e10ff63909`）。

经逐笔回执日志扫描统计：
- **标准 WETH Withdrawal 事件计数**: 0 笔（足迹为 `ABSENT`）。
- **ERC20 零地址转账销毁（Burn to 0x0）事件计数**: 101 笔（足迹为 `PRESENT`）。
- **底层机制说明**:
  该 WETH 合约实现（`0x0bd7d308f8e1639fab988df18a8011f41eacad73`）在调用解包提取原生 ETH 时，发出的事件为标准的 ERC20 `Transfer(from=contract, to=0x0, value=wad)`，并在进入时由原生充值发出 `Transfer(from=0x0, to=contract, value=wad)`。

### 2.3 提取本金 vs 循环利润分流（Principal vs Profit Split）
每笔交易内部包含严格的三步资金流动：
1. **本金充值（Mint Principal）**:
   `Transfer(0x0, 0x0d9187d447dd0387ad6cd0e04309e5ce4d8ec6f3, minted_principal_raw)`
2. **套利闭环结算**:
   第一腿转出 WETH 本金，最终腿收回 WETH，产生闭环利润:
   $$\text{decoded\_profit\_raw} = \text{amount\_out} - \text{amount\_in}$$
3. **全部销毁解包（Burn All）**:
   `Transfer(0x0d9187d447dd0387ad6cd0e04309e5ce4d8ec6f3, 0x0, burned_raw)`

对 101 笔交易的逐笔数学对账检验：
$$\text{burn\_diff} = \text{burned\_raw} - (\text{minted\_principal\_raw} + \text{decoded\_profit\_raw})$$
- **对账精确匹配数**: 101 / 101（100.0%）。
- **总偏差和**:
  $$\sum \text{burn\_diff} = 0 \text{ raw WETH}$$
- **判定**: `EXACT_MATCH`。
- **事实推论**:
  合约销毁解包的金额中，$\mathbf{99.368\%}$ 为初始充值本金，仅 $\mathbf{0.632\%}$ 为套利循环净利润。若将全部 Burn 金额视为利润，将导致超 158 倍的严重虚增。

### 2.4 原生 ETH 最终受益人证据边界（Native Beneficiary Boundary）
- **销毁接收方（Burn Recipient）**: `0x0000000000000000000000000000000000000000`（零地址），绝非套利者 EOA 或所有者。
- **内部调用追踪（Internal Traces）**: 本次回执证据集（Receipts）仅包含外部交易回执与事件日志，不包含 EVM 执行轨迹（Trace Call Tree）。
- **历史余额差分（Historical Balance Diffs）**: 回执证据集不包含交易前后的原生 ETH 状态快照。
- **客观判定**:
  由于无法证明解包后的原生 ETH 是留存在合约内、作为矿工/打包者贿赂小费（Coinbase Transfer）转出、还是返还给调用方 EOA：
  $$\text{native\_cash\_beneficiary\_status} = \mathbf{UNKNOWN\_NO\_TRACES\_OR\_HISTORICAL\_BALANCES}$$
  **严格禁止将销毁金额或未确权的原生 ETH 计入自有现金利润（Count Burn as Owned Profit: REJECTED）。**

---

## 3. 按参与者（From $\to$ To）细分汇总表

以下金额均保留各代币原生整数单位（raw units），严禁折算为单一以太坊浮点数或通用 1e18 换算。
- WETH 当前经验精度: 18 位（基于实际 N 观测，非历史连续保证）。
- USDG 当前经验精度: 6 位（基于实际 N 观测，非历史连续保证）。
- USD 换算状态: `无法折算，原因是未提供显式 USD 价格变量`。

### 3.1 101 笔 UNWRAPPED_NATIVE 参与者细分统计

所有 101 笔交易的目的合约均为 `0x0d9187d447dd0387ad6cd0e04309e5ce4d8ec6f3`，发起方（EOA）分为 5 个独立地址：

| 序号 | 参与者 (From $\to$ To) | 样本数 $n$ | 铸造本金 (WETH raw wei) | 解码利润 (WETH raw wei) | 销毁总量 (WETH raw wei) | 对账差值 | Gas 单位 | Gas 成本 (wei) | 判据状态 |
| :--- | :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| 1 | `0xc27a2b4b...` $\to$ `0x0d9187d4...` | 25 | 3,420,909,075,128,778,752 | 22,206,660,044,753,600 | 3,443,115,735,173,532,352 | 0 | 12,992,205 | 263,338,416,522,000 | ROBUST |
| 2 | `0xfde88016...` $\to$ `0x0d9187d4...` | 21 | 2,588,872,983,056,744,448 | 18,849,320,349,941,389 | 2,607,722,303,406,685,837 | 0 | 10,763,123 | 217,948,889,590,000 | ROBUST |
| 3 | `0xfe68082a...` $\to$ `0x0d9187d4...` | 19 | 1,877,290,125,808,041,984 | 12,449,613,344,964,248 | 1,889,739,739,153,006,232 | 0 | 9,429,720 | 191,339,015,906,000 | ROBUST |
| 4 | `0xd83e60d2...` $\to$ `0x0d9187d4...` | 18 | 1,752,893,292,144,631,552 | 8,804,721,963,169,351 | 1,761,698,014,107,800,903 | 0 | 9,389,830 | 190,917,044,392,000 | ROBUST |
| 5 | `0x824abda7...` $\to$ `0x0d9187d4...` | 18 | 1,713,074,647,375,675,392 | 9,927,371,837,557,199 | 1,723,002,019,213,232,591 | 0 | 9,346,738 | 189,301,040,932,000 | ROBUST |
| **总计** | **5 个参与者** | **101** | **11,353,040,123,513,872,128** | **72,237,687,540,385,787** | **11,425,277,811,054,257,915** | **0** | **51,921,616** | **1,052,844,407,342,000** | **5/5 ROBUST** |

### 3.2 判据退化（Degeneracy）检验
- **最小样本阈值**: $n_{\min} = 5$。
- **检验结果**:
  - 5 个参与者组别的样本量分别为 25, 21, 19, 18, 18，均大于 5。
  - `degenerate_actor_count = 0`，`robust_actor_count = 5`。
  - 分母退化检验: 所有参与者 $n > 0$ 且有效 gas 消耗量 $> 0$，无除零退化。
  - 结论: 当前 101 笔交易分组均属于统计健壮（ROBUST）档位，无需排除。

### 3.3 与已有 131/7 确定性纯净现金子集（T006e）对比
- **T006e 确定性子集统计**:
  - `0xad88609d...` $\to$ `0xa8f012fa...`: 131 笔（净入账 USDG: 3,026,676 raw，WETH: 106,414,273,977,919 raw）
  - `0x337c2539...` $\to$ `0xa8f012fa...`: 7 笔
  - 其他参与者: 8 笔（总计 146 笔）
- **范围与边界区别**:
  - 146 笔确定性子集仅衡量链上标准闭环完全收敛、且参与者其他代币净流动为 0 的纯净闭环现金。
  - 确定性子集 $\ne$ 总 PnL，不计入负库存与非对称头寸。
  - 本次审计的 101 笔交易属于解包不确定性分类，虽然套利利润精确匹配为 0.072237 WETH（72,237,687,540,385,787 wei），但由于原生 ETH 未追踪，不可混入确定性已实现净利润中。

---

## 4. 动态判据裁决（Dynamic Verdicts）

脚本及报告中所有裁决均由布尔判据及数值差值实时拼装，完全杜绝静态死句：

1. **闭环完整性裁决**
   - 变量: `audited_count=101`, `complete_loops_count=101`, `delta=0`
   - 裁决状态: `PASS`
   - 判据陈述: `loop_completeness_rate=101/101 (delta=0, status=PASS)`

2. **销毁对账裁决**
   - 变量: `exact_matches=101`, `diff_sum_raw=0`
   - 裁决状态: `EXACT_MATCH`
   - 判据陈述: `burn_matches_principal_plus_profit=101/101 (diff_sum_raw=0, status=EXACT_MATCH)`

3. **解包事件足迹裁决**
   - 变量: `standard_weth_withdrawals=0`, `burn_to_zero_events=101`
   - 裁决状态: `ABSENT_USES_ERC20_BURN_TO_ZERO`
   - 判据陈述: `standard_weth_withdrawal_events_found=0 burn_to_zero_events_found=101 (footprint_status=ABSENT_USES_ERC20_BURN_TO_ZERO)`

4. **原生受益人确权裁决**
   - 变量: `has_traces=False`, `has_historical_balances=False`, `burn_recipient_is_zero=True`
   - 裁决状态: `REJECTED_UNKNOWN`
   - 判据陈述: `native_cash_beneficiary_determinable=False burn_recipient_is_zero_address=True burn_counted_as_owned_profit=False (reason='NO_TRACES_OR_HISTORICAL_NATIVE_BALANCES; PRINCIPAL_WITHDRAWN_INCLUDED_IN_BURN')`

5. **币种计价折算裁决**
   - 变量: `explicit_usd_price_supplied=False`
   - 裁决状态: `UNAVAILABLE`
   - 判据陈述: `usd_derivation_status='UNAVAILABLE' (reason='no explicit usd price variable supplied; refusing arbitrary fallback')`

6. **判据退化裁决**
   - 变量: `robust_actors_n=5`, `degenerate_actors_n=0`
   - 裁决状态: `ALL_ROBUST`
   - 判据陈述: `robust_actors_n=5 degenerate_actors_n=0 (degenerate_cohorts_excluded_from_generalization=False)`

---

## 5. 产出文件与证据留存

- **审计主程序**: `tools/chain_census/t016_unwrap.py`
- **单元与回归测试**: `test_t016_unwrap.py`
- **机器可读审计结果 JSON**: `ops/t2/census/T016_unwrap/unwrap_audit_report.json`
- **测试环境安全策略**: 测试临时目录使用 `tempfile.mkdtemp` 创建并完整留存，无任何 `unlink` / `rmtree` / `rm` 删除操作；无网络 / 无 RPC / 无私钥暴露。
