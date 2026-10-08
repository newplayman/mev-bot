# T010 / T009 新 Cohort 三笔 AMM Fill 交易资金流与 Gas 账本核验文档

日期：2026-10-08  
模块代码：`tools/chain_census/t009_actual_fill_cashflows.py`  
测试套件：`tests/test_t009_actual_fill_cashflows.py`  
工件目录：`/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T010_fillcashflows`  
编写准则：事实为本、零形容词脑补、结论句动态判据拼装、接受负面与未证实结论、样本退化显式声明。

---

## 1. 核心结论与样本量退化声明

### 1.1 样本量退化判定（DEGENERATE）
- **观察样本量**：`n = 3`。
- **判据退化声明**：当前观察的新 cohort 仅包含 3 笔具有 AMM 对应的 UniswapX / ExclusiveDutchOrderReactor Fill 交易。样本量 `n=3` 远低于统计学基础门槛（`n >= 30`），**显式标记为 DEGENERATE（样本退化）**。
- **总判隔离规则**：严禁以这 3 笔交易的数值均值推断全局总体特征；3 笔交易的局部均值仅供账本记录，**已完全排除出全局统计裁决**。

### 1.2 关键核验事实清单
1. **Chain ID 与区块一致性**：
   - 链 ID 严格验证为 `4663`（十六进制 `0x1237`），raw 差值为 `0`。
   - 逐笔 receipt 的 `status` 均为 `1`（`0x1`），raw 差值为 `0`。
   - 逐笔 receipt 的 `blockHash` 和 `blockNumber` 与 `canonical_block` 严格一致，raw 差值为 `0`。
2. **Fill 事件唯一对应**：
   - 3 笔 receipt 内部各包含且仅包含 1 个 Fill 事件（`dupFill count = 0`，raw 差值为 `0`）。
   - Fill 事件的 `order_hash`、`filler`、`swapper` 及 `nonce` 与前置独立抽检记录（`T009_primary_node_prefix_fill_1353Z_independent_check.json`）完全匹配。
3. **Gas 账本与累积 Gas 隔离**：
   - 严格使用 `receipt.gasUsed` 计算执行 Gas 费用（`execution_gas_fee_wei = gasUsed * effectiveGasPrice`），3 笔总执行 Gas 费为 `119,420,401,018,000 wei`。
   - 严格隔离 `cumulativeGasUsed` 与 `gasUsed`：3 笔交易的 `diff = cumulativeGasUsed - gasUsed` 分别为 `791,172`、`1,634,214`、`2,732,006` gas。该差值代表区块内排在其前方的其他交易消耗的 gas，若混用将导致成本严重虚增。
   - **L1 费用状态**：receipt 中仅包含 `l1BlockNumber` 与 `gasUsedForL1: "0x0"`，未提供链上显式 `l1Fee` 标量字段。**严禁 default 0，明确标注为 `UNKNOWN_NO_SCALAR_FIELD`**。
   - **美元折算状态**：**标记为“无法折算”**，原因是缺乏同期可靠高频价格 Oracle 与法定货币汇率数据。
4. **有向资金流与 Resolved 对账**：
   - **用户支付（Input Token）**：3 笔交易中用户 `swapper` 实际转出的代币类型及金额与 `resolved.input` 严格一致，raw 差值均为 `0`。
   - **用户接收（Output Token - 原生 ETH）**：Order 0 与 Order 1 期望输出为原生 ETH（`0x000...000`）。在仅有 receipt logs 且缺乏 `debug_traceTransaction` internal call trace 的情况下，**明确标记为 `UNKNOWN_NO_TRACE`**。绝不可将 ERC20 Transfer 缺失当作 0 余额变动。
   - **用户接收（Output Token - ERC20）**：Order 2 期望输出为 ERC20（代币 `0x5fc5360d0400a0fd4f2af552add042d716f1d168`），期望金额为 `15,056,275,261`，用户实际到账 `15,018,728,439`，存在 raw 差值 `-37,546,822`（差额比例约为 `-0.249%`）。该差额属于**未证实分类（UNVERIFIED）**，可能源于 Dutch 拍卖时间衰减、协议费用或代币税。
