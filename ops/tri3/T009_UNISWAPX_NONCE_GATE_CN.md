# T009 UniswapX Permit2 Nonce Gate 与 Swapper 资金授权前置门禁审计报告

> **执行规范与纪律**
> - **纯数值判据**：严禁使用形容词替代计算。所有结论紧跟实测数值与差值（Delta）。
> - **零预设死结论**：所有裁决句子均由判据变量与数值计算动态装配，随底层链上数据动态翻转。
> - **退化自检**：对小样本队列（$n < 2$）或零分母显式标记 `DEGENERATE`，排除出全局总裁决。
> - **非实盘成交认证**：门禁审计仅覆盖执行前的链上前置状态（Pre-requisites），税率（Tax）、外部验证合约及回调逻辑在离线未仿真状态下严格标记为 `UNKNOWN`。本报告明确标为 `NOT_RUNTIME_FILL_CERTIFIED`。

---

## 1. 审计目标与第一性原理

在 UniswapX Dutch_V3 协议体系（部署于 Robinhood Arbitrum Orbit 链，ChainId: 4663）中，订单的成交不依赖链上预存资金池，而是依赖填充者（Filler）在 `Reactor` 合约中调用 `execute`，再由 `Reactor` 经由 `Permit2` 协议拉取发起者（Swapper）授权的代币。

因此，任何挂单在具备潜在套利或填充价值前，必须通过三道严格的链上物理状态前置门禁（Prerequisite Gates）：
1. **Permit2 Nonce 状态**：订单签名中的 `nonce` 必须未被置位消耗或撤单作废；
2. **Swapper 代币余额**：发起者在输入代币（Input Token）合约中的即时余额必须 $\ge$ 订单要求的输入数量；
3. **Permit2 授权额度**：发起者必须在输入代币合约中将 Permit2 合约（`0x000000000022d473030f116ddee9f6b43ac78ba3`）授权为 Spender，且额度 $\ge$ 订单要求的输入数量。

---

## 2. Permit2 官方源码规范与数学见证

### 2.1 位图计算原理（BitMap Math）

依据 Permit2 官方合约 `SignatureTransfer.sol`（源码见证：`T009_uniswapx_permit2_sources/SignatureTransfer.sol`）：
```solidity
function bitmapPositions(uint256 nonce) private pure returns (uint248 wordPos, uint8 bitPos) {
    wordPos = uint248(nonce >> 8);
    bitPos = uint8(nonce);
}
```

其底层计算公式严格定义如下：
- **Word 槽位索引**：$\text{wordPos} = \lfloor \text{nonce} / 256 \rfloor = \text{nonce} \gg 8$（在 EVM 中截断为 `uint248`）。
- **Bit 偏移索引**：$\text{bitPos} = \text{nonce} \pmod{256} = \text{nonce} \ \& \ 255$（范围 $0 \le \text{bitPos} \le 255$）。
- **Bitmap 翻转判定**：
  $$\text{bitMask} = 1 \ll \text{bitPos}$$
  $$\text{isUsed} = (\text{nonceBitmap}[\text{owner}][\text{wordPos}] \ \& \ \text{bitMask}) \ne 0$$

### 2.2 官方源码 6 大锚点核验

针对 `SignatureTransfer.sol` 进行文本与哈希静态审查，所有 6 项核心锚点均完全吻合（吻合数 = 6/6，差值 = 0）：
1. `function bitmapPositions(uint256 nonce)`：存在
2. `wordPos = uint248(nonce >> 8)`：存在
3. `bitPos = uint8(nonce)`：存在
4. `function _useUnorderedNonce(`：存在
5. `nonceBitmap[from][wordPos] ^= bit`：存在
6. `function invalidateUnorderedNonces(`：存在

### 2.3 部署字节码核验（Boundary Attestation）

- **部署地址**：`0x000000000022d473030f116ddee9f6b43ac78ba3`
- **捕获字节码长度**：9152 字节（Hex 长度 18306 字符）
- **代码状态**：链上已部署且与 Arbitrum 规范部署一致。

---

## 3. 门禁审计执行数据与微观指标

基于只读前向捕获文件（`captures.jsonl`），共处理样本记录 $n=19$ 条。其中具备完整节点即时查询 `runtime_calls`（含同一 Canonical Head 下的只读 `eth_call`）的记录数为 $n_{\text{rt}}=8$。

### 3.1 总体统计一览表

