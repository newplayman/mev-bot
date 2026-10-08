# T009 UniswapX Fill 账本与离线对账审计报告

## 1. 任务背景与第一性原理对账架构

本审计任务针对 **Robinhood Chain (chainId 4663, 0x1237)** 上部署的 UniswapX 协议进行双路流离线核对与账本构建：
1. **公开 API 轮询流 (`orders_poll.jsonl`)**：监控 Uniswap 开放订单流，提取订单哈希、Swapper、衰减起点、独占 Filler 等状态；
2. **链上事件原始切片 (`raw_slices.jsonl`)**：从指定 Reactor 合约地址拉取 `eth_getLogs` 事件切片。

### 1.1 核心审计与对账原则
- **事实为本，结论随判据翻转**：禁止预先写死结论，所有核验语句均由数值判据动态拼装。结论为负（如采样时间未达标）是预期且客观的真实反映，绝不粉饰。
- **禁止形容词替代计算**：任何对比必须紧跟数值、基准值与差值（`value`, `base`, `diff = value - base`）。无法换算之处明确标注「无法折算，原因是 X」。
- **判据退化自检与排除**：分母接近 0 或样本数不足时显式标注 `DEGENERATE`，并排除于总裁决之外。
- **禁止从 API 消失推断成交**：订单从公开 API 缓存中移出不等于链上已成交，成交判定必须以链上 Reactor 的 `Fill` 事件日志为唯一准绳。
- **总体独立划分**：划分「API 观测订单总体 (Population A)」与「未被 API 观测到的链上成交总体 (Population B)」两个独立分布。

---

## 2. 链部署事实与 Fill 事件 Schema 确证

### 2.1 Robinhood 链部署事实（非源码猜测）
基于 `primary_chain_deployment_probe.json` 中真实 RPC 探测的字节码结果：
- **Chain ID**: `4663` (`0x1237`)
- **V3DutchOrderReactor 地址**: `0x000000007a1c8e570011eedf86a2a35593013cba`
  - 运行时字节码状态: `PRESENT`
  - 字节码长度: `17206` 字节
  - 字节码 SHA256: `9bbd7fe6596467d7257f037da8652dfb794eb868bedcc77522ddb01f8705404b`
- **OrderQuoter 地址**: `0x00000000a3db63df9078cbf3df88b4cadd5a7f58` (PRESENT, 3709 字节)
- **Permit2 地址**: `0x000000000022d473030f116ddee9f6b43ac78ba3` (PRESENT)

### 2.2 Fill 事件定义与 Topic 解析
依据官方 `BaseReactor.sol`：
```solidity
event Fill(bytes32 indexed orderHash, address indexed filler, address indexed swapper, uint256 nonce);
```
- **Topic 0**: `0x78ad7ec0e9f89e74012afa58738b6b661c024cb0fd185ee2f616c0a28924bd66`
  - 验证: `keccak256("Fill(bytes32,address,address,uint256)") == 0x78ad7ec0e9f89e74012afa58738b6b661c024cb0fd185ee2f616c0a28924bd66`（差值: 0 字节不匹配）
- **Topic 1 (indexed bytes32 orderHash)**: 订单唯一哈希，长度严格 66 字符十六进制。
- **Topic 2 (indexed address filler)**: 履约者地址。高 12 字节必须全为 0（脏填充检查），低 20 字节规范化为以太坊地址。
- **Topic 3 (indexed address swapper)**: 交易发起人地址。高 12 字节必须全为 0。
- **Data (uint256 nonce)**: 订单 Nonce，解析自 32 字节十六进制数据。

---

## 3. 覆盖度、游标与采样质量数值审计

### 3.1 采样时长与 2 小时门槛判据
- **要求时长**: 7200.0 秒 (2.0 小时)
- **当前实测 API 采样时长**: 1406.3 秒
- **数值差值**: 1406.3s - 7200.0s = **-5793.7s**
- **判据变量**: `ge_2h = False`
- **判据裁决**: **未达标**（实测 1406.3s，要求 7200.0s，差值 -5793.7s）。符合客观事实，不予粉饰。

