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

### 1.2 只读源输入与工作产物 SHA256 锚点
| 文件名 | 路径 | SHA256 哈希 |
| :--- | :--- | :--- |
| `OrderQuoter.sol` | `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_uniswapx_quoter_sources/OrderQuoter.sol` | `54d90eccf8b5ce434a62db019bb627e77203a810f5b3e592ed34f8103eb2b50a` |
| `IReactor.sol` | `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_uniswapx_quoter_sources/IReactor.sol` | `746782529a446f8ee500d763ba93e3bb0dfac93b5cae14f72d7606c29bcc2205` |
| `IReactorCallback.sol` | `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_uniswapx_quoter_sources/IReactorCallback.sol` | `9d3b4ae2939e983f17d43117840c6750c39805d565a158bc972b78f8af516532` |
| `ReactorStructs.sol` | `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_uniswapx_sources/ReactorStructs.sol` | `21ca774c25cf8e1bcfbe2ba27a652f5e04f36debda6bb8f4f01db7f1da659e2c` |
| `ExclusivityLib.sol` | `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_uniswapx_sources/ExclusivityLib.sol` | `d1bf7e1e300aabad17d45842a0b17b9c220e9a705eba1d80647fe4d2bb581209` |
| `primary_chain_deployment_probe.json` | `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_uniswapx_sources/primary_chain_deployment_probe.json` | `b2bdd86f2e43a2e2d6549ab04712378ce2d6ea43f506c584037c93dd52a2aabb` |
| `T009_uniswapx_primary_final_fill_reconciliation.json` | `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_uniswapx_primary_final_fill_reconciliation.json` | `3a7cf246e236959f96e8e8ef70250e7646929a83ac0885db7291c1788b9bb7f9` |
| `t009_uniswapx_order_quoter.py` | `tools/chain_census/t009_uniswapx_order_quoter.py` | `c2ace8a67eec47168bdfa2c0eafde14627af7fe310a176dd08283022b010a3b4` |
| `test_t009_uniswapx_order_quoter.py` | `tests/test_t009_uniswapx_order_quoter.py` | `92b4500190205fc1e1009b657a8a62807ef7b42198ba7b2054e77e3dcca207c8` |
| `order_quoter_census.json` | `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_uniswapxquoter/order_quoter_census.json` | `e8790465592d34ac29ec443296f51b1c812ed6996c5bbb1e248076e9a68d0c1d` |
| `order_quoter_request_plans_bounded10.json` | `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T009_uniswapxquoter/order_quoter_request_plans_bounded10.json` | `dbbff6f098ecff1cfed953eae8704cdba399b3c6dca867c9c0704539fd9659ba` |

---

## 2. OrderQuoter 内部机制与能力边界审计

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

1. **回调前运行的验证项（Validations BEFORE Callback）**：
   - Permit2 授权与 Nonce 翻转检查（若已使用则抛出 `InvalidNonce()`，选择器 `0x756688fe`）；
   - 订单截止时间检查（若超时则抛出 `DeadlineReached()`，选择器 `0xb08ce5b3`）；
   - 独占期逻辑（`ExclusivityLib` 判定调用者是否具备填充权）；
   - 这些校验在 Reactor 触发 `reactorCallback` **之前** 已由 Reactor 执行完毕。
2. **未执行的操作（DO NOT Run）**：
   - `reactorCallback` 故意抛出 revert 并附带 ABI 编码后的 `ResolvedOrder`（即 long revert，长度 $\ge 192$ 字节）；
   - 随之触发 EVM 状态回滚；
   - **代币实际向输出接收方划转（Output Delivery）未发生**（实际资产转移量为 $0$）；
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

## 3. 修正后的纯请求编码器与严格响应解析器架构

### 3.1 普通重试（Ordinary Retry）针对性修复项
在本次实施中，严格针对反馈的所有缺陷进行了修正：
1. **`extract_reactor` 严格化**：
   - 将解码模式变更为 `strict=True`；
   - 增加强制 canonical re-encode 校验：`eth_abi.encode([V3_DUTCH_ORDER_ABI_TYPE], [decoded]) == order_bytes`；
   - 彻底移除 fallback 启发式，拒绝任何非规范追加字节或脏填充。