| 评估指标 | 测量数值 | 差值与对比说明 | 状态判定 |
| :--- | :---: | :--- | :---: |
| 总体记录数 $n$ | 19 | 基准总体 | 基准 |
| 前向捕获覆盖记录数 $n_{\text{cap}}$ | 15 | 缺失差值 $= 4$ ($19 - 15$) | 覆盖率 78.95% |
| 具备严格 `runtime_calls` 数 $n_{\text{rt}}$ | 8 | 缺失差值 $= 11$ ($19 - 8$) | 覆盖率 42.11% |
| Permit2 Nonce 已置位记录数 $n_{\text{used}}$ | 4 | 占 $n_{\text{rt}}$ 的 50.0% ($4/8$) | 已消耗或已撤单 |
| Permit2 Nonce 清零可用数 $n_{\text{clear}}$ | 4 | 占 $n_{\text{rt}}$ 的 50.0% ($4/8$) | 仅代表 Nonce 可用 |
| API 标记 OPEN 但链上已置位数 $n_{\text{api\_override}}$ | 4 | 差值 $= 0$（全部已置位订单在 API 均为 OPEN） | 链上状态强制覆写 |
| 链上 Fill 事件印证置位数 $n_{\text{corroborated}}$ | 4 | 与置位数差值 $= 0$ ($4 - 4$) | 历史事件确证已成交 |
| 置位但无 Fill 日志数（撤单候选） | 0 | 差值 $= 0$ | 当前批次无未确证置位 |
| Swapper 余额充裕数 $n_{\text{bal\_ok}}$ | 6 | 占 $n_{\text{rt}}$ 的 75.0% ($6/8$) | $\text{balance} \ge \text{input}$ |
| Swapper 余额不足数 $n_{\text{bal\_insufficient}}$ | 2 | 占 $n_{\text{rt}}$ 的 25.0% ($2/8$) | 资金不足否决 |
| Permit2 授权充足数 $n_{\text{allow\_ok}}$ | 8 | 占 $n_{\text{rt}}$ 的 100.0% ($8/8$) | 全部授权充足 |
| Permit2 授权不足数 $n_{\text{allow\_insufficient}}$ | 0 | 差值 $= 0$ | 授权无阻碍 |
| **最终基础门禁通过数 $n_{\text{prereq\_met}}$** | **4** | **通过率 50.0% ($4/8$, 差值 $= 4$)** | **前置通过** |

---

## 4. 详细样本个案穿透剖析

针对具备 `runtime_calls` 的核心样本展开逐字段穿透验证：

### 样本 1：Index 10 (`0x0814b9dd7d...`)
- **Swapper**：`0x5c180e81f7d3fe27bae4785356fb6d2b9a53465b`
- **Nonce**：`0x4683222849f7df12f637a2200913e1d4fd5b15b62cb6d5a7eaf4c7d5a28fb01`
  - $\text{wordPos} = \text{0x4683222849f7df12f637a2200913e1d4fd5b15b62cb6d5a7eaf4c7d5a28fb}$
  - $\text{bitPos} = 1$
  - `nonceBitmap` 链上返回值：`0x0000000000000000000000000000000000000000000000000000000000000000`
  - Bit 值：$(0 \gg 1) \& 1 = 0$（**清零可用**）。
- **输入代币**：`0x4beede2e87cc6ba3e995b01911d36269465e1e18`
- **输入需求数量**：$8156896061316082106880061$
- **链上余额**：$8156896061316082106880061$（差值 $= 0$，**充足**）
- **Permit2 授权**：$2^{256} - 1$（差值 $\approx 1.15 \times 10^{77}$，**充足**）
- **门禁裁决**：`PREREQUISITES_MET_CONDITIONAL_TAX_CALLBACK_UNKNOWN`。

### 样本 2：Index 11 (`0x6465bb715b...`)
- **Swapper**：`0xfc847231c6cebca90ad50605ef9738360ccfab29`
- **Nonce**：`0x484d2312e0cab2e222cdafa778476125d475975aea50578c927fa3ea199f5a08`
  - $\text{wordPos} = \text{0x484d2312e0cab2e222cdafa778476125d475975aea50578c927fa3ea199f5a}$
  - $\text{bitPos} = 8$
  - `nonceBitmap` 链上返回值：`0x00000000000000000000000000000000000000000000000000000000000001ff`
  - Bit 值：$(511 \gg 8) \& 1 = 1$（**已置位消耗**）。
- **API 缓存冲突**：API 返回状态为 `OPEN`，链上实际为 `ALREADY_USED_AT_HEAD`。
- **Fill 日志见证**：区块 83225291 捕获到 matching Fill 事件（Topic0: `0x78ad7ec...`，OrderHash: `0x6465bb7...`）。
- **门禁裁决**：`DISQUALIFIED_PREREQUISITE_FAILED`（否决原因：`NONCE_ALREADY_USED_AT_HEAD`）。

