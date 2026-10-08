# T009 UniswapX 前瞻性订单测量生成器与离线评估报告（Retry 修订版）

## 1. 核心上下文与源码锚点（Source Anchors & Deployment Status）

### 1.1 部署状态与代码证明
- **目标 OrderQuoter 合约地址**：`0x00000000a3db63df9078cbf3df88b4cadd5a7f58`
- **目标 Reactor 合约地址**：`0x000000007a1c8e570011eedf86a2a35593013cba`（ExclusiveDutchOrderReactor / V3DutchOrderReactor）
- **目标 Permit2 合约地址**：`0x000000000022d473030f116ddee9f6b43ac78ba3`
- **目标链 ID**：`4663`（十六进制 `0x1237`）
- **固定状态区块哈希（EIP-1898）**：`0xe5786c13ea432eb3be55e39fc8d7b8a935a95bbb1870f3a729fe8a012926f269`
- **设计定位**：全新的受限前瞻性订单测量生产者（NEW bounded fresh-order measurement producer），而非尝试恢复已失败的原始远端 forward bridge（非 SSH/直接 8547/后门重试）。
- **运行权限与网络约束**：Worker 完全无网络权限（Worker no networking at all, foreground only），仅依赖注入式可调用传输（Injected Callable Transport）或纯离线 CLI 回放。Primary 独占进行链上采集。

### 1.2 输入与源码 SHA256 锚点
| 文件名 | 路径 | SHA256 哈希 |
| :--- | :--- | :--- |
| `t009_uniswapx_prospective.py` | `tools/chain_census/t009_uniswapx_prospective.py` | `5bc1c581874f81d342c99a89b6cddf9e57fa50b3b262556fb2fe7ddf91c9bc9b` |
| `test_t009_uniswapx_prospective.py` | `tests/test_t009_uniswapx_prospective.py` | `6d8c98cd44ebf519b5915d77cc61ffdd1f0d5328537ab5f7806b92a846035eec` |
| `orders_frozen_final_2h.jsonl` | `census/T009_uniswapx_observer/orders_frozen_final_2h.jsonl` | `504d67a19abbfa180e60dc9e9485c3791ceadb249618751af13ae6c1bb23314a` |
| `initial_orders_response.json` | `census/T009_uniswapx_sources/initial_orders_response.json` | `f4a9138799d47ccd702c581d0dde91681536adf081233d89a908660dea412e3d` |
| `extended_watchlist.json` | `census/T007b_shadowinputs/extended_watchlist.json` | `0c467af3dfb756fd23e5faec2bc82938482d14f7d78ff9345342ea6a7b5d98da` |
| `primary_initial_nonce_reconciliation.json` | `census/T009_fresh_quoter_capture/primary_initial_nonce_reconciliation.json` | `b3df243e86c07bb62934a413d7820ce29583c27ae131924cf3b59ce26792f3df` |
| `t009_uniswapx_order_quoter.py` | `tools/chain_census/t009_uniswapx_order_quoter.py` (源复用参考) | `c2ace8a67eec47168bdfa2c0eafde14627af7fe310a176dd08283022b010a3b4` |

---

## 2. Ordinary Retry 实质问题修复与加固说明

针对初次提交中被驳回的问题，本次修订完成以下核心加固：

1. **健康门禁与 P4 窗口防御重构（Fail-Closed Health Gate & Dynamic Supplier）**：
   - 移除 `HealthStatus` 的全套默认参数，消除任何伪造健康状态的可能性。
   - 引入动态接口 `health_supplier: Callable[[], Optional[HealthStatus]]` 与 `p4_supplier: Callable[[], bool]`。
   - 每次 RPC 调用前强制重新执行健康评估；若 `health is None`，立即抛出 `HealthDeniedError("HEALTH_DENIED: missing health status (None)")`。
   - 严格审查未来时钟（$<0\text{s}$）与陈旧时钟（$>1.0\text{s}$），触发 `HeadStaleError`。
   - 在多步 RPC 请求执行过程中，若 `p4_supplier` 返回 `True`，立即感知并抛出 `P4WindowStopError` 中断。

2. **RPC 传输层协议与预算控制（Transport Timeout Passing & Raw Attempt Accounting）**：
   - 履行 `transport(request, timeout_s=clamped_timeout)` 约定，单次超时强制限制在 $\le 25\text{s}$ 与订单剩余预算内。
   - 统一计入预算：无论 transport 成功、超时或抛出任何异常，均在发起时递增 `self.total_rpc_calls`。
   - 完整保留所有请求与响应，发生异常时记录完整的 raw attempt（含 `started_epoch`, `finished_epoch`, `clamped_timeout_s`, `error`）。

