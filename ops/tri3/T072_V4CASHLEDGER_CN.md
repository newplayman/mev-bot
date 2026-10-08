# T072 Uniswap V4 现金资产账簿暴露独立普查报告

## 1. 任务背景与普查目标

本普查任务（T072）针对在实际 spray 收据窗口（actual spray receipt window）内的 Uniswap V4 现金资产账簿暴露（signed V4 cash asset ledger exposure）进行全量离线独立核算。

本次核算与旧有的纯 V2/V3 套利环现金账簿（pureV2V3cash 146 笔）及解包分析（T016unwrap 101 笔）相隔离，严格基于链上原生收据事件独立枚举，不施加网络/RPC 调用，不假设外部 USD 价格或默认精度。

明确告知：**结论为负是可接受、甚至预期的结果，不要粉饰**。所有裁决结论必须由判据变量与实测数据拼装，随数据动态翻转。

---

## 2. 普查方法与判定准则

根据第一性原理与严密审计要求，本普查执行以下规则：
1. **严格 V4 事件解码准则（Strict V4 Decoder）**：
   - 目标 Emitter：必须精确匹配配置的 Uniswap V4 单例 PoolManager 合约地址 `0x8366a39cc670b4001a1121b8f6a443a643e40951`（严格类型判定，禁止布尔类型强转）。
   - 事件签名：标准 Uniswap V4 Swap 事件 `Swap(bytes32,address,int128,int128,uint160,uint128,int24,uint24)`，Topic0 为 `0x40e9cecb9f5f1f1c5b9c97dec2917b7ee92e57ba5563708daca94dd84ad7112f`。
   - 严格主题数（Topic Count）：`len(topics) == 3`（Topic0, Topic1: PoolId bytes32, Topic2: Sender address）。
   - 地址填充校验（Address Padding）：Topic2 中 sender 地址前 12 字节（24 个 hex 字符）必须精确为全 0（`000000000000000000000000`）。
   - 数据位宽严格 6 个字（Exact 6 Words）：数据段长度必须精确等于 384 hex 字符（192 字节，对应 6 个 32 字节字）。**坚决拒绝额外 ABI 字（Reject Extra ABI Words Rather Than Accept）**。
   - 高位字零宽度与符号扩展校验（High-word Zero Widths & Sign Extension）：
     - `amount0`, `amount1` (int128)：严格 EVM ABI 256 位补码符号扩展验证（正数高 16 字节全 0，负数高 16 字节全 f），数值必须落在 `[-2^127, 2^127 - 1]` 区间。
     - `sqrtPriceX96` (uint160)：高 96 位（24 hex 字符）必须精确全为 0。
     - `liquidity` (uint128)：高 128 位（32 hex 字符）必须精确全为 0。
     - `tick` (int24)：高 232 位（58 hex 字符）必须符号扩展一致（正数全 0，负数全 f），数值在 `[-2^23, 2^23 - 1]` 范围。
     - `fee` (uint24)：高 232 位（58 hex 字符）必须精确全为 0。
   - 畸形类型安全返回：遇到非预期类型（如 bool 传入）安全返回 `UNKNOWN_MALFORMED_TYPE`，严禁 crash，严禁使用 `.str()/.lower()` 强转 bool。
2. **严格 ERC-20 Transfer 解码与参与者账簿（Transfer Decoder）**：
   - 必须精确 3 个 topics，Topic0 为标准 Transfer 签名。
   - Topic1 (from) 与 Topic2 (to) 的前 12 字节（24 hex 字符）必须全为 0。
   - 数据段必须精确为 64 hex 字符（32 字节），且必须严格为十六进制字符；非法 emitter 或非十六进制金额严禁静默首字截断当做现金资产。
   - 配置的 Emitter 和解码日志仅作为候选符号增量（signed delta logs candidate），**不能**证明池代码真实性、当前有效 ABI 或实际链上利润。
   - 原生 ETH 内部余额：在收据事件日志中不可见，因此原生 ETH 净变动状态标记为 `UNKNOWN`。
   - WETH 销毁（burn，`to == 0x0000000000000000000000000000000000000000`）：仅作为代币销毁/解包行为记录，**绝不**视作原生利润（`WETH_BURN_NOT_NATIVE_PROFIT`）。
3. **收据身份与去重一致性比较（Fail-Closed Duplicate Identity）**：
   - 遇到重复收据时，逐项比较所有关键字段：`status`, `blockNumber`, `from`, `to`, `gasUsed`, `effectiveGasPrice`, `logs`。
   - 若出现任何不一致（如相同 gas 但 logs 不同），标记为 `UNKNOWN_INCONSISTENT_DUPLICATE` 并 fail-closed，**绝不使用后出现的记录进行覆盖（not last overwrite）**。
