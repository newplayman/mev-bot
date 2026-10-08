# T010: Ramses 分叉三腿 ABI 与静态执行边界设计与核验文档

## 1. 概述与核心原则

本文档记录了对 Ramses V3 分叉三腿套利候选池（以候选 Rank 1 三池为例）的 ABI 规范符合性、源码真实性及链上静态执行边界的离线核验规范。

根据系统核心开发规范：
1. **禁止预先写死结论**：所有判定句子均由判据变量与数值动态拼装，能够随输入数据的变化自适应翻转（Flip）；
2. **严禁形容词替代计算**：任何符合或超限判断必须严格给出原始数值、标准上限与明确差值（例如：`word[5]=50000, uint8_max=255, diff=49745`；无法折算时明确说明原因）；
3. **显式检测判据退化（DEGENERATE）**：对样本量不足（如 $n=2 < 3$）的候选池，显式标注退化并排除出全局准入裁决，不得混入最终准入判决；
4. **源码真实清点与范围限定**：本地真实清点检索范围内的文件与哈希，未检索到写 UNKNOWN，不冒充全局不存在，绝对不猜测 `uint32`；
5. **历史 Executor Callback 支持不等于 3 腿执行能力**：历史执行器（如 `ArbExecutorV1.sol`）中存在某些 callback 标签属于 reported labels，绝不能等同于具备 3 腿套利的链上部署或调度执行能力；
6. **Callback 选择器必须独立 keccak 核验且不假定控制流调用**：字节码中仅 substring 出现 4 字节 selector 仅能记录为 `selector_bytes_present_no_control_flow_proof`，且每个选择器必须由 `eth_utils.keccak` 独核；字节码及其 metadata 不能作为源码认证。

---

## 2. 来源清点与输入文件（Source Inventory）

所有输入文件均来自 `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census`：

| 输入标识 | 绝对路径 | 存在状态 | SHA256 哈希 |
| :--- | :--- | :--- | :--- |
| `T010_primary_current_tri_state_actual` | `.../T010_primary_current_tri_state_actual.json` | `True` | `97513400ca699344741602d1c81cbd270ed08535f515ad427e584cee6c1dbf40` |
| `T010_primary_current_tri_slot0_schema_observation` | `.../T010_primary_current_tri_slot0_schema_observation.json` | `True` | `11508ac2409668851060cda07d2c9cad1561fca2a8a5d356a2af4953f3c8e2d2` |
| `T010_tripackets/engine_boundary_audit` | `.../T010_tripackets/engine_boundary_audit.json` | `True` | `afebef66c8c0b56f5e050457aca8a22c81599919c927cdc66a974b3624a7ad2c` |
| `T006_verified_sources/manifest` | `.../T006_verified_sources/manifest.json` | `True` | `f63ef3b0a6c6ec656c3a74ef5fc99b97cceeb465b7525198bf385979fb36a19f` |

### 本地 Ramses 源码检索审计
- **源码状态**: `VERIFIED`（在 `T010_primary_fork_source_lookup_1402Z` 中清点出三池对应实际源码）
- **源码文件及定义行**: `.../f6f8b35aaf9b_PoolStorage.sol:17`
- **源码哈希**: `c2b05cefa78b9253d955b185dc8e860f5fc504acc0ffcbd3bde294a56babf40a`
- **slot0 返回类型源码定义**: `uint24 feeProtocol`（严格为 uint24，禁止猜测 uint32）
- **协议费语义源码定义**: `integer denominator (1/x)% protocol fee on withdrawal`（取自 PoolStorage.sol:15-16）
- **Callback 选择器定义**: `uniswapV3SwapCallback(int256,int256,bytes) [0xfa461e33]`
- **选择器 keccak 独核**: `eth_utils.keccak("uniswapV3SwapCallback(int256,int256,bytes)")[:4] == fa461e33`

---

## 3. 真实三池 slot0 证据与标准 ABI 拒绝动态计算

### 3.1 真实三池数据（Real Pools Table）

