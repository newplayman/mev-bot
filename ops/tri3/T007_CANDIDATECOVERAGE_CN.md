# T007j 真实候选池覆盖与原源码适配核验报告

## 1. 事实基准与证据链输入 (Input Evidence)

本报告由离线确定性分析工具 `tools/chain_census/t007_candidatecoverage.py` 计算生成，严格基于只读公开证据源与 9c6884f0 原源码。
结论为负是可接受、甚至预期的结果，绝不粉饰。任何定性描述均紧跟确切数值与差值，退化判据显式标 DEGENERATE。

| 证据源文件 / 输入项 | 状态 | SHA-256 校验和 | 规模 / 记录数 |
| :--- | :--- | :--- | :--- |
| `shadow_candidates.jsonl` | **PRESENT** | `316379962b2872addc2af47a2d9dfeaf3cb0cf29f6bd56e195ae34dac1e2e9e8` | 见正文 |
| `fillsim.jsonl` | **PRESENT** | `07c92404a40d1b0deb5324890a4d44966f9048149e96409d11757f20514e4cd6` | 见正文 |
| `baseline_watchlist.json` | **PRESENT** | `83d328569691e28a01cb691333fb8534e8fcb17a939bf344cd2850e8e8125ea3` | 见正文 |
| `pool_whitelist.json` | **PRESENT** | `73ac9f5ce3550e8bd3a6d0a7b65bd99bdb037211dd53d99298c35c59db9d0308` | 见正文 |
| `tri3_focus_watchlist.json` | **PRESENT** | `cba2118253b05847ef45f3f32a022f307cd54ddf5a9c0dd33a4dee0674ce886f` | 见正文 |
| `extended_watchlist.json` | **PRESENT** | `0c467af3dfb756fd23e5faec2bc82938482d14f7d78ff9345342ea6a7b5d98da` | 见正文 |
| `wide_watchlist.json` | **PRESENT** | `3a24e4f22694dead3bb11f89e0bd52d27262a53e793665029bf3b60630fa090b` | 见正文 |
| `node_source_9c.tar.gz` | **PRESENT** | `317204f09200feb75b75acbe85fde0e2afe65b91be5994e265928d979e728cb3` | 见正文 |
| `T051_engine_source.tar.gz` | **MISSING** | `MISSING` | 见正文 |

> **缺失输入说明**：`T051_engine_source.tar.gz` 经实际路径检索不存在（MISSING）。依据指令要求，不凭空编造亦不轮询等待，核验基于已归档真实 9c 源码包 `node-source-9c6884f0f1c923ffa84c197da8913b9856125939.tar.gz` 执行。

## 2. 真实 T018 Block-Final 候选池清单交集与协议分布

- **总候选事件数 (candidate_seen)**：20
- **独立去重候选物理池数**：18（42字符 20B 池：10，66字符 32B V4 池：8）
- **基线白名单交集**：18/18（比例：`1.0000`，差值：`0`）
- **基线监控池交集**：18/18（比例：`1.0000`，缺基线元数据：`0`）
- **T031 焦点池交集**：14/18（比例：`0.7778`，缺焦点元数据池：`4`）
- **9c6884f0 原源码适配支持池数**：11/18（比例：`0.6111`）

### 协议与工厂 (Venue Distribution)

| 协议 / 工厂类别 | 池数量 | 9c 标准适配器支持状态 | 判定依据 |
| :--- | :--- | :--- | :--- |
| `uniswap_v4` | 8 | **SUPPORTED** | `STANDARD_ADAPTER_SUPPORTED` |
| `uniswap_v3` | 3 | **SUPPORTED** | `STANDARD_ADAPTER_SUPPORTED` |
| `other_v3_factory_0x5481864d` | 2 | UNSUPPORTED | `UNSUPPORTED_NON_STANDARD_VENUE:other_v3_factory_0x5481864d` |
| `other_v3_factory_0xaa5865dc` | 2 | UNSUPPORTED | `UNSUPPORTED_NON_STANDARD_VENUE:other_v3_factory_0xaa5865dc` |
| `other_v2_factory_0x8bceaa40` | 1 | UNSUPPORTED | `UNSUPPORTED_NON_STANDARD_VENUE:other_v2_factory_0x8bceaa40` |
| `other_v3_factory_0xe51960f1` | 1 | UNSUPPORTED | `UNSUPPORTED_NON_STANDARD_VENUE:other_v3_factory_0xe51960f1` |
| `ramses_v3` | 1 | UNSUPPORTED | `UNSUPPORTED_NON_STANDARD_VENUE:ramses_v3` |