4. **元数据合并与 PoolKey 条件映射验证**：
   - 同时加载 `formal-inputs.jsonl` 与 focus 元数据（`tri3_focus_watchlist.json`），严格类型合并；若存在字段冲突标记为 `UNKNOWN_MERGE_CONFLICT`。
   - 缺少 hooks 或 tick_spacing 时**绝不默认赋 0 地址或 0**，标记为 `METADATA_INCOMPLETE_UNKNOWN`。
   - 利用 Crypto Keccak 对完整字段计算 `keccak256(abi.encode(PoolKey))`。哈希一致**仅证明**在所给静态元数据前提下的条件性 Key 映射（Conditional Key Mapping），**不能**证明链上历史实际部署。
5. **分母维度清晰隔离（Distinct Denominators）**：
   - 独立报告三个不同维度的计数：`Event 分母`（V4 Swap 事件数）、`Receipt 分母`（含 V4 的成功收据数）、`Pool 分母`（涉及的唯一 PoolId 数）。
   - 与历史 T006e 识别出的 31 个 candidate cycles 排除项分属不同统计母体，分别计量。
6. **公共路由与控制权边界**：
   - 公共路由合约被多个交易发起方/接收方共享，属于 actor group 观测范围，不能证明或推断单一控制者或不同控制者（not proof of different controller, scope actor group not ownership）。
7. **严禁自动 PnL 折算**：
   - 日志名义交换量（Log nominal cycle）与实际 ERC-20 参与者账簿（Actor ledger）存在差异。
   - 存在多资产库存敞口（Multi-asset inventory）与未定价资产（Net unpriced），且缺乏最终原生余额，因此严禁进行代币价值聚合或自动 PnL 计算。无法折算原因注明为：`无法折算，原因是 MULTI_ASSET_UNPRICED_OR_MISSING_INTERNAL_NATIVE_BALANCE`。

---

## 3. 真实输入清单与独立 SHA-256 审计

针对实际 spray 收据窗口的 16 个源文件，逐一进行独立字节读取与 SHA-256 哈希计算，不盲从上游声明：

| 文件名称 | 状态 | 行数 | 实际字节数 | 实际 SHA-256 哈希 | 上游声明 SHA-256 | 哈希比对 |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| `pairs_receipts.jsonl` | PRESENT | 1,501 | 19,964,898 | `56b904b7ac8ef4436fff59d9d301d0cff58a07ee74136f177af41f182e471e57` | `56b904b7ac8ef4436fff59d9d301d0cff58a07ee74136f177af41f182e471e57` | 一致（差值 0） |
| `heads_0.jsonl` | PRESENT | 2,760 | 10,605,676 | `aa779b394d6cdbad6597b19c68d8c26bbdd558647b49094698041abbd8461301` | `aa779b394d6cdbad6597b19c68d8c26bbdd558647b49094698041abbd8461301` | 一致（差值 0） |
| `heads_1.jsonl` | PRESENT | 2,760 | 10,062,974 | `e52f0537481ec5c4b5cb7d4031fc1a746a26cd85a7bf050dddc7c2f2774d5adb` | `e52f0537481ec5c4b5cb7d4031fc1a746a26cd85a7bf050dddc7c2f2774d5adb` | 一致（差值 0） |
| `heads_2.jsonl` | PRESENT | 2,760 | 10,294,917 | `3d3ec9309a851c673572bb0f134561a2c4be0430273ceac408a335794041ab6c` | `3d3ec9309a851c673572bb0f134561a2c4be0430273ceac408a335794041ab6c` | 一致（差值 0） |
| `heads_3.jsonl` | PRESENT | 2,720 | 10,145,564 | `e6ded65c27a0717a0d9bb7bf7a147159bed41a8918ac871d9c6e8db689031304` | `e6ded65c27a0717a0d9bb7bf7a147159bed41a8918ac871d9c6e8db689031304` | 一致（差值 0） |
| `heads_4.jsonl` | PRESENT | 0 | 0 | `e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855` | `e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855` | 一致（差值 0） |
| `heads_5.jsonl` | PRESENT | 0 | 0 | `e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855` | `e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855` | 一致（差值 0） |
| `heads_6.jsonl` | PRESENT | 0 | 0 | `e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855` | `e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855` | 一致（差值 0） |
| `heads_7.jsonl` | PRESENT | 0 | 0 | `e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855` | `e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855` | 一致（差值 0） |
| `heads_8.jsonl` | PRESENT | 0 | 0 | `e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855` | `e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855` | 一致（差值 0） |
| `remaining_0.jsonl` | PRESENT | 4,000 | 15,231,393 | `12d7a2611830547232fd51190f946b403a36bb3373845a8a4f62193dea14c4f6` | `12d7a2611830547232fd51190f946b403a36bb3373845a8a4f62193dea14c4f6` | 一致（差值 0） |
| `remaining_1.jsonl` | PRESENT | 4,000 | 15,260,161 | `043adec1ffa1804406a38a851334895f42cae2521238a070af43795a99ce086f` | `043adec1ffa1804406a38a851334895f42cae2521238a070af43795a99ce086f` | 一致（差值 0） |
| `remaining_2.jsonl` | PRESENT | 4,000 | 14,860,473 | `3af5ef18adca930c4c353b510883658c27cec1762d65eb2a1bf06fa0e8d8ac7b` | `3af5ef18adca930c4c353b510883658c27cec1762d65eb2a1bf06fa0e8d8ac7b` | 一致（差值 0） |
| `remaining_3.jsonl` | PRESENT | 4,000 | 14,970,039 | `93f8bf7bbafea3bf594aabd81450d3c20e8a97e12b16f7054d44ecd111668baa` | `93f8bf7bbafea3bf594aabd81450d3c20e8a97e12b16f7054d44ecd111668baa` | 一致（差值 0） |
| `remaining_4.jsonl` | PRESENT | 4,000 | 15,182,132 | `0a0f49a5a4a3dc52f6a6a32ad67492e8ab6a5e0d6cb62e96f4a9d70968e3dea8` | `0a0f49a5a4a3dc52f6a6a32ad67492e8ab6a5e0d6cb62e96f4a9d70968e3dea8` | 一致（差值 0） |
| `remaining_5.jsonl` | PRESENT | 1,008 | 3,803,960 | `f8ea109470fcf551e4754a0ef9a601f209355b83b5d35525e0bcbf2de893d703` | `f8ea109470fcf551e4754a0ef9a601f209355b83b5d35525e0bcbf2de893d703` | 一致（差值 0） |
| **合计 / 总体** | **全部就绪** | **33,509** | **118,127,157** | **16 个文件 SHA 独立验算** | **16 个文件声明** | **全部匹配（差值 0）** |

