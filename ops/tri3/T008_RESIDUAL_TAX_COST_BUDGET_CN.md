# T008l 离线经济学残余 Spot 结合额外比例成本预算技术报告

## 1. 核心背景与第一性原理定义

本报告属于 T008 离线普查序列的 **T008l 经济学残余 Spot 结合额外比例成本预算（Residual Spot Combined Proportional Cost Break-even Budget）** 模块。本模块严格聚焦于竞争对手套利交易后区块末状态（`END_ARB_BLOCK`）的名义微积分级几何套利容限，与 T008e 粗粒度状态转移分类及 T008h 低频队列缓存门控具有完全独立的经济学与几何学边界。

### 1.1 纯几何乘法因子 $M$
在实际历史数据集中，提取 3117 笔同代币对候选状态（`T007_endstates.jsonl`），在 `end_arb_block` 阶段，两物理池（记为池 0 与池 1）经申报 AMM 费率扣减后的纯几何双向空间往返比率定义为：
$$f_{\text{fee}} = \frac{(10^6 - \text{fee}_0) \times (10^6 - \text{fee}_1)}{10^{12}}$$
$$\text{ratio}_{0 \to 1} = \frac{sq_1^2}{sq_0^2} \times f_{\text{fee}}$$
$$\text{ratio}_{1 \to 0} = \frac{sq_0^2}{sq_1^2} \times f_{\text{fee}}$$
$$M = \max(\text{ratio}_{0 \to 1}, \text{ratio}_{1 \to 0})$$
$$\text{margin} = M - 1$$

仅当 $M > 1$（即 $\text{margin} > 0$）时，两池之间在对手方交易后仍存在理论上的微积分名义正套利空间。

### 1.2 结合额外额外综合乘法损失上限 $L$
设往返交易过程除了申报 AMM 基础费率外，还承受综合额外比例损耗率 $L_{\text{loss}}$（涵盖转账税、L2/网关通道滑点、协议额外抽取等乘法成本）。则经额外损失折损后的实际往返乘法因子为 $M \times (1 - L_{\text{loss}})$。
欲维持净套利不亏损（break-even），必须满足：
$$M \times (1 - L_{\text{loss}}) \ge 1 \iff 1 - L_{\text{loss}} \ge \frac{1}{M} \iff L_{\text{loss}} \le 1 - \frac{1}{M}$$

因此，**最大额外结合乘法损失上限（Break-even Budget）** 定义为精确有理分数：
$$L = 1 - \frac{1}{M} = \frac{M - 1}{M} = \frac{\text{margin}}{M}$$

- 当实际综合额外损耗率 $L_{\text{loss}} < L$ 时，实际往返因子 $> 1$（处于盈利区）；
- 当实际综合额外损耗率 $L_{\text{loss}} = L$ 时，实际往返因子 $= 1$（处于临界平衡点）；
- 当实际综合额外损耗率 $L_{\text{loss}} > L$ 时，实际往返因子 $< 1$（净收益翻转为负，空间套利不可行）。

> [!IMPORTANT]
> **绝对认知边界**：$L$ 仅代表名义微积分价格比率上的容限极限（infinitesimal cost-tolerance geometry），**绝非**实际美元净利润（net USD profit），亦**不包含**有限订单簿深度折损、Gas 基础开销或执行器模拟可达性。

---

## 2. 候选状态审计与 $L$ 阈值分箱分布

### 2.1 状态守恒检验
对 3117 笔实际链上历史候选状态进行独立重构，结果如下：
- **总候选样本量**：3117
- **几何状态缺失（`END_ARB_STAGE_MISSING`）**：1000 笔（缺少 `end_arb_block` 下有效 uint160 `sqrtPriceX96`）
- **完成几何评估样本量**：2117 笔
  - **$M \le 1$（非正残余，`M_LE_1_NONPOSITIVE`）**：1419 笔
  - **$M > 1$（正残余，`M_GREATER_THAN_1`）**：**698 笔**（与预期 698 笔完全吻合，差值 $= 0$）
- **守恒校验判定**：`VERIFIED_EXPECTED_698: independently reconstructed 698 positive residual spot states matching expected 698 out of 3117 total actual states (difference=0).`

### 2.2 额外损失预算 $L$ 分箱统计
针对 698 笔名义正残余样本，按严格半开区间边界规则 $[a, b)$ 进行分箱，统计如下：