2. **`encode_quote_request` 强化与核验**：
   - 移除了对 missing chainId 默认 fallback 为 4663 的行为。若缺失 chainId 或链 ID 不等于 4663，严格报错拒绝；
   - 严密核对 `order_bytes` 内解出的 `reactor == 0x000000007a1c8e570011eedf86a2a35593013cba`；
   - 核验 `swapper` 与 `nonce`，必须与传入 API 字段完全精确一致；
   - 复用 Primary 纯校验函数真实计算 EIP-712 Order Hash，验证与 `orderHash` 精确匹配；
   - 真实恢复 cosigner 地址，验证与订单内部 `cosigner` 完全一致；若 cosignature 字节被翻转或无效，严格拒绝；
   - 核验 raw public signature 长度必须为 65 字节（130 十六进制字符），且非全零；
   - 有界 gas 约束：除了元数据 `request_gas: 500000` 外，直接在 `eth_call_payload["params"][0]["gas"]` 写入十六进制值 `"0x7a120"`。
3. **`parse_response` 纠错与 Linkage 强化**：
   - **移除伪 `head_hash`**：纠正把 ABI tuple 首部 32 字节 offset 当作 headhash 的事实错误；
   - 校验 RPC envelope id：若响应为 dict，严格检查 `envelope["id"] == request_id`，不匹配返回 `REJECTED_MISMATCHED_REQUEST_ID`；
   - 引入真实的请求上下文关联：`request_method: "eth_call"`、`request_fixed_block_hash: "0xe5786c13ea432eb3be55e39fc8d7b8a935a95bbb1870f3a729fe8a012926f269"`；
   - 响应解码后执行严格的 `eth_abi.encode([RESOLVED_ORDER_ABI_TYPE], [decoded_tuple]) == data_bytes` 校验；存在多余字节返回 `REJECTED_APPENDED_BYTES`，存在脏填充返回 `REJECTED_DIRTY_PADDING`；
   - 错误选择器解析：仅精确匹配 `CAPTURED_ERROR_SELECTORS` 捕获的源选择器，未捕获的选择器返回 `REVERT_UNKNOWN_SELECTOR` 且不猜测错误名称。
4. **样本有界化与 Actual Fill Join**：
   - 将生成的请求计划严格限制在 $\le 10$ 个（实际生成 10 个）；
   - 从实际链上对账源 `T009_uniswapx_primary_final_fill_reconciliation.json` 读取 $67$ 笔成交订单建立哈希索引，进行真正的 actual Fill join；
   - 仅对匹配到成交记录的订单标注 `ALREADY_FILLED_IN_ORIGINAL_PHASE` 并附带 `tx_hash`、`block_number` 等证据，杜绝硬编码。

---

## 4. 数据评估与数值裁决（Numeric Verdicts & Degeneracy Auditing）

根据系统要求，所有结论句必须由判据变量拼装，禁止预先写死；禁止用形容词替代计算；判据退化（分母接近 0 或样本量过小）显式标 `DEGENERATE` 并排除出总判。

### 4.1 样本规模与退化判定
- **最小样本量门槛（Min Sample Size）**：$5$
- **处理的订单总数（$n$）**：$67$
- **样本充分性计算**：$n = 67 \ge 5$（差值 $= +62$），未触发小样本退化；
- **分母状态**：$n = 67 > 0$，无除以零退化风险；
- **退化标记（`is_degenerate`）**：`false`。

### 4.2 编码与核验衍生数值
- **成功编码并通过全部严格校验的订单数**：$67$
- **编码成功率（Success Rate）**：$67 / 67 = 1.0000$（$100.00\%$）
- **编码失败数**：$0$（失败率 $= 0.0000$）
- **EIP-712 哈希一致率**：$67 / 67 = 1.0000$（差值 $= 0$）
- **Cosigner 恢复完全匹配率**：$67 / 67 = 1.0000$（差值 $= 0$）
- **实际 Fill 对账匹配数（Actual Fill Join）**：$67$（匹配率 $= 67 / 67 = 1.0000$）
- **生成的有界请求计划数（Bounded Plans Emitted）**：$10$（满足上限 $\le 10$）
- **计划状态分类**：通过真实对账关联，全部 $10$ 笔计划均分类为 `ALREADY_FILLED_IN_ORIGINAL_PHASE`（匹配证据：存在链上对应 `tx_hash` 与 `block_number`）。

### 4.3 动态拼装裁决文本
```text
Processed n=67 orders: successful_encodings=67 (rate=1.0000), failed_encodings=0 (rate=0.0000), bounded_plans_emitted=10 (cap<=10), actual_fills_joined=67 (rate=1.0000).
```

---

## 5. 测试验证交付（Pytest Execution & Test Coverage）

本地运行针对 `tests/test_t009_uniswapx_order_quoter.py` 的全套测试：
- **测试用例总数**：$33$ 项
- **通过数量**：$33$ 项（$100\%$ 通过）
- **失败与错误数量**：$0$
- **耗时**：$0.89$ 秒