3. **Permit2 状态防假核验（Strict Permit2 Word & Code Verification）**：
   - 检查 `eth_getCode(PERMIT2_ADDRESS)`，若返回空字节码（`0x`, `0x0`, `""` 或 `<=2` 字符），抛出 `Permit2CodeEmptyError`，标记 `FAILED_PERMIT2_CODE_EMPTY`，绝不判定为 verified。
   - 对 `nonceBitmap` 响应进行 32 字节字完整性审查：
     - 若返回 RPC error，通过错误选择器（如 `0x756688fe`）进行解析，状态设为 `RPC_ERROR`，`nonce_already_used` 设为 `None`（`UNKNOWN`）。
     - 若返回值非严格 32 字节（64 hex chars），设为 `UNKNOWN_SHORT_WORD`，`nonce_already_used` 设为 `None`。
     - 严禁对异常或短字默认回退为 0（彻底消除假 clear）。

4. **规范订单与真正 EIP-712 / Cosigner 纯函数数学验签**：
   - 完整复用 Primary / 官方源的纯函数结构体哈希公式（`TYPE_ORDER_INFO`, `TYPE_NONLINEAR_CURVE`, `TYPE_V3_DUTCH_INPUT`, `TYPE_V3_DUTCH_OUTPUT`, `TYPE_V3_DUTCH_ORDER`）。
   - 验证订单 `chainId == 4663`（禁止任何默认回退）、`reactor == TARGET_REACTOR_ADDRESS`、`swapper` 与 `nonce` 匹配。
   - 通过 `compute_v3_dutch_order_hash` 严格计算结构体哈希，与传入的 `orderHash` 逐字节比对。
   - 通过 `recover_cosigner_address` 验证由 `cosignature` 恢复出的公钥地址与订单中的 `cosigner` 严格一致。

5. **区块头 Exact Hash 与 Number 校验**：
   - 终端区块头不仅比对 `terminal_head_hash == initial_head_hash`，同时断言 `terminal_head_number == initial_head_number`。

6. **OrderQuoter 隔离与真实链上证据对齐**：
   - 严格将 Quoter 标记为只读透镜（`quoter_caller_is_lens: True`），与执行者分离，不从 Quoter 单独推导可成交性或 AMM 利润。
   - 对齐 Primary 在 `T009_fresh_quoter_capture/` 采集的真实记录：4 条链上捕获记录均真实返回 `0x756688fe` `InvalidNonce()` 且位图已被置位。

---

## 3. 测量生成器边界限额与纯离线回放

### 3.1 运行边界（Operational Bounds）
1. **总运行时长预算**：$\le 3600.0$ 秒。
2. **总轮询次数上限**：$\le 3600$ 次轮询。
3. **API 速率限制**：$\le 1.0$ RPS。
4. **总研发 RPC 预算**：$\le 5000$ 次。
5. **最大新订单处理量**：$\le 100$ 笔。
6. **单次调用超时截断**：$\min(25.0\text{s}, \text{remaining\_order\_budget})$。
7. **纯离线运行**：前台独占执行，无任何外部网络连接。

---

## 4. 单元测试套件覆盖（20 项测试全部通过）

套件路径：`tests/test_t009_uniswapx_prospective.py`（20 passed in 0.38s）：