| 分箱键名 | 显式边界定义 | 样本量 $n$ | 占比 (%) | 退化标记（$n < 5$） | 退化原因 |
| :--- | :--- | :---: | :---: | :---: | :--- |
| `lt_1bps` | $0 \le L < 1\text{ bps}$ ($0 \le L < 0.0001$) | 434 | 62.18% | 否 (`False`) | 无 |
| `gte_1_lt_5bps` | $1\text{ bps} \le L < 5\text{ bps}$ ($0.0001 \le L < 0.0005$) | 156 | 22.35% | 否 (`False`) | 无 |
| `gte_5_lt_10bps` | $5\text{ bps} \le L < 10\text{ bps}$ ($0.0005 \le L < 0.0010$) | 33 | 4.73% | 否 (`False`) | 无 |
| `gte_10_lt_25bps` | $10\text{ bps} \le L < 25\text{ bps}$ ($0.0010 \le L < 0.0025$) | 36 | 5.16% | 否 (`False`) | 无 |
| `gte_25_lt_50bps` | $25\text{ bps} \le L < 50\text{ bps}$ ($0.0025 \le L < 0.0050$) | 28 | 4.01% | 否 (`False`) | 无 |
| `gte_50_lt_100bps` | $50\text{ bps} \le L < 100\text{ bps}$ ($0.0050 \le L < 0.0100$) | 7 | 1.00% | 否 (`False`) | 无 |
| `gte_100bps` | $L \ge 100\text{ bps}$ ($L \ge 0.0100$) | 4 | 0.57% | **是 (`DEGENERATE`)** | `sample_count_n_4_lt_5_insufficient_statistical_significance` |
| **合计** | - | **698** | **100.00%** | - | - |

### 2.3 判据计算与数值分析
- **极度脆弱集中度**：在 698 笔正残余样本中，共有 $434 + 156 = 590$ 笔（占比 **84.53%**）的额外损失容限 $L < 5\text{ bps}$。
- **高容限样本极度匮乏**：容限 $L \ge 100\text{ bps}$ 的候选仅有 4 笔（占比仅 0.57%），因 $n = 4 < 5$ 触犯样本量退化阈值，显式标记为 `DEGENERATE`，不具备宏观统计显著性。
- **经济学裁决文本**：`CONCENTRATED_SUB_5BPS: 590 out of 698 (84.53%) exhibit combined extra loss tolerance L < 5 bps (lt_1bps=434, gte_1_lt_5bps=156). Only 4 candidates exhibit L >= 100 bps.`

---

## 3. 9c 静态代币-接收者税缓存对比与谓词语义审计

### 3.1 9c 源码跨度与哈希追溯
本分析严格比对只读仓库 `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot`（Git Commit: `9c6884f0f1c923ffa84c197da8913b9856125939`）的真实实现：
1. **`rh_plan/src/plan.rs:302-337`**：
   - 转移税门控（`require_base_tax_clear = true`）**仅门控 `tokenBase`**；
   - 绝不门控 `tokenQuote`，更**不允许**盲目将交易两端的所有代币赤字任意相乘。
2. **`rh_plan/src/tax.rs:1-35`**：
   - 严格闭合分类：必须为有限数值，且 `nonzero |= number.abs() > 0.0`；负数赤字（返佣/盈余）亦判定为 `NONZERO`。
3. **`tools/rh_tax_probe_cache.py:230-245`**：
   - 缓存 Key 定义：`f"{token.lower()}|{recipient_kind}|{recipient_addr.lower()}"`。
4. **`tools/shadow/quote.py:305-335`**：
   - `lookup_cached_tax_status`：针对廉价池与高价池双腿分别查验 `tok_base` 的接收者类型（`V3_POOL` / `V2_PAIR` / `V4_POOLMANAGER`）。

