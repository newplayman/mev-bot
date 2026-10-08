# T072 Uniswap V4 现金资产账簿暴露独立普查报告

## 1. 任务背景与普查目标

本普查任务（T072）针对在实际 spray 收据窗口（actual spray receipt window）内的 Uniswap V4 现金资产账簿暴露（signed V4 cash asset ledger exposure）进行全量离线独立核算。

本次核算与旧有的纯 V2/V3 套利环现金账簿（pureV2V3cash 146 笔）及解包分析（T016unwrap 101 笔）相隔离，严格基于链上原生收据事件独立枚举，不施加网络/RPC 调用，不假设外部 USD 价格或默认精度。

---

## 2. 普查方法与判定准则

根据第一性原理与严密审计要求，本普查执行以下规则：
1. **严格事件解码准则**：
   - 目标 Emitter：必须精确匹配配置的 Uniswap V4 单例 PoolManager 合约地址 `0x8366a39cc670b4001a1121b8f6a443a643e40951`（不区分大小写规范化）。
   - 事件签名：标准 Uniswap V4 Swap 事件 `Swap(bytes32,address,int128,int128,uint160,uint128,int24,uint24)`，Topic0 为 `0x40e9cecb9f5f1f1c5b9c97dec2917b7ee92e57ba5563708daca94dd84ad7112f`。
   - 严格主题数（Topic Count）：`len(topics) == 3`（Topic0, Topic1: PoolId bytes32, Topic2: Sender address）。
   - 严格数据位宽（Data Width）：数据段长度必须大于等于 384 hex 字符（192 字节，对应 6 个 32 字节字），且必须严格按 32 字节对齐。检测并记录多余字（Extra ABI words）。
   - 有符号 int128 边界（Signed int128 Bounds）：amount0 与 amount1 在 EVM ABI 编码中均由 int128 进行符号扩展至 32 字节。解码后严格判定数值范围必须落在 `[-2^127, 2^127 - 1]` 区间（即 `[-170141183460469231731687303715884105728, 170141183460469231731687303715884105727]`）。超出范围即判定为越界违规。
   - 收据状态（Receipt Status）：仅成功收据（`status == 1`）计入有效 V4 交换子集，回滚交易（`status == 0`）一律排除。
2. **账簿范围与原生/WETH 收益边界**：
   - 配置的 Emitter 和解码日志仅作为候选符号增量（signed delta logs candidate），**不能**证明池代码真实性、当前有效 ABI 或实际链上利润。
   - 原生 ETH 内部余额：在收据事件日志中不可见，因此原生 ETH 净变动状态标记为 `UNKNOWN`。
   - WETH 销毁（burn，`to == 0x0000000000000000000000000000000000000000`）：仅作为代币销毁/解包行为记录，**绝不**视作原生利润（`WETH_BURN_NOT_NATIVE_PROFIT`）。
3. **PoolKey 条件映射验证**：
   - 对元数据中存在的 PoolId，利用 Crypto Keccak 对 `(currency0, currency1, fee, tickSpacing, hooks)` 计算 `keccak256(abi.encode(PoolKey))`。
   - 明确证明边界：哈希一致**仅证明**在所给静态元数据前提下的条件性 Key 映射（Conditional Key Mapping），**不能**证明链上历史实际部署。缺失元数据标为 `METADATA_MISSING_UNKNOWN`。
4. **统计种群完全隔离（Population Separation）**：
   - 严禁将普查范围强行限制在历史 T006e 识别出的 31 个 candidate cycles 内。
   - 独立扫描选定收据窗口的实际分母，与历史 31 个循环排除项分属不同统计母体，分别计量。
5. **严禁自动 PnL 折算**：
   - 日志名义交换量（Log nominal cycle）与实际 ERC-20 参与者账簿（Actor ledger）存在差异。
   - 存在多资产库存敞口（Multi-asset inventory）与未定价资产（Net unpriced），且缺乏最终原生余额，因此严禁进行代币价值聚合或自动 PnL 计算。无法折算原因注明为：`无法折算，原因是 MULTI_ASSET_UNPRICED_OR_MISSING_INTERNAL_NATIVE_BALANCE`。

---

## 3. 普查实测数据与守恒核算

### 3.1 收据全集守恒表

| 统计维度 | 计数值 | 差值与说明 |
| :--- | :--- | :--- |
| 输入目标交易总数（`heads_signed.jsonl`） | 32,157 | 基准目标集 |
| 扫描到的原始收据行数（`raw_receipt_lines_seen`） | 77,294 | 包含多次轮询重叠 |
| 跨文件重复收据实例数（`duplicate_receipt_instances`） | 45,137 | 经哈希/块号/Gas 校验 |
| 重复实例属性不一致数（`duplicate_inconsistencies`） | 0 | 差值 0，完全一致 |
| 成功匹配的去重目标收据（`unique_selected_matched`） | 32,157 | 覆盖率 100.0%（32,157 / 32,157） |
| 缺失收据数（`missing_receipts_count`） | 0 | 差值 0，无缺失 |
| 失败回滚收据数（`reverted_status0`） | 3,827 | 占比 11.90%（3,827 / 32,157） |
| 成功执行收据数（`success_status1`） | 28,330 | 占比 88.10%（28,330 / 32,157） |
| 其他异常状态收据数（`status_other`） | 0 | 差值 0 |
| **收据守恒校验和**（`reverted + success + other`） | **32,157** | **守恒差值 = 0（32,157 - 32,157 = 0，严格守恒）** |