5. **主体分离（Entity Segregation）**：
   - `filler` 合约地址与 `tx_from`（EOA 签名者/msg.sender）在 3 笔交易中均不相同（`filler == tx_from` 为 `False`）。
   - `filler` 合约地址与 `tx_to`（交易交互入口）在 3 笔交易中相同（`filler == tx_to` 为 `True`）。
   - 链上主体严格按真实物理地址分别建账，不默认同主体。
6. **填单者净利润（Filler Profit）**：
   - **标记为 `UNKNOWN / UNVERIFIED`**。严禁凭给用户的交付推导填单者净利润，因为链下对冲成本、内部代币库存、前后置流动性仓位变化及多合约路由未证实，且不同币种绝对不可直接数值加减。

---

## 2. 逐笔交易核验分表

### 表 2.1：基础字段与 Gas 账本分表
| 行号 | 订单 Hash (Order Hash) | 交易 Hash (Tx Hash) | 区块高度 | receipt.gasUsed | cumulativeGasUsed | Gas 差值 (前序交易) | effectiveGasPrice (wei) | 实际执行 Gas 费 (wei) | L1 Fee 状态 |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **0** | `0x2e050c9cd8a857e0...` | `0x2ae370c0593433e6...` | 83354389 | 1,264,308 | 2,055,480 | 791,172 | 22,008,000 | 27,824,890,464,000 | `UNKNOWN_NO_SCALAR_FIELD` |
| **1** | `0x305b19e94cf72c97...` | `0xde3c4e69233fe320...` | 83355160 | 2,094,239 | 3,728,453 | 1,634,214 | 21,876,000 | 45,813,572,364,000 | `UNKNOWN_NO_SCALAR_FIELD` |
| **2** | `0x4546715a620b66ce...` | `0x5125505e401fe9ef...` | 83357527 | 193,645 | 2,925,651 | 2,732,006 | 236,422,000 | 45,781,938,190,000 | `UNKNOWN_NO_SCALAR_FIELD` |
| **合计** | - | - | - | 3,552,192 | - | - | - | **119,420,401,018,000** | - |

> 注：3 笔交易执行 Gas 费局部算术均值为 `39,806,800,339,333 wei`。由于样本量 `n=3` 退化（DEGENERATE），此均值严禁外推用于评估系统所有订单。

---

### 表 2.2：主体分离核验分表
| 行号 | Filler 合约地址 | Tx From (EOA / msg.sender) | Tx To (交互目标合约) | Swapper 用户地址 | Filler 与 Tx From 同一主体 | Filler 与 Tx To 同一主体 |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **0** | `0x40132e775e14ef3a946fa5624468715456fa0be4` | `0x76ac94a97089345b7012a3105bdf905d9b0fd535` | `0x40132e775e14ef3a946fa5624468715456fa0be4` | `0x9e309c439c118804d9c2cf5eac4dfc62cc6f95c2` | `False` | `True` |
| **1** | `0xdeadc0de0000e54725ad1bf220324717043e02bf` | `0x64ddc0430eec16dbf928e985177b5a93f4cb3d27` | `0xdeadc0de0000e54725ad1bf220324717043e02bf` | `0xef3d7204faf1e61baf877d08495a1269d8a7acd9` | `False` | `True` |
| **2** | `0xc0b6f994c0f0462e2599afc8cd01dcae2625b0df` | `0x7ef143a0725aaae4cfe37cb9171556d1c1fe2252` | `0xc0b6f994c0f0462e2599afc8cd01dcae2625b0df` | `0x776b1e178bd80fea40999bf4291e30af1a56ec10` | `False` | `True` |

---

