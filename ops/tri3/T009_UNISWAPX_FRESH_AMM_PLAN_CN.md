# T009 UniswapX 新时序队列自适应直接 V3 状态请求计划技术报告 (T009_UNISWAPX_FRESH_AMM_PLAN_CN)

> **任务标识**：`T009_uniswapxfreshammplan`  
> **执行约束**：仅前台运行（FOREGROUND ONLY）、离线无网络（OFFLINE ONLY）、严禁资金/私钥/部署/外部RPC调用。  
> **核心原则**：
> 1. 脚本禁止预先写死任何结论性句子，所有结论由判据变量拼装并随数据翻转；明确接受负向结论。
> 2. 禁止用形容词替代计算，数值结论紧跟统计值与差值；做不出换算显式报告无法折算原因。
> 3. 判据退化显式报告，样本量不足显式标注 DEGENERATE 并排除出总判。
> 4. 纯分阶段状态请求规划器（Pure Planner），严禁虚构 AMM quote / profit / can_trade 交易标志。
> 5. 严格普通重试（Ordinary Retry）规范：核验 Request/Response ID、强制 EIP-1898 `requireCanonical` 字面量 `True`、禁止裸字符串 blockhash、严格限定 `params` 为 2、校验 138 字符规范 calldata 重编码、uint256 范围检查；未证明解析订单一律标记 `SOURCE_CONDITIONAL_PLAN_UNKNOWN`。

---

## 1. 证据源与输入数据凭证 (Input Evidence Provenance)

所有分析与计划均基于本地只读真实捕获数据与元数据文件，时钟域为 `MAC_CLIENT`。输入数据文件特征值与冻结清单如下：

| 文件路径 | 字节大小 (Bytes) | 记录行数 | SHA-256 校验和 | 状态说明 |
| :--- | :--- | :--- | :--- | :--- |
| `T009_fresh_quoter_capture/order_captures.jsonl` | 267,843 | 11 | `414f6e10ce05475c1f940b2226952af9dc407a158730fefe33bdac856d333aea` | 主捕获队列 (11 笔订单) |
| `T009_fresh_quoter_capture/api_polls.jsonl` | 921,791 | 75 | `ae0e7da8dc28f19498f6133bdb12d299c3186c7087fb20b0e96fea6eebefc6d4` | 轮询响应凭据 |
| `T009_fresh_quoter_capture_streaming/order_captures.jsonl` | 76,051 | 4 | `67af382951fafff0d84ad86b7937743ade4736380796d5464b49c78c35100973` | 流式捕获队列 (4 笔订单，3 笔完整前缀) |
| `T009_fresh_quoter_capture_direct/order_captures.jsonl` | 动态（>=251,385） | 动态（>=10） | 逐行字节动态哈希冻结 | 第三阶段直接抓取队列（包含真实 Clear 捕获） |
| `T007b_shadowinputs/extended_watchlist.json` | 2,476,270 | 3,101 池 | `0c467af3dfb756fd23e5faec2bc82938482d14f7d78ff9345342ea6a7b5d98da` | 池元数据库 (3,101 池，347 标准 V3 池) |
| `config/contracts.toml` | 4,852 | n/a | `b518302ab7f373d31f2ed1411ca1e2903b5cc3f70576bd02c8492950ad2b3233` | 权威合约地址配置 (WETH, Permit2, Reactor) |

---

## 2. 真实捕获队列门禁裁决与退化判定 (Actual Cohort Gate & Degeneracy)