### 3.2 V4 普查分母与历史 31 排除项的种群隔离核算

| 统计种群 | 计数 | 母体定义与隔离说明 |
| :--- | :--- | :--- |
| **独立普查发现的 V4 成功收据分母** | **22,542** | 包含至少一个合规 PoolManager V4 Swap 事件的成功收据。在 28,330 笔成功收据中占比为 79.57%（22,542 / 28,330）。 |
| **历史 T006e 排除项**（`v4_not_in_plain_strict_scope`） | **31** | 仅表示在历史套利环闭包模型（Cycle Search）下被识别为闭合回路且含 V4 腿的特定子集。 |
| **两总体差值**（`discovered - original_31`） | **+22,511** | 差值 +22,511，比值为 727.16 倍（22,542 / 31）。两者统计母体不同，绝非同一计数器。 |

---

## 4. 详细技术指标核查

### 4.1 事件与字段合规性
- **有符号 int128 边界违规数**：`0`（全部 amount0、amount1 均在 `[-2^127, 2^127 - 1]` 范围内）。
- **额外 ABI 字检测数**：`0`（全部 V4 Swap 事件数据长度均为精确的 384 hex 字符，即 6 个 32 字节字，未出现多余 padding 字）。
- **回滚交易（Status 0）中的 V4 日志数**：`0`（所有包含 V4 Swap 的交易均严格处于 `status == 1` 成功状态）。

### 4.2 PoolKey 条件映射验证（基于 `formal-inputs.jsonl`）
- **条件性 Key 匹配成功数（CONDITIONAL_KEY_MATCH）**：`2,787`。
- **Key 哈希不匹配数（POOLID_METADATA_MISMATCH）**：`0`。
- **缺失元数据/未知币种数（METADATA_MISSING_UNKNOWN）**：`35,229`。
- **验证边界声明**：上述 2,787 笔匹配仅证实哈希推导在给定静态元数据下的代数映射一致性，无法折算为链上历史部署证明。

### 4.3 ERC-20 参与者账簿与多资产敞口
- **检测到 WETH 销毁的交易笔数**：`154`。
  - WETH 销毁判定：显式标记为代币解包/销毁行为，净收益折算为：`无法折算，原因是 WETH_BURN_NOT_NATIVE_PROFIT`。
- **涉及多资产库存敞口的交易笔数**：`2,253`。
- **原生 ETH 内部余额状态**：`UNKNOWN`（收据日志不包含内部 CALL/SELFDESTRUCT 原生余额转移）。
- **自动 PnL 汇总裁决**：`无法折算，原因是 MULTI_ASSET_UNPRICED_OR_MISSING_INTERNAL_NATIVE_BALANCE`。
- **Public Router 控制权声明**：观察到大量交易调用相同的通用路由合约，多个交易发起方/接收方共享公用路由地址，因此公用路由不属于单一控制者。

---

## 5. 判据退化（DEGENERATE）自检与结论陈述

### 5.1 判据退化诊断
- `DEGENERATE_TOTAL_RECEIPTS_ZERO`: **未触发**（总收据数 32,157 > 0）。
- `DEGENERATE_SUCCESS_RECEIPTS_ZERO`: **未触发**（成功收据数 28,330 > 0）。
- `DEGENERATE_V4_SUBSET_ZERO`: **未触发**（V4 子集收据数 22,542 > 0）。
- **退化标记汇总**：`无退化`。

### 5.2 动态拼装裁决文本
```text
数据守恒状态=守恒(差值0); 成功收据数=28330, 失败收据数=3827; 独立发现V4收据分母=22542, 原始31排除数=31, 总体差值=22511; PoolKey条件匹配数=2787, 未知数=35229, 不匹配数=0; 退化标记=无退化
```

---

## 6. 产出制品清单

1. 代码与工具：
   - `tools/chain_census/t072_v4cashledger.py`：独立离线核算工具，内置严格事件解码、有符号边界判定、数据守恒与动态判据拼装。
   - `test_t072_v4cashledger.py`：包含 12 项测试用例的完整回归测试套件（覆盖 signed bounds、bool 类型、status 0、extra ABI、去重一致性、多资产库存、WETH burn、PoolKey 映射、缺失收据处理与退化检测）。
2. 核算制品（位于 `OUT_DIR`: `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T072_v4cashledger`）：
   - `t072_v4_aggregate_summary.json`（2.5 KB）：普查聚合统计与守恒核算。
   - `t072_v4_selected_rows.json`（2.5 MB < 100 MB 限制）：选定行结构化数据。
   - `t072_v4_verdict.json`（1.2 KB）：动态裁决与判据。
3. 普查报告：
   - `ops/tri3/T072_V4CASHLEDGER_CN.md`：本报告。