## 3. 订单维度与模拟成交覆盖 (Order & Simulation Coverage)

- **分析候选订单总量**：20
- **双 Leg 均支持标准 Adapter 订单数**：2/20（比例：`0.1000`）
- **至少单 Leg 支持标准 Adapter 订单数**：15/20（比例：`0.7500`）
- **双 Leg 均不支持订单数**：5/20（比例：`0.2500`）
- **模拟执行成交订单数 (ArbExecuted)**：7/20（比例：`0.3500`）
- **成交订单中双 Leg 均支持标准 Adapter 数**：**0/7**（比例：`0.0000`，差值：`-7`）

> [!IMPORTANT]
> **原源码核验负向结论**：在 7 笔模拟成交成功的候选订单中，标准 Adapter 双向支持数为 **0**（0/7）。
> 原因是 7 笔订单均涉及非标准 V3 工厂（`other_v3_factory_0xaa5865dc` 或 `other_v3_factory_0x5481864d`），在 9c6884f0 原源码 `rh_engine/src/order_adapter.rs:285` 会直接返回 `None` 导致订单拦截，无法进入发送链路。结论为负是真实事实，不予粉饰。

## 4. 78 扩展与白名单外 285 标准池拓扑边数增量 (Graph Edge Expansion)

基于代币对两两配对图（Pool-to-Pool Edges）与代币多重图（Token Multigraph）计算增量：

| 扩展集合 | 池增量 | 新增 Pool-to-Pool 边数 | 新增代币对 (Token Pairs) | 多重图边数 | 扩充后代币对总数 |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **78 扩展池** (vs Baseline) | 78 | **+222** | +59 | +78 | 818 |
| **285 标准池** (vs Baseline) | 285 | **+1271** | +126 | +285 | 885 |
| **285 标准池** (vs Base+78) | 285 | **+1293** | +117 | +285 | 935 |

> [!NOTE]
> **图连接与经济价值不可折算声明**：无法折算为实际报价或$/h，原因是图连接与静态支持仅代表静态路由与合约调用格式可行性，未包含链上瞬时储备量深度、实际滑点损耗、优先费竞价博弈以及链上状态回放时的瞬时交易排队延迟。

## 5. Top 实际候选池与被拒原因原始计数 (Top Pools & Raw Rejection Counts)

### Top 实际候选池排行