### 3.2 静态税缓存字段有限性与严格类型审计（9c 源码对齐）
根据 9c `rh_plan/src/tax.rs:1-35` 与 `rh_plan/src/plan.rs:302-337` 的严格闭合实现，对静态税缓存记录实施高标准审计：
- **状态严格核验**：条目 `status` 必须精确等于 `KNOWN`；任何非 `KNOWN` 状态（包括探针原始返回的 `"OK"`、缺少 status、或 `"UNKNOWN"`）在门控阶段均 fail-closed 判定为 `UNKNOWN`（`classify_base_tax(Some("OK"), ...) -> Unknown`）。
- **规则版本**：`rule_version` 必须为整数 `1`，严格拒绝布尔类型（`bool True == 1` 语法伪装拦截）。
- **整数收发有限性**：`sent` 必须为有效正整数，`received` 为非负整数（属于离线审计核验，非执行器源级等价物）。
- **赤字数值真实性**：`deficit_bps` 必须为真实有限 JSON 数值，严禁字符串（包括 `"0"`、`"0.0"`）或布尔类型伪装。
- **重计算审计结果（Current Cache Audit Recompute）**：
  在本次重算中，由于 `tax_cache.json` 原始记录的 `status` 为 `"OK"`（而非 9c 执行器通过的 `"KNOWN"`），在 9c 闭合门控下：
  - `KNOWN_CLEAR`: 0 笔
  - `UNKNOWN`: 2117 笔（100% fail-closed 判定为 `UNKNOWN`）
  - `STALE`: 0 笔
  - `NONZERO`: 0 笔
  - **绝非线上门控准入审批（Not Live Gate Approval）**：当前离线缓存审计重算数值明确表明，事后静态缓存绝不能作为线上执行器放行依据；离线普查无 RPC（No RPC）。

### 3.3 工厂元数据与代币方向的认知边界
- **工厂元数据与源身份**：仅凭只读数据中的工厂地址（如标准 Uniswap V3 工厂 `0x1f7d75...`）无法在缺乏独立链上/加密证明（attestation）的情况下确立权威源身份。因此双标准工厂一律标记为 **`UNKNOWN_METADATA_ONLY`**（元数据仅供参考，源身份未独立证明），非标准工厂标记为 `SOURCE_IDENTITY_UNVERIFIED`。
- **代币方向映射属性**：依据 `plan_config.json` 的 quote token 映射属于研究阶段的**假设性输入选择（hypothetical research input choice）**，绝非历史执行器真实交易计划的证据，一律标记为 **`direction declared/current mapping/not actual historical Base`**，严禁推导为历史税导致残余的因果依据。

### 3.4 时间戳非同期性与因果否定（Non-contemporaneous Proof）
- **时间戳偏离**：`tax_cache.json` 中所记录的探测时间（`probed_at_utc`）集中于 `2026-10-07T18:11:00Z` 至 `2026-10-07T19:44:00Z` 之后。
- **历史区块差异**：历史候选状态区块（81763000 ~ 82364016）发生于探测之前数小时至数天不等。
- **因果结论否定**：静态税缓存时间戳**晚于**历史区块发生时间，属于事后探测快照，**绝非同期链上状态**。当前缓存中是否存在税赤字，**完全无法解释**历史交易发生时竞争对手为何留存正残余，亦**不能作为历史税导致价差的历史归因证据**。历史真实税率在历史区块高度始终为 `UNKNOWN`。
- **时效核验标准**：评估当前年龄（`evaluated_current_age_seconds`）必须基于运行时的真实 `now_utc`（或显式参数注入），严禁写死任何虚构的未来时间戳（如 `12:00:00Z`）；若评估基准时间为 `None`，则无法核验 TTL，系统严格返回 `UNKNOWN`，严禁判定为 `Clear`。

### 3.5 三维度概念严格解耦
本工具在数据结构中严格解耦以下三个独立概念，严禁混淆：
1. **税缓存 Key 存在性（Tax Key Existence）**：缓存字典中是否存在该代币与接收池的组合键。
2. **时间戳新鲜度（Timestamp Freshness）**：$0 \le \text{age} \le \text{TTL}$（未过期且非未来时间）。
3. **源码执行 Leg 可达性（Source Leg Reachability）**：池地址是否在观察列表/白名单中，且是否符合 2-leg adapter 的 venue 及 hooks 规范。

---

## 4. 描述性目标数据表

### 4.1 Top 10 最高损失容限 $L$ 候选状态
下表展示 698 笔名义正残余样本中，结合额外损失容限 $L$ 最高的 10 笔候选交易详情：