```text
============================= test session starts ==============================
platform darwin -- Python 3.13.2, pytest-8.1.1, pluggy-1.6.0
rootdir: /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-census-t009-uniswapxquoter
plugins: respx-0.22.0, anyio-4.9.0, asyncio-0.23.7
asyncio: mode=Mode.STRICT
collected 33 items

tests/test_t009_uniswapx_order_quoter.py::test_extract_reactor_valid PASSED [  3%]
tests/test_t009_uniswapx_order_quoter.py::test_reject_wrong_reactor PASSED [  6%]
tests/test_t009_uniswapx_order_quoter.py::test_reject_noncanonical_order_bytes_dirty_padding PASSED [  9%]
tests/test_t009_uniswapx_order_quoter.py::test_reject_noncanonical_order_bytes_appended PASSED [ 12%]
tests/test_t009_uniswapx_order_quoter.py::test_reject_truncated_order_bytes PASSED [ 15%]
tests/test_t009_uniswapx_order_quoter.py::test_reject_missing_chain_id PASSED [ 18%]
tests/test_t009_uniswapx_order_quoter.py::test_reject_wrong_chain_id PASSED [ 21%]
tests/test_t009_uniswapx_order_quoter.py::test_reject_missing_signature PASSED [ 24%]
tests/test_t009_uniswapx_order_quoter.py::test_reject_invalid_signature_length PASSED [ 27%]
tests/test_t009_uniswapx_order_quoter.py::test_reject_all_zero_signature PASSED [ 30%]
tests/test_t009_uniswapx_order_quoter.py::test_reject_missing_nonce PASSED [ 33%]
tests/test_t009_uniswapx_order_quoter.py::test_reject_mismatched_nonce PASSED [ 36%]
tests/test_t009_uniswapx_order_quoter.py::test_reject_mismatched_swapper PASSED [ 39%]
tests/test_t009_uniswapx_order_quoter.py::test_reject_mismatched_eip712_order_hash PASSED [ 42%]
tests/test_t009_uniswapx_order_quoter.py::test_reject_flipped_cosignature PASSED [ 45%]
tests/test_t009_uniswapx_order_quoter.py::test_encode_quote_request_pure_structure PASSED [ 48%]
tests/test_t009_uniswapx_order_quoter.py::test_encode_quote_request_with_actual_fill_join PASSED [ 51%]
tests/test_t009_uniswapx_order_quoter.py::test_captured_error_selectors PASSED [ 54%]
tests/test_t009_uniswapx_order_quoter.py::test_parse_quoter_response_error_dict PASSED [ 57%]
tests/test_t009_uniswapx_order_quoter.py::test_parse_quoter_response_rpc_envelope_id_mismatch PASSED [ 60%]
tests/test_t009_uniswapx_order_quoter.py::test_parse_quoter_response_absent_and_empty PASSED [ 63%]
tests/test_t009_uniswapx_order_quoter.py::test_parse_canonical_resolved_order_success_no_fake_headhash PASSED [ 66%]
tests/test_t009_uniswapx_order_quoter.py::test_parse_reject_appended_bytes PASSED [ 69%]
tests/test_t009_uniswapx_order_quoter.py::test_parse_reject_dirty_padding PASSED [ 72%]
tests/test_t009_uniswapx_order_quoter.py::test_parse_mismatched_order_hash PASSED [ 75%]
tests/test_t009_uniswapx_order_quoter.py::test_parse_mismatched_swapper PASSED [ 78%]
tests/test_t009_uniswapx_order_quoter.py::test_parse_multiple_outputs PASSED [ 81%]
tests/test_t009_uniswapx_order_quoter.py::test_exclusivity_boundaries_quoter_vs_exclusive_filler PASSED [ 84%]
tests/test_t009_uniswapx_order_quoter.py::test_exclusivity_boundaries_after_decay PASSED [ 87%]
tests/test_t009_uniswapx_order_quoter.py::test_exclusivity_boundaries_degenerate PASSED [ 90%]
tests/test_t009_uniswapx_order_quoter.py::test_dynamic_evaluator_metrics_degenerate PASSED [ 93%]
tests/test_t009_uniswapx_order_quoter.py::test_dynamic_evaluator_metrics_valid_bounded_plans PASSED [ 96%]
tests/test_t009_uniswapx_order_quoter.py::test_actual_source_hash_verification_with_real_api_orders PASSED [100%]

============================== 33 passed in 0.89s ==============================
```