### 表 2.3：可观察有向资金流与 Resolved 对账分表
| 行号 | 输入 Token | 输入期望金额 | 用户实际转出 | 输入 raw 差值 | 输出 Token | 输出类型 | 输出期望金额 | 用户可观察到账 | 输出 raw 差值 / 状态判定 |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **0** | `0x98096d17...1e18` | 104,967,628,389,830,467,360,585 | 104,967,628,389,830,467,360,585 | 0 | `0x000000...00` | 原生 ETH | 1,772,828,460,012,404,899 | 0 (无 ERC20 Transfer) | `UNKNOWN` (无 internal trace; WETH burn 差值为 0) |
| **1** | `0xaa07a0e9...28a3` | 12,167,569,231,612,201,627,272 | 12,167,569,231,612,201,627,272 | 0 | `0x000000...00` | 原生 ETH | 233,653,835,344,811,704 | 0 (无 ERC20 Transfer) | `UNKNOWN` (无 internal trace; WETH burn 差值为 165,644,538,308,936) |
| **2** | `0x39dbed3a...4571` | 40,000,000,000,000,000,000,000 | 40,000,000,000,000,000,000,000 | 0 | `0x5fc5360d...d168` | ERC20 | 15,056,275,261 | 15,018,728,439 | `-37,546,822` (`DISCREPANCY_ERC20`, 未证实分类) |

---

## 3. 防御与安全设计机制

1. **不同代币禁止混合加减（Safe Denomination Guard）**：
   - 工具内部实现了 `safe_token_delta(token_a, amount_a, token_b, amount_b)`。
   - 若 `token_a != token_b`，抛出 `TokenDenominationMismatchError` 异常，从根本上防止因符号相同或粗心导致的跨代币直接相加减。
2. **死结结论句彻底杜绝（Dynamic Verdict Assembly）**：
   - 彻底摒弃 `"数据完全一致"`、`"系统表现稳健"` 等固定字符串。
   - 所有判定均通过 `format_criterion` 函数，由 `verdict`（PASS/FAIL）、`observed_value`、`expected_value`、`raw_difference` 等变量即时拼装。若数据发生变化，结论句即刻随变量翻转。
3. **未证分类严格标注（Unverified Classifications）**：
   - 内部余额、流动性池内部重平衡、Dutch 拍卖时间折扣衰减、转账税率均归类为 `UNVERIFIED`，不预设任何推测。
4. **合成与实际分区隔离（Synthetic vs Actual Partitioning）**：
   - 当在测试或回放中通过 fixture 注入运行时，系统显式输出分区标签 `SYNTHETIC_FIXTURE`；
   - 生产实际数据输出标记为 `ACTUAL_PRODUCTION`；
   - 严禁合成与实际分表数据混淆。

---

## 4. 单元测试覆盖率与验证

测试套件 `tests/test_t009_actual_fill_cashflows.py` 包含 10 个独立测试用例，涵盖所有关键边界与异常场景：
1. `test_actual_production_data_end_to_end`：真实 3 笔交易端到端核验与工件落地。
2. `test_malformed_topic_rejections`：topic 数量不足 4 或 topic0 错误时拦截报错。
3. `test_hash_mismatch_detection`：交易 hash 或订单 hash 不匹配时判定 FAIL 并输出 raw 差值。
4. `test_duplicate_fill_rejection`：同一 receipt 内部重复 Fill 事件（dupFill）拦截报错。
5. `test_cumulative_gas_confusion_guard`：确保严格使用 `gasUsed` 而非 `cumulativeGasUsed`。
6. `test_different_token_safe_delta_guard`：验证不同币种禁止相加减保护。
7. `test_native_eth_cashflow_unknown_guard`：原生 ETH 输出在无 trace 下强制标记为 `UNKNOWN`。
8. `test_actual_source_guard_missing_file`：输入文件缺失时干净报告 `NOT_RUN`。
9. `test_synthetic_vs_actual_partition_tables`：合成模式与实际模式分表严格隔离。
10. `test_dynamic_verdict_assembly_flips_on_data`：验证结论句随变量即时翻转。

运行指令与结果：
```bash
pytest -p no:cacheprovider -o tmp_path_retention_count=1000000 -o tmp_path_retention_policy=all tests/test_t009_actual_fill_cashflows.py -v
```
结果：`10 passed in 0.03s`，100% 通过。