### 样本 3：Index 13 (`0xff8746167a...`)
- **Swapper**：`0xb172dc0084342ba6223db8bf974f792e97cebf08`
- **Nonce Bit 状态**：0（**清零可用**）。
- **输入需求数量**：$224976781290$
- **链上余额**：$228858663219$（差值 $= +3881881929$，**充足**）。
- **Permit2 授权**：$2^{256} - 1$（**充足**）。
- **门禁裁决**：`PREREQUISITES_MET_CONDITIONAL_TAX_CALLBACK_UNKNOWN`。

### 样本 4：Index 14 (`0xb74a5541f9...`)
- **Swapper**：`0xb172dc0084342ba6223db8bf974f792e97cebf08`
- **Nonce Bit 状态**：1（**已置位消耗**）。
- **输入需求数量**：$232740545148$
- **链上余额**：$228858663219$（差值 $= -3881881929$，**不足**）。
- **门禁裁决**：`DISQUALIFIED_PREREQUISITE_FAILED`（双重否决：Nonce 已置位且余额不足）。

### 样本 5：Index 15 (`0x4193ea8970...`)
- **Swapper**：`0xb475bc2bed71c15c1cddd94d954b27f3354ac223`
- **Nonce Bit 状态**：1（**已置位消耗**）。
- **Fill 日志见证**：邻近区块匹配到真实 Fill 交易。
- **门禁裁决**：`DISQUALIFIED_PREREQUISITE_FAILED`（否决原因：`NONCE_ALREADY_USED_AT_HEAD`）。

---

## 5. 判据退化（Metric Degeneracy）自检与排除

根据审查规范，对统计过程中的零分母及小样本容量进行主动退化自测：

1. **总样本数**：$n=19 \ge 2$，未发生退化。
2. **Runtime Calls 覆盖队列**：$n_{\text{rt}}=8 \ge 2$，满足基础统计门槛，未标定退化。
3. **退化指标排除记录**：
   - 本次数据集中所有涉及的比率指标分母均 $>0$。
   - 退化指标列表：`[]`（无退化指标混入总裁决）。

---

## 6. 核心逻辑边界与裁决规则总结

1. **Clear Bit 不等于可完全成交（Non-sufficiency Invariant）**：
   - 样本中 $n_{\text{clear}}=4$ 笔订单虽然 Nonce 未置位，但仅代表 Nonce 处于可用窗口。
   - 实际成交还取决于：代币税率（Tax）、动态滑点、底层 AMM 池流动性深度、Cosigner 签名有效性及外部 Reactor 回调执行开销。
2. **API Cached OPEN 绝不能覆写链上已置位 Nonce**：
   - 实测中出现 4 笔订单在 API 轮询缓存中状态为 `OPEN`，但链上 Permit2 NonceBitmap 已为 1。
   - 门禁引擎严格以只读 `eth_call` 链上状态为唯一真理，彻底推翻并覆写 API 缓存。
3. **已置位与成交证明的单向逻辑界限**：
   - 链上 Nonce 置位包含两种物理可能：① 订单已成功 Fill；② 发起者调用 `invalidateUnorderedNonces` 进行了链上撤单。
   - 因此，“Nonce 置位” $\implies$ 订单不可填；但反之不能仅凭“Nonce 置位”证明发生了实际 Fill，必须联合日志（Log）印证。

---

## 7. 产物交付清单

| 产物文件名 | 文件路径 | 描述 |
| :--- | :--- | :--- |
| `tools/chain_census/t009_uniswapx_nonce_gate.py` | 代码库本地 | Permit2 Nonce Gate 与余额/授权审计核心引擎 |
| `tests/test_t009_uniswapx_nonce_gate.py` | 代码库本地 | 包含边界、高位溢出、脏数据、状态覆写等 11 项全量测试 |
| `ops/tri3/T009_UNISWAPX_NONCE_GATE_CN.md` | 代码库本地 | 完整中文审计报告 |
| `nonce_gate_evaluation.json` | `OUT_DIR` | 19 笔订单全量结构化评估明细 |
| `verdicts_summary.json` | `OUT_DIR` | 动态装配的数值裁决摘要及退化指标报告 |
| `source_attestation.json` | `OUT_DIR` | Permit2 官方合约源码与部署字节码见证记录 |
| `worker_delivery.json` | `OUT_DIR` | 包含执行状态、时间戳及产物哈希的交付清单 |