| 池地址 | word[5] 实际值 | uint8 上限 | 超限差值 (diff) | 标准 Uniswap V3 ABI 判据 | 变体认证状态 | 字节码 Callback 选择器证据 |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| `0x6bbaaa39eaa3dd49a8d2721798b120f2f25cdff0` | 50000 | 255 | 49745 | `STANDARD_ABI_REJECTED` | `ABI_VARIANT_UNPROVEN_NEEDS_SOURCE` | `uniswapV3SwapCallback_present_in_bytes_without_control_flow_proof` |
| `0x9b977d504d94cf1efbee30531392545fa55349ab` | 50000 | 255 | 49745 | `STANDARD_ABI_REJECTED` | `ABI_VARIANT_UNPROVEN_NEEDS_SOURCE` | `uniswapV3SwapCallback_present_in_bytes_without_control_flow_proof` |
| `0xcec34dbf52dbea7b78204c0cb2e7277335b8a5f3` | 50000 | 255 | 49745 | `STANDARD_ABI_REJECTED` | `ABI_VARIANT_UNPROVEN_NEEDS_SOURCE` | `uniswapV3SwapCallback_present_in_bytes_without_control_flow_proof` |

### 3.2 动态计算逻辑
标准 Uniswap V3 的 `slot0()` 接口返回 7 个字段：
`(uint160 sqrtPriceX96, int24 tick, uint16 observationIndex, uint16 observationCardinality, uint16 observationCardinalityNext, uint8 feeProtocol, bool unlocked)`。
其中第 5 个字段类型为 `uint8`，最大允许值为 255。
三池链上返回的数据在 word[5] 处均为 `50000`（十六进制 `0x0000...c350`）：
$$\text{diff} = 50000 - 255 = 49745 > 0$$
因此，标准的 Uniswap V3 解码器必须直接拒绝该数据。

---

## 4. 合成对照表（Synthetic Table）

为了验证判据能够随数据正确翻转，构建了合成对照组：

| 用例名称 | 测试目的 | word[5] 数值 | Source 验证 | 判定输出 |
| :--- | :--- | :--- | :--- | :--- |
| `synthetic_standard_uniswap_v3_feeProtocol_8` | 标准 Uniswap V3 正例 | 8 | True (`uint8`) | `STANDARD_ABI_COMPATIBLE`，`NOT_VARIANT` |
| `synthetic_overflow_ramses_candidate_50000_no_source` | Ramses 真实溢出无源码反例 | 50000 | False | `STANDARD_ABI_REJECTED`，`ABI_VARIANT_UNPROVEN_NEEDS_SOURCE` |
| `synthetic_overflow_flag_true_unverified_assertion` | 仅有 flag 和类型但无字节码绑定 | 50000 | True | `STANDARD_ABI_REJECTED`，`UNVERIFIED_SOURCE_ASSERTION` |
| `synthetic_overflow_hypothetical_source_certified_uint24` | 假想已通过源码、ABI 重编码与字节码绑定验证的正例 | 50000 | True (`uint24`) | `STANDARD_ABI_REJECTED` (针对标准 ABI)，`VARIANT_SOURCE_CERTIFIED` |

---

## 5. 静态执行边界与 Callback 审计

1. **本地报价引擎 (`tri_runner.rs`)**：
   - 本地报价闭包已实现（`quote_capability_verdict: IMPLEMENTED_LOCAL_QUOTE_CLOSURE`）。
2. **链上执行器 (`ArbExecutorV2.sol`)**：
   - 链上执行器严格仅支持 2-leg（`legs_supported_count: 2`）。
   - 缺少 3-leg 执行选择器（`missing_3leg_execution_selector: True`）。
   - 执行器标签性质为 `REPORTED_LABEL_ONLY_NOT_INDEPENDENT_PROOF`。
   - 源码引用 SHA 为 `1ea5f71b909ffb7a855c8cf435dbe607a64befcafa5a2eba78dcc36e6f9b86bd`，但不代表链上具备 3-leg 调度部署支持。
3. **综合执行边界结论**：
   `QUOTE_CAPABLE_BUT_EXECUTION_CAPABILITY_MISSING`。

---

## 6. 判据退化审计（Degeneracy Audit）

- 样本观测数：$n = 2$（由真实 `T010_tripackets/candidate_summary.json` 读取，非写死常量）
- 统计置信阈值：$N_{\text{threshold}} = 3$
- 差值：$\text{diff} = 3 - 2 = 1$
- 结论：明确标记为 `DEGENERATE`，必须将其排除出全局准入考量，不得将统计退化池算作合格候选项。

---

## 7. 全局总裁决

```text
GLOBAL_DECISION_NEGATIVE: real_pools=3, standard_abi_rejected=3/3, variant_unproven=3/3, ramses_source=VERIFIED, 3leg_executor_missing=True, sample_degenerate=True (n=2). Outcome: 3-leg Ramses candidate pools CANNOT be certified for standard V3 execution or production quote due to: abi_compatible_or_certified, executor_supports_3leg, sample_confidence_valid.
```

