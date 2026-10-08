# T009 官方 OrderQuoter 离线请求规划、严格响应解析器与能力边界审计报告

## 1. 核心上下文与源码锚点（Source Anchors & Deployment Status）

### 1.1 部署状态与代码证明
- **目标 Quoter 合约地址**：`0x00000000a3db63df9078cbf3df88b4cadd5a7f58`
- **目标 Reactor 合约地址**：`0x000000007a1c8e570011eedf86a2a35593013cba`（ExclusiveDutchOrderReactor / V3DutchOrderReactor）
- **目标链 ID**：`4663`（十六进制 `0x1237`）
- **固定状态区块哈希（EIP-1898）**：`0xe5786c13ea432eb3be55e39fc8d7b8a935a95bbb1870f3a729fe8a012926f269`
- **链上部署字节码证据**：通过 `primary_chain_deployment_probe.json` 捕获的 `eth_getCode` 原始返回证明，合约代码大小为 `3709` 字节，证明链上存在已部署代码（code present）。
- **验证状态与等价性**：
  - Sourcify 查找返回 `HTTP 404 Not Found`；
  - 源码与已部署字节码等价性判定：**`UNKNOWN`**（无法证明字节码编译完全一致，亦无已验证注册表，仅能确认代码存在于链上）；
  - 官方捕获的 `OrderQuoter.sol` 为目前唯一的候选源码。

### 1.2 只读源输入 SHA256 锚点
| 文件名 | 路径 | SHA256 哈希 |
| :--- | :--- | :--- |
| `OrderQuoter.sol` | `census/T009_uniswapx_quoter_sources/OrderQuoter.sol` | `54d90eccf8b5ce434a62db019bb627e77203a810f5b3e592ed34f8103eb2b50a` |
| `IReactor.sol` | `census/T009_uniswapx_quoter_sources/IReactor.sol` | `746782529a446f8ee500d763ba93e3bb0dfac93b5cae14f72d7606c29bcc2205` |
| `IReactorCallback.sol` | `census/T009_uniswapx_quoter_sources/IReactorCallback.sol` | `9d3b4ae2939e983f17d43117840c6750c39805d565a158bc972b78f8af516532` |
| `ReactorStructs.sol` | `census/T009_uniswapx_sources/ReactorStructs.sol` | `21ca774c25cf8e1bcfbe2ba27a652f5e04f36debda6bb8f4f01db7f1da659e2c` |
| `ExclusivityLib.sol` | `census/T009_uniswapx_sources/ExclusivityLib.sol` | `d1bf7e1e300aabad17d45842a0b17b9c220e9a705eba1d80647fe4d2bb581209` |
| `primary_chain_deployment_probe.json` | `census/T009_uniswapx_sources/primary_chain_deployment_probe.json` | `b2bdd86f2e43a2e2d6549ab04712378ce2d6ea43f506c584037c93dd52a2aabb` |
| `t009_uniswapx_order_quoter.py` | `tools/chain_census/t009_uniswapx_order_quoter.py` | `ff8b7029d3fed52e35f0c9a393198d2f08365ddf6291995ef664b65f5b71f84f` |
| `test_t009_uniswapx_order_quoter.py` | `tests/test_t009_uniswapx_order_quoter.py` | `0612b0211416c69b7aba9a971457fef7a12049e716a5370251542f024d55d157` |

---

## 2. OrderQuoter 内部机制与能力边界审计（Point 1）

### 2.1 执行与回滚机制（ExecuteWithCallback -> Long Revert）
根据 `OrderQuoter.sol` 的源码实现：
```solidity
function quote(bytes memory order, bytes memory sig) external returns (ResolvedOrder memory result) {
    try IReactor(getReactor(order)).executeWithCallback(SignedOrder(order, sig), bytes("")) {}
    catch (bytes memory reason) {
        result = parseRevertReason(reason);
    }
}

function reactorCallback(ResolvedOrder[] memory resolvedOrders, bytes memory) external pure {
    if (resolvedOrders.length != 1) {
        revert OrdersLengthIncorrect();
    }
    bytes memory order = abi.encode(resolvedOrders[0]);
    assembly {
        revert(add(32, order), mload(order))
    }
}
```

1. **回调前运行的验证项**：
   - Permit2 授权与 Nonce 翻转检查（`InvalidNonce()`）；
   - 订单截止时间检查（`DeadlineReached()`）；
   - 独占期逻辑（`ExclusivityLib` 判定）；
   - 这些校验在 Reactor 触发 `reactorCallback` **之前** 已由 Reactor 执行。
2. **未执行的操作（DO NOT Run）**：
   - `reactorCallback` 故意抛出 revert 并附带 ABI 编码后的 `ResolvedOrder`（即 long revert，长度 $\ge 192$ 字节）；
   - 随之触发 EVM 状态回滚；
   - **代币实际向输出接收方划转（Output Delivery）未发生**（$0$ 笔代币实际转移）；
   - **AMM 路由流动性兑换（AMM Routing / Fill Execution）未发生**；
   - **链上净 Gas 消耗（Gas Net）未发生**（调用仅为纯只读 `eth_call` 模拟）。