### 3.2 轮询连续性与网络质量
- **API 轮询总轮数**: 1342
- **HTTP 200 成功轮数**: 1342 (成功率: 100.0%)
- **HTTP 异常轮数**: 0 (0.0%)
- **轮询间距最大值**: 1.185 秒
- **超间距 (>5.0s) 异常轮数**: 0
- **API 缓存 50 上限截断 (Cache Cap 50)**: 0 轮命中（最大单轮订单数不超过 50，无截断丢失风险）。

### 3.3 链上事件切片覆盖度
- **切片记录总数**: 99 个
- **切片区间连续性**: 连续（`continuous = True`，断档数: 0）
- **区块区间**: 区块 `83185271` 至 `83195279`
- **空洞块段落 (Missing segments)**: 0 个（注：若存在缺失段，判据严格禁止假设缺失段内事件为 0）。

---

## 4. 离线对账总体划分与账本细节

### 4.1 总体 A：API 观测订单 (Population A, N = 18)
在 API 轮询流中捕获的 18 笔订单生命周期对账结果如下：
- **总观测订单数**: 18
- **成功匹配链上 Fill 笔数**: 17
  - **独占窗口期内 Fill (`block <= decayStartBlock`)**: 15 笔
  - **非独占衰减期 Fill (`block > decayStartBlock`)**: 2 笔
  - **首次观测前已 Fill (`Fill before first-seen`)**: 0 笔
- **当前仍活跃处于 Open 状态订单**: 0 笔
- **从 API 消失但链上无 Fill 订单**: 1 笔
  - **说明**: 该订单因超时或用户取消从 API 缓存移除，链上无对应 Fill 事件。系统严格执行第一性原则，**不可判定为已成交**。

### 4.2 总体 B：未被 API 观测到的链上成交 (Population B, N = 3)
在链上原始切片中发现 3 笔有效 `Fill` 事件，其 `orderHash` 完全未在 API 轮询流中出现：
1. `0x0960fa8de8a5ae273c736b2d25c3b07eb5c62a7bd0562013433d30eac3df4b65` (Block: 83185483, Filler: `0x40132e775e14ef3a946fa5624468715456fa0be4`)
2. `0x98d102a0cc43077c4e2bc547d7474ad5a201a1c624877406da8c0077747663b2` (Block: 83185657, Filler: `0xc0b6f994c0f0462e2599afc8cd01dcae2625b0df`)
3. `0xc87e800633347b954f0062f75de79e395a6004b755c8a4f70a41a08376999b28` (Block: 83187167, Filler: `0xe0763177d7e80e290fc4fea055fae11f5024f687`)

> **[重要说明]** Filler 的公开地址仅代表链上交易的发送执行身份，不构成对其背后实体集群控制权的证明。系统不进行未经链下证明的实体合并推测。

---

## 5. 判据退化（DEGENERATE）自检与排除

根据第一性原则自检指标退化状态：
- `api_coverage_degenerate`: **False**（总轮数 1342 > 0，订单数 18 > 0）
- `fill_rate_degenerate`: **False**（总体 A 分母 18 > 0）
- `exclusive_split_degenerate`: **False**（匹配成交数 17 > 0）

所有核心判据分母健康，无退化指标混入总裁决。

---

## 6. 动态汇总裁决与冻结前缀存证

### 6.1 动态裁决语句拼装结果
- **采样时间裁决**: `2小时连续采集要求: 未达标 (实测 1406.3s, 要求 7200.0s, 差值 -5793.7s)`
- **缓存截断裁决**: `API缓存50截断: 未发生截断 (命上限轮数 0/1342)`
- **合约部署裁决**: `Robinhood链4663 Reactor部署状态: 存在且已验证 (代码长度 17206 字节, 地址 0x000000007a1c8e570011eedf86a2a35593013cba)`
- **消失订单裁决**: `API消失订单判定: 共有 1 笔订单从API缓存消失但链上无Fill，严格遵循第一性原则，不可推断为已成交`
- **总裁决**: `综合核准裁决: 尚未满足完全生产闭环条件 (此为正常客观事实，不予粉饰)`

### 6.2 冻结前缀存证文件 (`frozen_prefix_manifest.json`)
因数据采集流仍处于实时推进中，已锁定当前对账点生成冻结前缀清单：
- **存证标签**: `T009_uniswapxfillledger`
- **轮询日志行数**: 1342 行
- **原始切片行数**: 99 行
- **产出路径**: `ops/t2/census/T009_uniswapxfillledger/`