| 序号 | 交易哈希 (tx_hash) | 区块高度 | 池地址对 (pool0, pool1) | 代币对 (token0, token1) | AMM Margin (bps) | 额外损失容限 $L$ (bps) | 历史参与者数 (from) | 源码身份认证 | 静态税观测 (tokenBase) |
| :---: | :--- | :---: | :--- | :--- | :---: | :---: | :---: | :---: | :---: |
| 1 | `0x5bcc9dac97...` | 81788516 | `0xfee46384...`, `0x4e90fd96...` | `0x5fc5360d...`, `0xe8ffd7e2...` | 256.6491 | **250.2270** | 57 | `SOURCE_IDENTITY_UNVERIFIED` | `UNKNOWN` (`status_not_known_OK`) |
| 2 | `0xdba48f9594...` | 81800234 | `0x22013311...`, `0xf2590eba...` | `0x5fc5360d...`, `0xaa07a098...` | 130.9999 | **129.3060** | 8 | `SOURCE_IDENTITY_UNVERIFIED` | `UNKNOWN` (`status_not_known_OK`) |
| 3 | `0x25793f72a7...` | 82147100 | `0xf2590eba...`, `0x22013311...` | `0x5fc5360d...`, `0xaa07a098...` | 103.1726 | **102.1191** | 8 | `SOURCE_IDENTITY_UNVERIFIED` | `UNKNOWN` (`status_not_known_OK`) |
| 4 | `0xfbd00efcc6...` | 81809348 | `0xef9bf4e9...`, `0xae71c955...` | `0x0bd7d308...`, `0x4db7374b...` | 101.0101 | **100.0000** | 1 | `SOURCE_IDENTITY_UNVERIFIED` | `UNKNOWN` (`status_not_known_OK`) |
| 5 | `0x4fbfaf73f1...` | 82126818 | `0x22013311...`, `0xf2590eba...` | `0x5fc5360d...`, `0xaa07a098...` | 89.8492 | **89.0491** | 8 | `SOURCE_IDENTITY_UNVERIFIED` | `UNKNOWN` (`status_not_known_OK`) |
| 6 | `0x85d0ee03ce...` | 81914935 | `0x3986840e...`, `0xf896fd1e...` | `0x020bfc65...`, `0x5fc5360d...` | 78.6082 | **77.9951** | 6 | `SOURCE_IDENTITY_UNVERIFIED` | `UNKNOWN` (`status_not_known_OK`) |
| 7 | `0xbcc34e39c3...` | 81856201 | `0xfee46384...`, `0x4e90fd96...` | `0x5fc5360d...`, `0xe8ffd7e2...` | 70.7071 | **70.2107** | 57 | `SOURCE_IDENTITY_UNVERIFIED` | `UNKNOWN` (`status_not_known_OK`) |
| 8 | `0x686af5db43...` | 81891166 | `0x6ebabbba...`, `0xae41c3cd...` | `0x15d36b85...`, `0x5fc5360d...` | 57.7232 | **57.3919** | 7 | `SOURCE_IDENTITY_UNVERIFIED` | `UNKNOWN` (`status_not_known_OK`) |
| 9 | `0x4ecf183d2d...` | 81846024 | `0x08c61bce...`, `0x41e3f95e...` | `0x5fc5360d...`, `0x83a49b8f...` | 57.1049 | **56.7807** | 2 | `SOURCE_IDENTITY_UNVERIFIED` | `UNKNOWN` (`status_not_known_OK`) |
| 10 | `0x0bb14286ce...` | 82210707 | `0x41e3f95e...`, `0x08c61bce...` | `0x5fc5360d...`, `0x83a49b8f...` | 56.1918 | **55.8778** | 2 | `SOURCE_IDENTITY_UNVERIFIED` | `UNKNOWN` (`status_not_known_OK`) |

> [!NOTE]
> 序号 4 的交易 `0xfbd00efcc6...` 同时具备极高容限（$L = 100.0000\text{ bps}$）与极低历史参与者数（`from_cnt = 1`），属于典型的异质性孤立流动性池对。

### 4.2 10 个低参与度（Low-Observed-From, from_cnt = 1）候选状态
下表从 42 笔历史仅被单一调用者地址（`from_cnt = 1`）触发过的候选路由中，按哈希确定性提取 10 笔样本：