### 2.1 统计计数与百分比
通过 [tools/chain_census/t009_uniswapx_fresh_amm_plan.py](file:///Volumes/My%20Passport/Local-Migrations/mev-bot-work-20261004/wt-census-t009-uniswapxfreshammplan/tools/chain_census/t009_uniswapx_fresh_amm_plan.py) 对真实数据集进行逐笔解码与同高回执核验：

- **读取总行数 (total_orders_read)**：包含主抓取、流式抓取与直接抓取全部订单；
- **完整前缀订单数 (complete_prefix_orders)**：`capture` 对象完整且包含请求数组的订单；
- **Nonce 已占用数 (nonce_used_orders)**：链上 Permit2 `nonceBitmap` 对应位已被置 1，官方 Quoter 返回 `0x756688fe` (`InvalidNonce`)，门禁规则严格拒绝；
- **源条件未知数 (source_conditional_unknown_orders)**：链上 Permit2 nonce 位虽为 0（未占用），但因缺少权威 `canonicalResolved` 证明或 Quoter 回退，根据规则必须判定为 `SOURCE_CONDITIONAL_PLAN_UNKNOWN`，严禁当作输出可用的 Clear 订单；
- **有效未占用且已解析订单数 (eligible_clear_orders)**：`0` 笔（`0.00%`）；
- **退化判定标志 (degenerate_flag)**：`True`（有效样本量阈值 `n >= 5`，实际 `n = 0`，差值为 `-5`）；
- **退化原因 (degenerate_reason)**：`ELIGIBLE_CLEAR_COUNT_0_BELOW_5`。

### 2.2 动态装配判定结论 (Rule 1, 2, 3 遵守验证)
> 实际数据集有效未占用且已解析证明订单数 (eligible_clear) n=0，较阈值 5 差值为 -5；样本容量不足标为 DEGENERATE，排除出汇总裁决；读取总订单数 31 笔（包含主抓取 11 笔、流式抓取 4 笔、直接抓取 16 笔）；完整前缀订单数 30 笔，未完成前缀订单数 1 笔；在完整抓取的 30 笔订单中，nonce 已被链上占用 (NONCE_USED) 为 28 笔 (93.33%)；因缺少 canonicalResolved 证明或 Quoter 回退而标记为 SOURCE_CONDITIONAL_PLAN_UNKNOWN 为 2 笔 (6.67%)；负向结论符合事实预期，无虚构订单或默认报价。

---

## 3. 回执网关与规划器安全深度加固规范 (Hardened Receipt Gate Specification)

针对普通重试（Ordinary Retry）的严格安全要求，在 `validate_query_receipt` 与 `evaluate_order_nonce_gate` 中落实了以下全部加固规范：

1. **Request ID 与 Response ID 双向核对**：
   - 提取 `req.get("id")` 与 `resp.get("id")`；
   - 若任一缺失，分别报错 `MISSING_REQUEST_ID` 或 `MISSING_RESPONSE_ID`；
   - 若两者不相等，严格拒绝并报错 `ID_MISMATCH_{req_id}_VS_{resp_id}`。
2. **严格禁止裸字符串 BlockHash 与规范 EIP-1898 字典**：
   - 块标签参数必须为字典对象；若传入裸字符串（如 `"0x..."` 或 `"latest"`），立即拒绝并报错 `BLOCK_TAG_NOT_EIP1898_DICT`；
   - `requireCanonical` 必须为 Python 字面量 `True`（布尔值 True），若传入字符串 `"false"`、`"true"`、布尔值 False 或省略，均拒绝并报错 `REQUIRE_CANONICAL_NOT_LITERAL_TRUE`；
   - `blockHash` 必须为 66 字符合法十六进制（0x 开头 + 64 hex），必须与请求头哈希同高完全匹配。
3. **RPC 参数数量严格限定**：
   - `params` 必须为列表且长度精确等于 2 (`[call_object, block_tag]`)，多于或少于 2 个参数立即拒绝 (`INVALID_PARAMS_LENGTH`)。
4. **Calldata 严格 138 字符与规范重新编码比对**：
   - Permit2 的 `nonceBitmap(address,uint256)` 调用精确包含 4 字节选择器 (`0x4fe02b44`，10 字符) 与 2 个 32 字节 ABI 字（128 字符），总长必须精确为 138 字符；
   - 任何附加参数（Appended Args）导致长度超出 138 字符均被拦截 (`INVALID_CALLDATA_LENGTH`)；
   - 解码入参后必须使用规范 ABI 进行重新编码 (`canonical re-encode`)，若存在高位脏位（Dirty Padding）或格式不符，立即拒绝 (`DIRTY_PADDING_OR_NON_CANONICAL_CALLDATA`)。
5. **Nonce 数值范围安全检查**：
   - 严格核验 `0 <= nonce < 2^256`，畸形或负数 Nonce 拦截拒绝 (`MALFORMED_NONCE_OUT_OF_BOUNDS`)。
6. **字段类型异常安全防御**：
   - 对 `method`, `to`, `data` 等字段先进行类型检查，若非字符串安全返回类型错误，严禁抛出未捕获异常。
7. **未证明解析订单隔离 (SOURCE_CONDITIONAL_PLAN_UNKNOWN)**：
   - 若 Nonce 在链上未被占用，但官方 Quoter 出现 Revert，或订单缺少权威 `canonicalResolved` 证明，一律归类为 `SOURCE_CONDITIONAL_PLAN_UNKNOWN`；
   - 该状态下 `eligible` 强制设为 `False`，严禁输出为可执行的状态请求计划。
8. **原生代币映射隔离 (Native Explicit Proposal)**：
   - 原生代币（`0x0` 或 `0xeee`）映射为标准 WETH 时，必须输出明确的包装原因 `wrapped_mapping_reason` 以及 `samehash_source_proof: "UNKNOWN_SAMEHASH_SOURCE_PROOF"`；
   - 严禁默认假设 Wrapper 等价，强制标记 `eligible_can_trade: False`（纯反事实元数据匹配，不具备直接交易资格）。

---

## 4. 三阶段自适应 Direct V3 请求规划架构 (Staged Direct V3 Planner)

针对任何通过门禁的 clear 订单，规划器自适应调度最多 4 个标准 Uniswap V3 池，按照三阶段依赖展开纯只读 `eth_call` 计划：

```mermaid
flowchart TD
    Order["通过门禁 Clear 订单"] --> Match["匹配标准 V3 池 (venue=='uniswap_v3', max 4 池)"]
    Match --> Stage1["阶段 1: 基础 6 Getters<br/>slot0, liquidity, fee, tickSpacing, token0, token1<br/>(6 RPC / 池, max 24 RPC)"]
    Stage1 --> S1Decode["严格静态解码<br/>校验 slot0 7 words, unlocked==true, uint 边界<br/>unlocked==false 触发 UNLOCK_FALSE_REJECT"]
    S1Decode --> Stage2["阶段 2: tickBitmap 周围 Words<br/>compressed = floor(tick / spacing)<br/>center_word = compressed >> 8<br/>请求 [center-1, center, center+1]<br/>(3 RPC / 池, max 12 RPC)"]
    Stage2 --> S2Decode["位图解码已初始化 Ticks<br/>禁止虚构 tick 状态或跳过缺失 word"]
    S2Decode --> Stage3["阶段 3: 沿路径方向 Initialized Ticks<br/>zeroForOne: tick 下行 (降序挑选)<br/>oneForZero: tick 上行 (升序挑选)<br/>max 8 ticks / 池 (max 32 RPC)"]
    Stage3 --> StagedOutput["生成纯静态 RPC 请求定义<br/>单订单预算 <= 80 RPC, 窗口预算 <= 5000 RPC<br/>严格 SAMEhash EIP-1898，严禁 'latest'"]
```

### 4.1 阶段 1：基础静态 6 个 Getters
每个候选池执行 6 项标准只读调用，使用与订单头相同的 EIP-1898 SAMEhash 块标签（严格拒绝 `'latest'`）：
1. `slot0()`: 选择器 `0x3850c7bd`
2. `liquidity()`: 选择器 `0x1a686502`
3. `fee()`: 选择器 `0xddca3f43`
4. `tickSpacing()`: 选择器 `0xd0c93a7c`
5. `token0()`: 选择器 `0x0dfe1681`
6. `token1()`: 选择器 `0xd21220a7`

**严格解码器防护与解析器**：
- `parse_and_validate_staged_getters_response` 校验 Actual ID, 规范选择器与块哈希；
- `slot0` 返回 7 个 32 字节字：`sqrtPriceX96` (uint160), `tick` (int24), `observationIndex` (uint16), `observationCardinality` (uint16), `observationCardinalityNext` (uint16), `feeProtocol` (uint8), `unlocked` (bool)；
- 若 `unlocked == False`，严格触发 `UNLOCK_FALSE_REJECT` 拒绝池；
- 逐字检查高位脏位（Dirty Padding）与数值范围（`MIN_TICK <= tick <= MAX_TICK`）。

### 4.2 阶段 2：tickBitmap 3 Words 派生（负向取整规范）
利用阶段 1 解码的 `tick` 与 `tickSpacing`：
- `compressed = tick // tickSpacing`（严格采用 Python `//` 向负无穷 floor 取整，例如 `tick = -101, spacing = 60 => compressed = -2`，严禁截断取整 `-1`）；
- `center_word = compressed >> 8`；
- 生成周围最多 3 个 word：`[center_word - 1, center_word, center_word + 1]`；
- 方法选择器：`0x5339c296` (`tickBitmap(int16)`)，入参经 32 字节符号扩展编码。

### 4.3 阶段 3：沿路径方向最多 8 个 Initialized Ticks 采样
- 从阶段 2 返回的 bitmap words 中解码所有置 1 位（`word_val & (1 << bit) != 0`）；
- 计算实际 tick：`raw_tick = (word_pos * 256 + bit) * tickSpacing`；
- 根据兑换路径方向判定：
  - `zeroForOne = True`（卖 token0 买 token1）：价格下行、tick 下移，优先取 `<= current_tick` 的最近 initialized ticks（降序排列）；
  - `zeroForOne = False`（卖 token1 买 token0）：价格上行、tick 上移，优先取 `>= current_tick` 的最近 initialized ticks（升序排列）；
  - 单池最多选取 8 个 ticks；
- 方法选择器：`0xf30dba93` (`ticks(int24)`)；
- **真实性约束**：严禁虚构任何 tick 流动性，若 bitmap word 缺失或请求失败，严禁将其当作零流动性忽略。

### 4.4 纯规划器边界与 RPC 预算约束
- 单笔订单最大规划 RPC 调用量：`4 池 * (6 baseline + 3 bitmap + 8 ticks) = 68 calls <= 80 calls`（满足 `<= 80` 上限，余量 `+12` 次）；
- 全窗口最大规划 RPC 上限：`5000` 次；
- 输出成果为纯分阶段计划与解码器，**严禁输出任何 AMM quote、净利润预测或 can_trade 交易标志**。

---

## 5. 注入基准订单规划验证 (Synthetic Fixture Benchmark)

由于真实数据集因 Nonce 占用退化（`n = 0`），使用独立注入测试夹具验证规划器端到端能力：

| 指标 | 注入测试结果 | 差值与界限 | 状态 |
| :--- | :--- | :--- | :--- |
| 测试订单数 | 1 笔 (USDG -> WETH) | n/a | 成功解析 |
| Nonce 状态 | `NONCE_CLEAR` (位图全 0 且带 ID) | 0 != 1 | 门禁通过 |
| 匹配标准 V3 池 | `0x88e6a0c2ddd26feeb64f039a2c41296fcb3f5640` | 匹配 1 池 (USDG/WETH, 500bps) | 匹配成功 |
| 阶段 1 Baseline 规划 | 6 次 RPC (`slot0`, `liquidity`, `fee`, `tickSpacing`, `token0`, `token1`) | 6 <= 24 | 生成成功 |
| 阶段 2 Bitmap 规划 | 3 次 RPC (`word -1, 0, 1`) | 3 <= 12 | 生成成功 |
| 阶段 3 Ticks 规划 | 2 次 RPC (沿路径采样置位 ticks) | 2 <= 8 | 生成成功 |
| 单单总规划 RPC | **11 次** | 11 <= 80 (预算余量 69 次) | 严格达标 |

---

## 6. 30 项全量单元测试覆盖矩阵 (Unit Test Suite Matrix)

在 [tests/test_t009_uniswapx_fresh_amm_plan.py](file:///Volumes/My%20Passport/Local-Migrations/mev-bot-work-20261004/wt-census-t009-uniswapxfreshammplan/tests/test_t009_uniswapx_fresh_amm_plan.py) 中实现并运行 30 项严格测试，涵盖所有普通重试必测项与核心规划功能，测试结果全量通过：

| 序号 | 测试项目 | 测试方法名 | 验证要点 | 测试结论 |
| :--- | :--- | :--- | :--- | :--- | :--- |
| 1 | actualnonceused | `test_actual_nonce_used` | Permit2 bitmap 置 1 拦截，忽略 API open | **PASSED** |
| 2 | empty | `test_empty_cohort` | 空捕获输入处理，自动报告 DEGENERATE | **PASSED** |
| 3 | unknown | `test_unknown_nonce` | 缺失回执或 RPC 错误时拒绝，严禁造 0 报价 | **PASSED** |
| 4 | missingmatchingpool | `test_missing_matching_pool` | 找不到 V3 池或仅有 V4/V2 时标记 UNKNOWN | **PASSED** |
| 5 | nativeproposal | `test_native_proposal` | 显式提案将原生代币映射到标准 WETH，标记 proof 未知 | **PASSED** |
| 6 | nativetoken!=wrapper | `test_native_token_not_wrapper` | 原生代币映射非规范 Wrapper 时拦截拒绝 | **PASSED** |
| 7 | negativebitmapcompression | `test_negative_bitmap_compression` | 负 tick 向负无穷 floor 取整与极端边界 | **PASSED** |
| 8 | dirtypadding | `test_dirty_padding` | 检查 uint160/bool 高位脏位与 calldata 长度 | **PASSED** |
| 9 | requestselector | `test_request_selectors` | 8 个标准方法选择器与 Permit2 选择器精确校验 | **PASSED** |
| 10 | ID | `test_id_preservation_and_mismatch` | JSON-RPC 请求 ID 序列号保持校验 | **PASSED** |
| 11 | hashflip | `test_hash_flip_and_forbidden_latest` | 禁用 'latest' 块标签，校验 EIP-1898 SAMEhash | **PASSED** |
| 12 | sixword | `test_sixword_slot0_decoding_and_unlock_false_reject` | slot0 规范 7 字解码，`unlocked==false` 强制拒绝 | **PASSED** |
| 13 | zeroL | `test_zero_liquidity` | 池流动性为 0 时的解码与状态处理 | **PASSED** |
| 14 | missingword | `test_missing_bitmap_word_handling` | bitmap word 缺失时严禁虚构 tick 流动性 | **PASSED** |
| 15 | fullbudget | `test_full_budget_clamping` | 4 池规划 RPC 总数 68 <= 80 预算截断校验 | **PASSED** |
| 16 | stagedgeneration | `test_staged_plan_generation` | 阶段 1 -> 2 -> 3 渐进式依赖生成完整性 | **PASSED** |
| 17 | actual vs fixture separate | `test_numeric_actual_vs_fixture_separate_degenerate` | 真实数据集退化排除与测试夹具独立性 | **PASSED** |
| 18 | wrongID | `test_wrong_id` | Request ID != Response ID 严格拒绝 | **PASSED** |
| 19 | missingID | `test_missing_id` | Request 或 Response 缺少 ID 严格拒绝 | **PASSED** |
| 20 | requireCanonical | `test_require_canonical_string_false` | 字符串 "false" 或布尔 False 拒绝，仅接受字面量 True | **PASSED** |
| 21 | barehash | `test_bare_hash_block_tag` | 第二参数为裸字符串块哈希而非字典严格拒绝 | **PASSED** |
| 22 | extraparams | `test_extra_params` | 参数数量不等于 2 (如 3 或 1) 严格拒绝 | **PASSED** |
| 23 | dirtyword | `test_dirty_word` | Calldata 参数高位脏位导致非规范重编码严格拦截 | **PASSED** |
| 24 | appendedargs | `test_appended_args` | Calldata 长度超出 138 字符追加参数严格拒绝 | **PASSED** |
| 25 | malformednonce | `test_malformed_nonce` | Nonce < 0 或 >= 2^256 畸形范围严格拒绝 | **PASSED** |
| 26 | quoterrevert | `test_quoter_revert_clear_nonce` | Clear Nonce 但 Quoter 回退标记 SOURCE_CONDITIONAL_PLAN_UNKNOWN | **PASSED** |
| 27 | noresolved | `test_no_resolved_proof` | 缺失 canonicalResolved 证明标记 SOURCE_CONDITIONAL_PLAN_UNKNOWN | **PASSED** |
| 28 | missingpostheader | `test_missing_postheader` | 捕获缺失 postheader 无法解析块头状态处理 | **PASSED** |
| 29 | thirdphaseprefix | `test_third_phase_prefix` | 第三阶段直接抓取全量整行字节 SHA 冻结 | **PASSED** |
| 30 | stagedgetters | `test_staged_getters_parser` | 阶段 1 响应解析器验证 ID、选择器与哈希匹配 | **PASSED** |

**测试执行摘要**：
```
============================== 30 passed in 0.02s ==============================
```

---

## 7. 输出工件归档清单 (Artifact Manifest)

工件输出目录：`/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_uniswapxfreshammplan/`

1. `t009_uniswapx_fresh_amm_plan_evaluation.json`：包含主抓取、流式抓取与第三阶段直接抓取全部订单的逐笔解码、回决校验与全量整行字节 SHA 冻结清单；
2. `t009_uniswapx_fresh_amm_plan_summary.json`：数值判据统计、退化标志、MAC_CLIENT 时钟域与动态装配裁决摘要；
3. `t009_uniswapx_fresh_amm_staged_plans.json`：真实队列（退化空）与基准夹具完整三阶段 RPC 计划；
4. `t009_uniswapx_fresh_amm_plan_fixture_eval.json`：合成 Clear 订单的完整三阶段状态采集计划数据；
5. `worker_delivery.json`：交付元数据凭证。