---

## 4. 普查实测数据与守恒核算

### 4.1 收据全集守恒表

| 统计维度 | 计数值 | 差值与说明 |
| :--- | :--- | :--- |
| 输入目标交易总数（`heads_signed.jsonl`） | 32,157 | 基准目标集 |
| 实际扫描原始收据行数（`raw_receipt_lines_seen`） | 33,509 | 实际物理文件行数总计 |
| 跨文件重复收据实例数（`duplicate_receipt_instances`） | 0 | 差值 0，数据源间无重复行 |
| 重复实例属性不一致数（`duplicate_inconsistencies`） | 0 | 差值 0，无不一致 |
| 成功匹配的去重目标收据（`unique_selected_matched`） | 32,157 | 覆盖率 100.0%（32,157 / 32,157，差值 0） |
| 目标集缺失收据数（`missing_receipts_count`） | 0 | 差值 0，无缺失 |
| 失败回滚收据数（`reverted_status0`） | 3,827 | 占比 11.90%（3,827 / 32,157） |
| 成功执行收据数（`success_status1`） | 28,330 | 占比 88.10%（28,330 / 32,157） |
| 其他异常状态收据数（`status_other`） | 0 | 差值 0 |
| **收据守恒校验和**（`reverted + success + other`） | **32,157** | **守恒差值 = 0（32,157 - 32,157 = 0，严格守恒）** |

### 4.2 V4 多维分母与历史 31 排除项的种群隔离核算

| 统计分母维度 | 计数 | 母体定义与隔离说明 |
| :--- | :--- | :--- |
| **V4 Swap 事件总数（Event Denominator）** | **38,016** | 实际解码出的严格 6-word PoolManager V4 Swap 事件日志总数。 |
| **V4 成功收据分母（Receipt Denominator）** | **22,542** | 包含至少一个严格 V4 Swap 事件的成功收据数。在 28,330 笔成功收据中占比为 79.57%（22,542 / 28,330）。 |
| **V4 涉及唯一池数（Pool Denominator）** | **923** | 38,016 笔事件中涉及的不同 PoolId 数量。 |
| **历史 T006e 排除项**（`v4_not_in_plain_strict_scope`） | **31** | 仅表示在历史套利环闭包模型（Cycle Search）下被识别为闭合回路且含 V4 腿的特定子集。从输入源中实际读取。 |
| **两总体差值**（`discovered_receipts - original_31`） | **+22,511** | 差值 +22,511，比值为 727.16 倍（22,542 / 31）。两者统计母体不同，绝非同一计数器。 |