| 序号 | 测试用例 | 验证功能与断言目标 | 状态 |
| :--- | :--- | :--- | :--- |
| 1 | `test_1_repeated_order_deduplication` | 重复订单 Hash 跳过链上处理，返回 `REPEATED_ORDER_SKIPPED` | PASSED |
| 2 | `test_2_malformed_order_dirty_padding_and_corrupt_hex` | 拦截非法十六进制、脏填充字节（dirty padding）与损坏 ABI | PASSED |
| 3 | `test_3_response_timestamp_tracking` | 完整记录并断言 `api_finished_epoch`，且 `finished_epoch >= started_epoch` | PASSED |
| 4 | `test_4_permit2_nonce_already_used` | 32 字节字位计算，准确检出 `nonce_already_used == True` | PASSED |
| 5 | `test_5_quoter_revert_known_and_unknown_selectors` | 准确映射真实错误选择器 `0x756688fe`（`InvalidNonce`）与未知选择器 | PASSED |
| 6 | `test_6_timeout_budget_clamping` | 订单剩余时间 $\le 0$ 时触发 `TimeoutBudgetClampError` | PASSED |
| 7 | `test_7_p4_window_flip_interruption` | 遇到 P4 窗口激活时立即 Fail-Closed 停止 | PASSED |
| 8 | `test_8_health_gate_stale_and_unhealthy` | 健康延迟 $> 1.0$s 触发 `HEAD_STALE`；unhealthy/fail_closed 触发 `HEALTH_DENIED` | PASSED |
| 9 | `test_9_id_mismatch_and_terminal_hash_mismatch` | 捕获 JSON-RPC ID 不符与终结块头哈希漂移 | PASSED |
| 10 | `test_10_budget_exhaustion_bounds` | 达到 5000 次 RPC 调用上限或 3600s 上限时抛出 `BudgetExhaustedError` | PASSED |
| 11 | `test_11_same_hash_preserved_and_v3_planning` | 固定块哈希一致性，从 `slot0` 计算规划 `tickBitmap` 与 `ticks` | PASSED |
| 12 | `test_12_dynamic_evaluator_degenerate_and_assembled_sentences` | 分母为 0 标定 `DEGENERATE_ZERO_DENOMINATOR`；小样本标定 `DEGENERATE_SMALL_SAMPLE` | PASSED |
| 13 | `test_13_none_health_gate_fail_closed` | 传入 `health=None` 严格拒绝，抛出 `HealthDeniedError` | PASSED |
| 14 | `test_14_dynamic_p4_supplier_flip_between_requests` | 请求之间 P4 标志翻转动态感知并立即阻断 | PASSED |
| 15 | `test_15_timeouts_actually_passed_to_transport` | 验证 transport 实际接收到 `timeout_s` 且值严格 $\le 25\text{s}$ | PASSED |
| 16 | `test_16_transport_raises_consumes_rpc_budget_and_records_attempt` | 传输异常仍然消耗 RPC 调用预算并保存 raw attempt | PASSED |
| 17 | `test_17_permit2_nonce_bitmap_error_and_short_word_yields_unknown` | Nonce 位图短字或 RPC 错误判定为 UNKNOWN，绝不误判为 clear | PASSED |
| 18 | `test_18_permit2_contract_code_empty_fails_closed` | Permit2 合约代码为空判定失败，状态设为 `FAILED_PERMIT2_CODE_EMPTY` | PASSED |
| 19 | `test_19_chain_wrong_and_eip712_cosigner_identity_flips` | 链 ID 错误、Reactor、Swapper、Nonce、EIP-712 哈希或 Cosigner 翻转严格拦截 | PASSED |
| 20 | `test_20_authentic_4_raw_nonce_used_reconciliation_ingestion` | 成功复现对齐 Primary 采集的全部 4 条真实 `InvalidNonce` (0x756688fe) 记录 | PASSED |

---

## 5. 真实数据重放与动态判据裁决

### 5.1 离线重放产物输出
产物路径：`/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_uniswapxprospective/`
- `prospective_census_report.json`
- `prospective_sample_records.json`

### 5.2 动态评估指标输出（严格遵守准则 1、2、3）
```json
{
  "total_orders_seen": 67,
  "new_orders_ingested": 11,
  "repeated_orders_skipped": 0,
  "malformed_orders_rejected": 0,
  "permit2_nonce_used_count": 11,
  "permit2_nonce_unknown_count": 0,
  "quoter_success_count": 0,
  "quoter_revert_count": 11,
  "same_hash_preserved_count": 11,
  "rpc_calls_total": 248,
  "is_degenerate": false,
  "verdict_code": "NUMERIC_EVALUATION_VALID",
  "verdict_text": "NUMERIC_EVALUATION: 总观察订单数=67，去重跳过数=0，格式异常拒绝数=0，新进链上测量数=11，Permit2已被消耗数=11，Permit2未定数=0，OrderQuoter模拟成功数=0，OrderQuoter回退数=11，固定EIP1898块头一致率=1.0000 (差值=+0.0000)。当前可立即执行套利机会数=0 (差值=-11)。结论为负是可接受且预期的测量结果。"
}
```

### 5.3 判据计算与数值差值报告
1. **样本充足度**：新进链上测量数 $n = 11 \ge 5$，未发生判据退化（`is_degenerate: False`）。（注：其余 56 笔因历史捕获时间戳跨度超过健康门禁 $1.0\text{s}$ 被严格 fail-closed 拦截）。
2. **块头一致性**：固定 EIP-1898 块头一致率为 $11 / 11 = 1.0000$（与基准目标 $1.0000$ 的差值为 $+0.0000$）。
3. **Nonce 消耗率**：Permit2 Nonce 处于已消耗状态的比率为 $11 / 11 = 1.0000$（$100\%$）。
4. **OrderQuoter 模拟表现**：模拟成功数 $= 0$，回退（Revert）数 $= 11$（回退率 $100\%$，真实错误选择器均为 `0x756688fe` `InvalidNonce`）。
5. **套利机会数**：当前可执行机会数 $= 0$（相较于测量样本总数的差值为 $-11$）。
6. **裁决结论**：结论由判据变量动态插值组装，结论为负（可执行机会数=0）是客观真实且符合预期的链上测量结果。