3. **成功结论语义（Quote Success Semantics）**：
   - `quote.success` 仅代表模拟过程中的 revert-capture 成功；
   - **不代表** 接收方收到资产；
   - **不代表** 测量了真实 AMM 净 gas；
   - **不代表** 订单具有实际盈利性（PNL）或具备完全成交保证（No Statement of Fullfillability）。

### 2.2 Caller 身份扭曲与独占期 25 bps 边界分析（Caller-Specific Distortion）
在 `OrderQuoter.quote()` 调用 Reactor 时，Reactor 内部的 `msg.sender` 是 `OrderQuoter` 的地址（`0x00000000a3db63df9078cbf3df88b4cadd5a7f58`），而非我们的套利/执行者地址（`ourfiller`）。

根据 `ExclusivityLib.sol`：
```solidity
function hasFillingRights(address exclusive, uint256 exclusivityEnd, uint256 currentPosition)
    internal view returns (bool)
{
    return exclusive == address(0) || currentPosition > exclusivityEnd || exclusive == msg.sender;
}
```

- **独占期内（$currentPosition \le exclusivityEnd$）**：
  - 若候选执行者是配置的独占填充者（`exclusive_filler`）：其执行乘数为 $10000$ 基点（无惩罚，差值 = $0$ bps）；
  - 但当通过 `OrderQuoter` 进行报价时，由于 `OrderQuoter != exclusive_filler`，`hasFillingRights` 返回 `false`，输出需求按 $(10000 + 25) / 10000$ 放大（增加 $25$ bps 产出要求）；
  - **差值计算**：Quoter 视角输出需求乘数（$10025$ bps）与独占执行者实际需求乘数（$10000$ bps）之差为 $+25$ bps；
  - 这证明 Quoter 返回的数据是特定于调用者身份（caller-specific）的；不能从 Quoter 成功推断非独占者可按该价格成交，亦不能推断最佳调用者（best caller）。

---

## 3. 纯请求编码器与严格响应解析器（Points 2 & 3）

### 3.1 纯请求编码器（Pure Request Encoder）
- **目标 Quoter**：`0x00000000a3db63df9078cbf3df88b4cadd5a7f58`
- **底层 Reactor 校验**：严格校验 `reactor == 0x000000007a1c8e570011eedf86a2a35593013cba`，不匹配则拒绝；
- **签名与哈希上下文**：校验 `orderHash`、`swapper`、`nonce`、`signature`；
- **函数选择器**：`0x41d88d69`（`quote(bytes,bytes)`）；
- **执行安全**：
  - 仅生成静态 JSON 计划，严禁网络执行；
  - 无钱包、无私钥、无资金授权、无交易发送；
  - 显式限定元数据：`bounded_gas_limit: 500000`，`bounded_max_batch_size: 10`。

### 3.2 严格响应解析器（Canonical ABI Response Parser）
- **规范 ResolvedOrder 结构体解码**：
  - 解码字段：`request_id`、`head_hash`、`order_hash`、`reactor`、`swapper`、`input_token`、`input_amount`、`input_max_amount`、`outputs`（含 `token`、`amount`、`recipient`）、`sig_hex`；
  - 未支持字段标记为 `UNKNOWN`（如 `source_curve: UNKNOWN`、`gas_source: UNKNOWN`）；
  - 遇到脏填充（dirty padding）或非规范 ABI 编码直接标记 `REJECTED_NONCANONICAL_ABI`；
  - 遇到订单哈希不匹配直接标记 `REJECTED_MISMATCHED_ORDER_HASH`；
  - 遇到 Swapper 不匹配直接标记 `REJECTED_MISMATCHED_SWAPPER`。
- **自定义错误解析器（Custom Selectors Table）**：
  - 严格匹配实际捕获源码中的 15 个自定义 error 签名及 Permit2 错误（绝不进行猜测映射）：
    - `0x06ee9878`: `OrdersLengthIncorrect()`
    - `0x0e996766`: `InvalidDecayCurve()`
    - `0x3728b83d`: `InvalidAmount(uint256)`
    - `0x4ddf4a64`: `InvalidReactor()`
    - `0x82e75656`: `FeeTooLarge(address,uint256,address)`
    - `0xa305df82`: `InvalidCosignerOutput()`
    - `0xac9143e7`: `InvalidCosignerInput()`
    - `0xb08ce5b3`: `DeadlineReached()`
    - `0xb9ec1e96`: `NoExclusiveOverride()`
    - `0xd7815be1`: `InvalidCosignature()`
    - `0xedc7e2e4`: `InputAndOutputFees()`
    - `0xeddf07f5`: `InvalidFeeToken(address)`
    - `0xf4b3b1bc`: `NativeTransferFailed()`
    - `0xff633a38`: `LengthMismatch()`
    - `0xfff08303`: `DuplicateFeeOutput(address)`
    - `0x756688fe`: `InvalidNonce()`
    - `0xcd21db4f`: `SignatureExpired(uint256)`
    - `0x815e1d64`: `InvalidSigner()`
    - `0xb0669cbc`: `InvalidContractSignature()`
  - 未识别选择器：输出 `UNKNOWN_ERROR_SELECTOR:0x...` 并保留原始 revert 数据；
  - 空响应或截断数据：标记 `REJECTED_EMPTY_RESPONSE` 或 `REJECTED_TRUNCATED_ERROR`；
  - 实际 RPC 缺失：直接评估为 `UNKNOWN`，不挂起等待。