---

## 5. 详细技术指标核查

### 5.1 事件与字段合规性
- **有符号 int128 边界违规数**：`0`（全部 amount0、amount1 均在 `[-2^127, 2^127 - 1]` 范围内，且符合符号扩展）。
- **额外 ABI 字检测数**：`0`（全部 38,016 个 V4 Swap 事件数据长度均为精确的 384 hex 字符，即 6 个 32 字节字，未出现多余 padding 字）。
- **回滚交易（Status 0）中的有效 V4 日志数**：`0`（所有计入账簿的 V4 Swap 交易均严格处于 `status == 1` 成功状态）。

### 5.2 PoolKey 条件映射验证（合并 formal-inputs 与 tri3-focus）
- **合并元数据池总数**：`3,413`（源自 formal-inputs 3,023 与 focus watchlist 1,080 的严格合并）。
- **元数据字段合并冲突数（UNKNOWN_MERGE_CONFLICT）**：`0`。
- **条件性 Key 匹配成功数（CONDITIONAL_KEY_MATCH）**：`3,576`。
- **Key 哈希不匹配数（POOLID_METADATA_MISMATCH）**：`0`。
- **缺失元数据/未知币种数（METADATA_MISSING_UNKNOWN）**：`34,440`。
- **验证边界声明**：上述 3,576 笔匹配仅证实哈希推导在给定静态元数据下的代数映射一致性，无法折算为链上历史部署证明。

### 5.3 ERC-20 参与者账簿与多资产敞口
- **检测到 WETH 销毁的交易笔数**：`154`。
  - WETH 销毁判定：显式标记为代币解包/销毁行为，净收益折算为：`无法折算，原因是 WETH_BURN_NOT_NATIVE_PROFIT`。
- **涉及多资产库存敞口的交易笔数**：`2,253`。
- **原生 ETH 内部余额状态**：`UNKNOWN`（收据日志不包含内部 CALL/SELFDESTRUCT 原生余额转移）。
- **自动 PnL 汇总裁决**：`无法折算，原因是 MULTI_ASSET_UNPRICED_OR_MISSING_INTERNAL_NATIVE_BALANCE`。
- **Public Router 作用域声明**：观察到大量交易调用相同的通用路由合约，多个交易发起方/接收方共享公用路由地址，属于 actor group 观测范围，不作为单一控制者或不同控制者的证明（scope actor group not ownership）。

---

## 6. 判据退化（DEGENERATE）自检与结论陈述

### 6.1 判据退化诊断
- `DEGENERATE_TOTAL_RECEIPTS_ZERO`: **未触发**（总收据数 32,157 > 0）。
- `DEGENERATE_SUCCESS_RECEIPTS_ZERO`: **未触发**（成功收据数 28,330 > 0）。
- `DEGENERATE_V4_SUBSET_ZERO`: **未触发**（V4 子集收据数 22,542 > 0）。
- **退化标记汇总**：`无退化`。

### 6.2 动态拼装裁决文本
```text
数据守恒状态=守恒(差值0); 原始行数=33509, 重复实例=0; 成功收据数=28330, 失败收据数=3827; V4事件数=38016, V4收据分母=22542, 唯一池数=923; 原始31排除数=31, 总体差值=22511; PoolKey条件匹配数=3576, 未知数=34440, 不匹配数=0; 退化标记=无退化
```

---

## 7. 产出制品清单

1. 代码与工具：
   - `tools/chain_census/t072_v4cashledger.py`：独立离线核算工具，内置严格事件解码（exact 6 words）、有符号边界判定、输入独立哈希审计、收据去重 fail-closed 与动态判据拼装。
   - `test_t072_v4cashledger.py`：包含 13 项测试用例的完整回归测试套件（覆盖 signed bounds、bool 严格类型、status 0、extra ABI 拒绝、重复收据一致性、多资产库存、WETH burn、PoolKey 映射、缺失收据处理、真实数据集与退化检测）。
2. 核算制品（位于 `OUT_DIR`: `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T072_v4cashledger`）：
   - `t072_v4_aggregate_summary.json`（11 KB）：普查聚合统计、输入清单哈希审计与守恒核算。
   - `t072_v4_selected_rows.json`（2.5 MB < 100 MB 限制）：选定行结构化数据。
   - `t072_v4_verdict.json`（1.6 KB）：动态裁决与判据。
3. 普查报告：
   - `ops/tri3/T072_V4CASHLEDGER_CN.md`：本报告。