| 排名 | 物理池地址 / PoolKey | 出现总次数 | 作为 Cheap 池 | 作为 Expensive 池 | 模拟成交次数 | 协议 Venue | Adapter 支持 |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| 1 | `0x8132252bd65e7c03f7b57739e1db1c58d6ee792f` | 5 | 0 | 5 | 3 | `other_v3_factory_0xaa5865dc` | UNSUPPORTED |
| 2 | `0xbf3bb81de6285b8310a028d1c2cd38f9419d54c1` | 5 | 5 | 0 | 0 | `other_v2_factory_0x8bceaa40` | UNSUPPORTED |
| 3 | `0xf6831aaf374b353757f0de6b3dd2a74697671c69` | 5 | 0 | 5 | 0 | `other_v3_factory_0xe51960f1` | UNSUPPORTED |
| 4 | `0x08c61bce766fd0d83145a71e14c282c592f3ab4b` | 4 | 0 | 4 | 2 | `other_v3_factory_0x5481864d` | UNSUPPORTED |
| 5 | `0x4e3c581d3043cfc06bfd425011cc3f590f2db319cd9f2103927f5a978194914d` | 4 | 4 | 0 | 2 | `uniswap_v4` | SUPPORTED |
| 6 | `0x24107d152f14a76d292123265ae3f3c71f863fc2f4ef7ba49d64e78d28ea379e` | 3 | 3 | 0 | 3 | `uniswap_v4` | SUPPORTED |
| 7 | `0x008d840b94c02cd33de9346fff07e2d810789791` | 2 | 2 | 0 | 1 | `other_v3_factory_0x5481864d` | UNSUPPORTED |
| 8 | `0x93cc54eb4e1928e841cb8b2e488bd82e8d97d56e0aab16cf078ef71c576dcded` | 2 | 0 | 2 | 1 | `uniswap_v4` | SUPPORTED |
| 9 | `0x0e40080f39c897b93a60eadfd2b45ffb3e143b39` | 1 | 1 | 0 | 1 | `other_v3_factory_0xaa5865dc` | UNSUPPORTED |
| 10 | `0x39a200271525e9641e799127bdab299daef21953` | 1 | 0 | 1 | 1 | `uniswap_v3` | SUPPORTED |
| 11 | `0x2180843805e49f2ad9ec44a88229e3b37ad825ca537cc3bdcae20485cada59e4` | 1 | 1 | 0 | 0 | `uniswap_v4` | SUPPORTED |
| 12 | `0x52e65b17fb6e5ba00ed806f37afcd2daa50271ca` | 1 | 0 | 1 | 0 | `uniswap_v3` | SUPPORTED |
| 13 | `0x84bd4e2d8be11aeb0afc1195b38f587b61e90068548f1063fdbe448fb8cad0b6` | 1 | 1 | 0 | 0 | `uniswap_v4` | SUPPORTED |
| 14 | `0x8dae3fd4176dc44ff6d85b90b5e532a5423d632f935ac0005d29daf70adfd447` | 1 | 1 | 0 | 0 | `uniswap_v4` | SUPPORTED |
| 15 | `0x9615c6678b519376b6603f33925985288590a9e99fa99e50255651aff6c378ac` | 1 | 0 | 1 | 0 | `uniswap_v4` | SUPPORTED |
| 16 | `0xe2c12a7379706a291cadaaec1d22458be2f7239d` | 1 | 1 | 0 | 0 | `uniswap_v3` | SUPPORTED |
| 17 | `0xefcec38281d4cccaf9c9d7da02aff071d3b94d54fa50bb14b8e6b8e74529a16b` | 1 | 1 | 0 | 0 | `uniswap_v4` | SUPPORTED |
| 18 | `0xfae65eaa11943f45e83d5b45dc7a7c801c51bfb0` | 1 | 0 | 1 | 0 | `ramses_v3` | UNSUPPORTED |

### 原始拦截与拒绝原因计数 (Raw Counts)

1. **网关判定拒绝 (Gate Result)**：
   - `GovernorNotOk`: **19** 次
   - 未到达网关（预计划终止，`UNKNOWN_PREPLAN_TERMINAL`，seq=17）：**1** 次

2. **离线模拟判定 (Fillsim 40次模拟，20候选 × 2目标区块)**：
   - `ArbSkipped`: **24** 次
   - `ArbExecuted`: **14** 次
   - `UNKNOWN_PREPLAN_TERMINAL`: **2** 次

3. **模拟跳过护栏分布 (ArbSkipped Guard Indices)**：
   - `guard_index=0`: **14** 次
   - `guard_index=1`: **4** 次
   - `guard_index=2`: **6** 次

## 6. 判据变量总判与退化报告 (Dynamic Verdicts & Degeneracy Guard)

- **白名单匹配判定**：`VERIFIED_FULL_WHITELIST_COVERAGE(ratio=1.0000, delta=0)`
- **焦点元数据覆盖判定**：`PARTIAL_FOCUS_COVERAGE(ratio=0.7778, covered=14/18, delta=-4)`
- **原源码适配可执行判定**：`NEGATIVE_FINDING_ZERO_EXECUTABLE_UNDER_STRICT_SOURCE_ADAPTER(ratio=0.0000, executable=0/7, delta=-7)`
- **退化排除项**：无退化项（所有分母 n 均有效）