| 序号 | 交易哈希 (tx_hash) | 区块高度 | 池地址对 (pool0, pool1) | 代币对 (token0, token1) | AMM Margin (bps) | 额外损失容限 $L$ (bps) | 历史参与者数 | 源码身份认证 | 静态税观测 (tokenBase) |
| :---: | :--- | :---: | :--- | :--- | :---: | :---: | :---: | :---: | :---: |
| 1 | `0x006edf9a65...` | 81868082 | `0x9cafbcf1...`, `0xd835541f...` | `0x5fc5360d...`, `0x9fa1c590...` | 17.0631 | **17.0341** | 1 | `SOURCE_IDENTITY_UNVERIFIED` | `UNKNOWN` (`status_not_known_OK`) |
| 2 | `0x029f3dc371...` | 81944482 | `0xa7bb1a72...`, `0x3b337fa9...` | `0x117cc203...`, `0x5fc5360d...` | 0.0000 | **0.0000** | 1 | `SOURCE_IDENTITY_UNVERIFIED` | `UNKNOWN` (`status_not_known_OK`) |
| 3 | `0x0402b46ed1...` | 81763000 | `0x32cb90cb...`, `0xc9dc1787...` | `0x5fc5360d...`, `0xc9a981c2...` | 0.0000 | **0.0000** | 1 | `SOURCE_IDENTITY_UNVERIFIED` | `UNKNOWN` (`status_not_known_OK`) |
| 4 | `0x0614c3042c...` | 81961731 | `0x39a20078...`, `0x0e4008fe...` | `0x0bd7d308...`, `0x232cdfa9...` | 0.0039 | **0.0039** | 1 | `SOURCE_IDENTITY_UNVERIFIED` | `UNKNOWN` (`status_not_known_OK`) |
| 5 | `0x06aba363d2...` | 82107057 | `0xd42a4921...`, `0xa70fc68e...` | `0x020bfc65...`, `0x0bd7d308...` | 0.0000 | **0.0000** | 1 | **`UNKNOWN_METADATA_ONLY`** | `UNKNOWN` (`status_not_known_OK`) |
| 6 | `0x1353905303...` | 82364016 | `0xfeea77d0...`, `0x43a11bd4...` | `0x0bd7d308...`, `0x5fc5360d...` | 0.0004 | **0.0004** | 1 | `SOURCE_IDENTITY_UNVERIFIED` | `UNKNOWN` (missing key) |
| 7 | `0x16babebe47...` | 82073625 | `0x584eb2ba...`, `0x86d3e421...` | `0x0bd7d308...`, `0x5fc5360d...` | 0.2602 | **0.2602** | 1 | `SOURCE_IDENTITY_UNVERIFIED` | `UNKNOWN` (missing key) |
| 8 | `0x1deebc6088...` | 82167270 | `0x1cfe9702...`, `0xf2a0be91...` | `0x39dbed73...`, `0x5fc5360d...` | 2.9415 | **2.9407** | 1 | `SOURCE_IDENTITY_UNVERIFIED` | `UNKNOWN` (`status_not_known_OK`) |
| 9 | `0x1fb5faf965...` | 81944498 | `0x38453c07...`, `0x3b337fa9...` | `0x117cc203...`, `0x5fc5360d...` | 1.1779 | **1.1777** | 1 | `SOURCE_IDENTITY_UNVERIFIED` | `UNKNOWN` (`status_not_known_OK`) |
| 10 | `0x28184ea74c...` | 81944126 | `0xfe276bd2...`, `0x60b3e648...` | `0x440e336e...`, `0x5fc5360d...` | 0.0014 | **0.0014** | 1 | `SOURCE_IDENTITY_UNVERIFIED` | `UNKNOWN` (missing key) |

---

## 5. 合成情景推演与核心局限性声明

### 5.1 合成额外损耗情景纯几何翻转验证
为验证 $L$ 作为严格分界线的数学有效性，对样本 1（$M = 1.0256649$, $L = 250.2270\text{ bps} \approx 0.0250227$）进行合成损耗注入测试：
1. **情景 A（低于上限损耗）：$L_{\text{loss}} = 200\text{ bps} = 0.0200$**
   $$\text{Roundtrip Multiplier} = M \times (1 - L_{\text{loss}}) = 1.0256649 \times (1 - 0.02) = 1.0051516 > 1.0$$
   折算净几何收益：$+51.52\text{ bps}$，几何套利可行。