---

## 4. 67 笔历史订单普查与计划生成（Point 4）

### 4.1 数据来源与去重
- `orders_frozen_final_2h.jsonl`：解析包含 $66$ 笔唯一订单；
- `initial_orders_response.json`：包含 $1$ 笔订单；
- **全量去重后订单总数**：$N = 67$ 笔。

### 4.2 数值指标与动态裁决（无硬编码结论）
- **处理样本总数**：$n = 67$
- **退化判定阈值**：$min\_sample\_size = 5$
- **退化状态**：$is\_degenerate = False$（$67 \ge 5$，满足统计阈值）
- **请求编码成功数**：$67$
- **请求编码失败数**：$0$
- **编码成功率**：$1.0000$（$67 / 67$）
- **编码失败率**：$0.0000$（$0 / 67$）
- **目标 Reactor 匹配率**：$1.0000$（$67 / 67$ 均为 `0x000000007a1c8e570011eedf86a2a35593013cba`）
- **状态标志**：
  - `original_phase_state: "ALREADY_FILLED_IN_ORIGINAL_PHASE"`
  - `live_executable_state: "NOT_CURRENT_LIVE"`
  - `execution_allowed: False`（严禁伪造执行）
  - `bounded_max_batch_size: 10`
- **动态拼装裁决文本**：
  `"Processed n=67 orders: successful_encodings=67 (rate=1.0000), failed_encodings=0 (rate=0.0000)."`
- **裁决代码**：`VALID_NUMERIC_EVALUATION`

### 4.3 交付文件清单（OUT_DIR）
交付成果位于 `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_uniswapxquoter/`：
1. `order_quoter_request_plans_67.json`（大小约 299 KB，包含 67 个符合 EIP-1898 规范的 eth_call 静态计划）；
2. `order_quoter_census.json`（数值普查结果与动态指标元数据）。

---

## 5. 单元与边界测试结果（Meaningful Tests Verification）

所有测试位于 `tests/test_t009_uniswapx_order_quoter.py`，经前台 `pytest -v` 验证全部通过：

```
tests/test_t009_uniswapx_order_quoter.py::test_extract_reactor_valid PASSED [  5%]
tests/test_t009_uniswapx_order_quoter.py::test_reject_wrong_reactor PASSED [ 10%]
tests/test_t009_uniswapx_order_quoter.py::test_reject_truncated_order_bytes PASSED [ 15%]
tests/test_t009_uniswapx_order_quoter.py::test_reject_missing_signature PASSED [ 20%]
tests/test_t009_uniswapx_order_quoter.py::test_reject_malformed_hex_signature PASSED [ 25%]
tests/test_t009_uniswapx_order_quoter.py::test_encode_quote_request_pure_structure PASSED [ 30%]
tests/test_t009_uniswapx_order_quoter.py::test_captured_error_selectors PASSED [ 35%]
tests/test_t009_uniswapx_order_quoter.py::test_parse_quoter_response_error_dict PASSED [ 40%]
tests/test_t009_uniswapx_order_quoter.py::test_parse_quoter_response_absent_and_empty PASSED [ 45%]
tests/test_t009_uniswapx_order_quoter.py::test_parse_canonical_resolved_order_success PASSED [ 50%]
tests/test_t009_uniswapx_order_quoter.py::test_parse_mismatched_order_hash PASSED [ 55%]
tests/test_t009_uniswapx_order_quoter.py::test_parse_mismatched_swapper PASSED [ 60%]
tests/test_t009_uniswapx_order_quoter.py::test_parse_multiple_outputs PASSED [ 65%]
tests/test_t009_uniswapx_order_quoter.py::test_parse_noncanonical_abi_dirty_padding PASSED [ 70%]
tests/test_t009_uniswapx_order_quoter.py::test_exclusivity_boundaries_quoter_vs_exclusive_filler PASSED [ 75%]
tests/test_t009_uniswapx_order_quoter.py::test_exclusivity_boundaries_after_decay PASSED [ 80%]
tests/test_t009_uniswapx_order_quoter.py::test_exclusivity_boundaries_degenerate PASSED [ 85%]
tests/test_t009_uniswapx_order_quoter.py::test_dynamic_evaluator_metrics_degenerate PASSED [ 90%]
tests/test_t009_uniswapx_order_quoter.py::test_dynamic_evaluator_metrics_valid PASSED [ 95%]
tests/test_t009_uniswapx_order_quoter.py::test_ingest_all_67_source_orders PASSED [100%]

============================== 20 passed in 0.20s ==============================
```

- **测试用例总数**：$20$ 项
- **通过数量**：$20$ 项
- **失败数量**：$0$ 项
- **通过率**：$100.0\%$