2. **情景 B（等于上限临界损耗）：$L_{\text{loss}} = L = 250.2270\text{ bps}$**
   $$\text{Roundtrip Multiplier} = M \times (1 - L) = M \times \frac{1}{M} \equiv 1.0000000$$
   净几何收益：$0.00\text{ bps}$，严格盈亏平衡点。
3. **情景 C（高于上限损耗）：$L_{\text{loss}} = 300\text{ bps} = 0.0300$**
   $$\text{Roundtrip Multiplier} = M \times (1 - L_{\text{loss}}) = 1.0256649 \times (1 - 0.03) = 0.9948950 < 1.0$$
   折算净几何收益：$-51.05\text{ bps}$，几何套利彻底逆转为亏损。

### 5.2 核心局限性显式声明
1. **禁止将名义价差等同于可实现美元收益**：
   纯 AMM Spot 价格比率基于无穷小交易量假设（infinitesimal spot price）。在真实链上执行中，有限流动性引起的滑点往往在数千美元规模下便迅速侵蚀超过 5~20 bps 的空间。未配合链上实际深度（Tick Bitmap/Liquidity）进行 sizing 模拟前，**留存残余美元收益（Remaining USD/h）完全未知（UNKNOWN）**。
2. **禁止将对手方捕获收益视作留存套利空间**：
   `T005_basis.jsonl` 中记录的 `net_usd` 属于对手方在历史区块中**已经成功收割并带走**的净利润，绝非留给我方后续收割的市场敞口。
3. **禁止将静态税缓存作因果历史归因**：
   `tax_cache.json` 的探测时间戳显著晚于历史区块高度。静态缓存命中仅代表“未来准备时风险排查信号”（future preparation risk flag），绝不可作为“历史价差未被填平是因为存在转账税”的因果证明。
4. **探针机制固有局限性**：
   离线探针是以固定金额（例如 $10^{18}$ wei）向池合约发起的 `eth_call` 模拟，不能代表大额交易时的动态阶梯税率；且池接收者（pool as recipient）与钱包接收者（wallet as recipient）在部分代币合约中存在白名单差异，探针无法全面消除合约级定向豁免/收税风险。

---

## 6. 自动化测试与工件交付清单

### 6.1 自动化测试覆盖
单元与变异测试套件 `test_t008_residual_tax_cost_budget.py` 共包含 10 项测试用例，执行结果如下：
```
Ran 10 tests in 0.001s
OK
```
测试完整涵盖：
- `test_pair_orientation_and_mismatch`：同向通过、反向拒绝与不匹配拦截。
- `test_strict_uint160_parsing_and_boundaries`：uint160 溢出、零值、float 及 bool 拦截。
- `test_strict_fee_parsing_and_ppm_bounds`：ppm 范围、fee >= 1e6、负数、float 及 bool 拦截。
- `test_strict_parse_bool`：严格布尔解析，防范 `bool('false')` 陷阱。
- `test_exact_geometry_M_and_cost_budget_L_math`：纯数学有理数公式、盈亏平衡与情景翻转。
- `test_cost_budget_bin_boundaries_exact`：分箱严格半开区间边界归属（1bps、5bps、100bps 等）。
- `test_base_quote_token_resolution`：tokenBase 映射解析及缺失 UNKNOWN。
- `test_static_tax_entry_auditing_and_ttl`：静态税缓存条目有限整数校验、未来时间戳、过期时间及 eval_utc=None 拦截。
- `test_source_identity_resolution`：工厂与 venue 身份认证。
- `test_degenerate_flagging_when_n_less_than_5`：样本量 $n < 5$ 时的 DEGENERATE 标记。

### 6.2 交付工件清单
所有工件均已输出至目标目录 `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T008_offline_residualtaxbudget`：
1. **`worker_delivery.json`**：声明交付元数据、9c 源码跨度、分箱汇总与动态判据。
2. **`input_sha256_manifest.json`**：所有只读输入文件的 SHA256 校验和清单。
3. **`t008_residual_tax_budget_summary.json`**：包含守恒审计、分箱统计、Top 10 最高 $L$ 与 10 个 Low Observed From 的结构化摘要。
4. **`T008_residual_tax_budget_candidates.json`**：698 笔正残余候选状态逐行计算明细。
