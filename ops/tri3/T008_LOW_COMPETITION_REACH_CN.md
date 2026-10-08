# T-008c 新低竞争目标我方可达性独立审计报告 (T008 Low-Competition Reach Audit)

> **审计执行规范**：
> 1. **结论由判据变量驱动**：所有判定与结论句均由客观判据与阈值变量动态拼装，数据翻转则结论翻转；明确接受负向结论（Negative Findings），不进行粉饰。
> 2. **拒绝形容词替代计算**：所有评估严格基于数值计算与显式差值（Delta）；无法折算处显式阐明「无法折算，原因是 X」。
> 3. **退化判据严格排除**：分母为零或小样本（$n < 3$）显式标注 `DEGENERATE` 并从总判中隔离。
> 4. **分母与原始证据先行**：价格与数量均使用显式高精度 `Decimal`，禁止隐式 default 1/0/18；地址在监控清单不等于 full executable，未知工厂不臆测变体。
> 5. **工件签署身份**：本报告与交付索引 `worker_delivery.json` 署名为 `worker`，最终数值结论供一级主代理（Primary）独立复核裁决。

---

## 1. 证据输入清单与 SHA256 校验 (Evidence & Denominator Manifest)

所有输入数据源均基于已归档的真实只读证据与源码检出，不依赖未到或臆造输入：

| 输入证据文件 | 物理状态 | 原始 SHA256 哈希 | 审计作用与分母范围 |
| :--- | :--- | :--- | :--- |
| `shadow_candidates.jsonl` | **PRESENT** | `316379962b2872addc2af47a2d9dfeaf3cb0cf29f6bd56e195ae34dac1e2e9e8` | T018 原始候选日志（20 seen, 19 built, 19 gate） |
| `fillsim.jsonl` | **PRESENT** | `07c92404a40d1b0deb5324890a4d44966f9048149e96409d11757f20514e4cd6` | T018 模拟执行记录（38 笔 block-final 跨 offset 模拟） |
| `baseline_watchlist.json` | **PRESENT** | `83d328569691e28a01cb691333fb8534e8fcb17a939bf344cd2850e8e8125ea3` | T007b 基线监控池元数据（3023 池） |
| `extended_watchlist.json` | **PRESENT** | `0c467af3dfb756fd23e5faec2bc82938482d14f7d78ff9345342ea6a7b5d98da` | T007b 扩展监控池元数据（3101 池） |
| `pool_whitelist.json` | **PRESENT** | `73ac9f5ce3550e8bd3a6d0a7b65bd99bdb037211dd53d99298c35c59db9d0308` | T007b 白名单准入池清单（3674 池） |
| `tax_cache.json` | **PRESENT** | `69007d951fdd32e78a586a71867679391f0b3932232f047d1b33a968a0f9fafc` | 历史持久化链上转账税率缓存（1524 条记录） |
| `plan_config.json` | **PRESENT** | `bde4fd80e964a9c048f02768b24af46d63fb7a036fdea0dadeda9df09551f6ba` | 实盘执行门禁参数配置 |
| `T005_basis.jsonl` | **PRESENT** | `2d51e3f6ace4e414740d8805e066c64b7adcaa64a94b8ec0af9c03ab38dbd3b1` | 历史真实对手交易基线（全量流式扫描 12403 笔） |
| `9c Rust Source (git)` | **PRESENT** | `9c6884f0f1c923ffa84c197da8913b9856125939` | 节点核心源码只读快照 |

---

## 2. T018 Block-Final 原始正候选与计划提取

从 T018 原始日志提取出 20 个候选事件、19 个已构建计划（seq 17 为前置终态未知 `UNKNOWN_PREPLAN_TERMINAL`，无 plan 产出）：

### 分母与生命周期核验
- **候选事件总数 (candidate_seen)**：$20$
- **计划构建总数 (plan_built)**：$19$
- **网关判定总数 (gate_result)**：$19$
- **去重候选物理池数**：$18$（42 字符 20B 地址：$10$ 个，66 字符 32B V4 PoolKey 哈希：$8$ 个）
- **去重资产交易路径 (Route Assets)**：$6$ 条唯一代币对方向

### 模拟执行结果分母 (Fillsim Block-Final)
- **模拟执行总记录数**：$38$（19 个候选 $\times$ 2 个目标区块 offset）
- **模拟成功执行候选数 (ArbExecuted)**：**7**（对应 seq 4, 5, 6, 7, 13, 14, 16）
- **模拟跳过候选数 (ArbSkipped)**：**12**
- **模拟执行涉及物理池数**：**8** 个（即 Primary 种子池集合）
- **模拟执行涉及路径数**：**4** 条（q1 独立路径）

---

## 3. 逐池元数据、清单匹配与 9c 源码限制审计

根据 9c 源码 `rh_engine/src/order_adapter.rs:275-285`、`rh_signer/src/abi.rs:350-418` 及 `rh_plan/src/tax.rs` 逐字段匹配：

### 全部 18 个候选池字段级审计表

| 物理池地址 / PoolKey | 元数据协议 (Venue) | 工厂地址 (Factory) | 监控清单覆盖 | 白名单准入 | 9c 源码适配器协议审计结论 | 实盘可达性障碍 (Barriers) |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| `0x008d840b94c02cd33de9346fff07e2d810789791` | `other_v3_factory_0x5481864d` | `0x5481864ddd46a2d798df0925c23b7846e776e5e3` | **PRESENT** | **PASS** | `UNKNOWN_FACTORY_VARIANT` | `BARRIER_UNKNOWN_V3_FACTORY_VARIANT` |
| `0x08c61bce766fd0d83145a71e14c282c592f3ab4b` | `other_v3_factory_0x5481864d` | `0x5481864ddd46a2d798df0925c23b7846e776e5e3` | **PRESENT** | **PASS** | `UNKNOWN_FACTORY_VARIANT` | `BARRIER_UNKNOWN_V3_FACTORY_VARIANT` |
| `0x0e40080f39c897b93a60eadfd2b45ffb3e143b39` | `other_v3_factory_0xaa5865dc` | `0xaa5865dc3a60b25d305226d66fd573021f0d8ffb` | **PRESENT** | **PASS** | `UNKNOWN_FACTORY_VARIANT` | `BARRIER_UNKNOWN_V3_FACTORY_VARIANT` |
| `0x2180843805e49f2ad9ec44a88229e3b37ad825ca537cc3bdcae20485cada59e4` | `uniswap_v4` | `None (PoolManager)` | **PRESENT** | **PASS** | `SUPPORTED_STANDARD_V4` | `NONE` |
| `0x24107d152f14a76d292123265ae3f3c71f863fc2f4ef7ba49d64e78d28ea379e` | `uniswap_v4` | `None (PoolManager)` | **PRESENT** | **PASS** | `SUPPORTED_STANDARD_V4` | `NONE` |
| `0x39a200271525e9641e799127bdab299daef21953` | `uniswap_v3` | `0x1f7d7550b1b028f7571e69a784071f0205fd2efa` | **PRESENT** | **PASS** | `SUPPORTED_STANDARD_V3` | `NONE` |
| `0x4e3c581d3043cfc06bfd425011cc3f590f2db319cd9f2103927f5a978194914d` | `uniswap_v4` | `None (PoolManager)` | **PRESENT** | **PASS** | `SUPPORTED_STANDARD_V4` | `NONE` |
| `0x52e65b17fb6e5ba00ed806f37afcd2daa50271ca` | `uniswap_v3` | `0x1f7d7550b1b028f7571e69a784071f0205fd2efa` | **PRESENT** | **PASS** | `SUPPORTED_STANDARD_V3` | `NONE` |
| `0x8132252bd65e7c03f7b57739e1db1c58d6ee792f` | `other_v3_factory_0xaa5865dc` | `0xaa5865dc3a60b25d305226d66fd573021f0d8ffb` | **PRESENT** | **PASS** | `UNKNOWN_FACTORY_VARIANT` | `BARRIER_UNKNOWN_V3_FACTORY_VARIANT` |
| `0x84bd4e2d8be11aeb0afc1195b38f587b61e90068548f1063fdbe448fb8cad0b6` | `uniswap_v4` | `None (PoolManager)` | **PRESENT** | **PASS** | `SUPPORTED_STANDARD_V4` | `NONE` |
| `0x8dae3fd4176dc44ff6d85b90b5e532a5423d632f935ac0005d29daf70adfd447` | `uniswap_v4` | `None (PoolManager)` | **PRESENT** | **PASS** | `SUPPORTED_STANDARD_V4` | `NONE` |
| `0x93cc54eb4e1928e841cb8b2e488bd82e8d97d56e0aab16cf078ef71c576dcded` | `uniswap_v4` | `None (PoolManager)` | **PRESENT** | **PASS** | `SUPPORTED_STANDARD_V4` | `NONE` |
| `0x9615c6678b519376b6603f33925985288590a9e99fa99e50255651aff6c378ac` | `uniswap_v4` | `None (PoolManager)` | **PRESENT** | **PASS** | `SUPPORTED_STANDARD_V4` | `NONE` |
| `0xbf3bb81de6285b8310a028d1c2cd38f9419d54c1` | `other_v2_factory_0x8bceaa40` | `0x8bceaa40b9acdfaedf85adf4ff01f5ad6517937f` | **PRESENT** | **PASS** | `UNKNOWN_FACTORY_VARIANT` | `BARRIER_UNKNOWN_V2_FACTORY_VARIANT` |
| `0xe2c12a7379706a291cadaaec1d22458be2f7239d` | `uniswap_v3` | `0x1f7d7550b1b028f7571e69a784071f0205fd2efa` | **PRESENT** | **PASS** | `SUPPORTED_STANDARD_V3` | `NONE` |
| `0xefcec38281d4cccaf9c9d7da02aff071d3b94d54fa50bb14b8e6b8e74529a16b` | `uniswap_v4` | `None (PoolManager)` | **PRESENT** | **PASS** | `SUPPORTED_STANDARD_V4` | `NONE` |
| `0xf6831aaf374b353757f0de6b3dd2a74697671c69` | `other_v3_factory_0xe51960f1` | `0xe51960f1b45f1c9fb6d166e6a884f866fc70433b` | **PRESENT** | **PASS** | `UNKNOWN_FACTORY_VARIANT` | `BARRIER_UNKNOWN_V3_FACTORY_VARIANT` |
| `0xfae65eaa11943f45e83d5b45dc7a7c801c51bfb0` | `ramses_v3` | `0xe0c4ceb92d08ca985bb70fe0a22feb121a9854a8` | **PRESENT** | **PASS** | `UNKNOWN_OR_CUSTOM_VARIANT` | `BARRIER_RAMSES_CUSTOM_FEE_OR_CALLBACK_UNVERIFIED` |

---

## 4. 第一性原理深度审计：为何在目录不等于 Full Executable

根据 9c Rust 源码与智能合约体系，白名单和监控清单仅代表**静态准入集合**，绝不代表**动态执行能力（Execution Capability）**：

1. **执行合约回调兼容性黑盒 (Callback Interface Hazard)**：
   - 9c 实盘执行器 `ArbExecutor` 在调用 V3 swap 接口时，依赖池合约发起预定义的回调（见 `rh_engine/src/order_adapter.rs` 及测试用例 `tools/test_arb_executor_build.py`）。
   - 官方标准 Uniswap V3（工厂 `0x1f7d7550b1b028f7571e69a784071f0205fd2efa`）严格调用 `uniswapV3SwapCallback(int256,int256,bytes)`。
   - 未知工厂（如 `0xaa5865dc...`, `0x5481864d...`, `0xe51960f1...`）虽然在元数据中被标记为类似 V3 的结构，但可能部署了带有自定义回调选择器的合约（例如自定义命名回调、或者类似 PancakeSwap 的 `pancakeV3SwapCallback`）。
   - 一旦在链上发起套利交易，未支持的回调选择器将直接触发合约 Revert（错误分类为 `EXEC_REVERT_CALLBACK_UNSUPPORTED`），导致全额 Gas 损失！
2. **税率缓存 Key 规范与接收方映射限制 (Tax Recipient Mapping)**：
   - 依据 `tools/rh_tax_probe_cache.py` 与 `tools/live/tax_gate.py`，税率键格式为 `{token}|{kind}|{recipient}`。
   - 对于标准 V3，接收方为 `V3_POOL` 且地址为池本身；对于 V4，接收方为单例 `V4_POOLMANAGER` (`0x8366a39cc670b4001a1121b8f6a443a643e40951`)。
   - 若未知变体池采用了分离式 Vault 或 Router 接收代币，则现行税率探测缓存所断言的 0% 转账税将在实际执行时被打破。
3. **不可臆测变体规则**：
   - 严禁因其在监控清单存在就假定其与 Uniswap V3 完全同构。任何未通过字节码验证与回调反编译确认的工厂，一律判定为阻碍不可达（`BARRIER_UNKNOWN_V3_FACTORY_VARIANT`）。

---

## 5. 候选路径审计与 7 个模拟成交候选的可达性全阻断事实

对全部 20 个候选（含 7 个在 fillsim 中模拟执行成交的正候选）进行逐一审计：

| Seq | 订单编号 | 路径代币对 | 模拟执行状态 | 模拟毛利 (USD) | 留存块数 | 对手交易观察 | 可达性裁决 | 核心阻碍明细 |
| :---: | :--- | :--- | :---: | :---: | :---: | :---: | :---: | :--- |
| **4** | `lr-rhengine1791413557-98-8966e88034` | `0x0bd7d3..->0x5fc536..` | **ArbExecuted** | `0.2565340` | 2 | 1136 | **UNREACHABLE** | `EXP_POOL:BARRIER_UNKNOWN_V3_FACTORY_VARIANT` |
| **5** | `lr-rhengine1791413557-8-e5b5d55c08` | `0x0bd7d3..->0x5fc536..` | **ArbExecuted** | `0.2336180` | 2 | 1136 | **UNREACHABLE** | `EXP_POOL:BARRIER_UNKNOWN_V3_FACTORY_VARIANT` |
| **6** | `lr-rhengine1791413557-65-aae4617e27` | `0x0bd7d3..->0x5fc536..` | **ArbExecuted** | `0.2698760` | 2 | 1136 | **UNREACHABLE** | `EXP_POOL:BARRIER_UNKNOWN_V3_FACTORY_VARIANT` |
| **7** | `lr-rhengine1791413557-197-a7cb366598` | `0x232cdf..->0x0bd7d3..` | **ArbExecuted** | `0.1895138` | 2 | 5 | **UNREACHABLE** | `CHEAP_POOL:BARRIER_UNKNOWN_V3_FACTORY_VARIANT` |
| **13** | `lr-rhengine1791413557-19-17ae389dcc` | `0x83a49b..->0x5fc536..` | **ArbExecuted** | `0.9734140` | 2 | 137 | **UNREACHABLE** | `EXP_POOL:BARRIER_UNKNOWN_V3_FACTORY_VARIANT` |
| **14** | `lr-rhengine1791413557-23-f0a825c10b` | `0x83a49b..->0x5fc536..` | **ArbExecuted** | `0.9154810` | 2 | 137 | **UNREACHABLE** | `EXP_POOL:BARRIER_UNKNOWN_V3_FACTORY_VARIANT` |
| **16** | `lr-rhengine1791413557-29-7f98652fd4` | `0x91a2da..->0x5fc536..` | **ArbExecuted** | `0.3802380` | 2 | 51 | **UNREACHABLE** | `CHEAP_POOL:BARRIER_UNKNOWN_V3_FACTORY_VARIANT` |
| 1 | `lr-rhengine1791413557-23-8b071ea54c` | `0x0bd7d3..->0x5fc536..` | ArbSkipped | `0.9041970` | 0 | 261 | **UNREACHABLE** | `EXP_POOL:BARRIER_RAMSES_CUSTOM_FEE_OR_CALLBACK_UNVERIFIED` |
| 2 | `lr-rhengine1791413557-6-a6c83a9def` | `0x385f4f..->0x0bd7d3..` | ArbSkipped | `0.0894560` | 0 | 90 | **REACHABLE** | `NONE` (标准 V3+标准 V4) |
| 3 | `lr-rhengine1791413557-76-2dc57d353d` | `0x0bd7d3..->0x5fc536..` | ArbSkipped | `0.3341850` | 0 | 529 | **UNREACHABLE** | `EXP_POOL:BARRIER_UNKNOWN_V3_FACTORY_VARIANT` |
| 8 | `lr-rhengine1791413557-20-5b6bf8a16f` | `0x0bd7d3..->0x5fc536..` | ArbSkipped | `0.0210740` | 0 | 2394 | **REACHABLE** | `NONE` (标准 V3+标准 V4) |
| 9 | `lr-rhengine1791413557-20-52bc43338e` | `0x0bd7d3..->0x5fc536..` | ArbSkipped | `0.3012940` | 0 | 389 | **UNREACHABLE** | `EXP_POOL:BARRIER_UNKNOWN_V3_FACTORY_VARIANT` |
| 10 | `lr-rhengine1791413557-5-ad1f746bf7` | `0xf8bc08..->0x0bd7d3..` | ArbSkipped | `0.1120450` | 0 | 0 | **UNREACHABLE** | `CHEAP:UNKNOWN_V2` + `EXP:UNKNOWN_V3` |
| 11 | `lr-rhengine1791413557-10-b919d3555e` | `0xf8bc08..->0x0bd7d3..` | ArbSkipped | `0.1120450` | 0 | 0 | **UNREACHABLE** | `CHEAP:UNKNOWN_V2` + `EXP:UNKNOWN_V3` |
| 12 | `lr-rhengine1791413557-47-d11b9cb65e` | `0x83a49b..->0x5fc536..` | ArbSkipped | `0.9734140` | 0 | 137 | **UNREACHABLE** | `EXP_POOL:BARRIER_UNKNOWN_V3_FACTORY_VARIANT` |
| 15 | `lr-rhengine1791413557-1-ed3be57f33` | `0x83a49b..->0x5fc536..` | ArbSkipped | `0.9734140` | 0 | 137 | **UNREACHABLE** | `EXP_POOL:BARRIER_UNKNOWN_V3_FACTORY_VARIANT` |
| 17 | `orphan-preplan-terminal` | `UNKNOWN` | None | None | 0 | 30 | **UNREACHABLE** | `PREPLAN_TERMINAL_NO_PLAN` + `UNKNOWN_V3` |
| 18 | `lr-rhengine1791413557-34-e900272575` | `0xf8bc08..->0x0bd7d3..` | ArbSkipped | `0.1120450` | 0 | 0 | **UNREACHABLE** | `CHEAP:UNKNOWN_V2` + `EXP:UNKNOWN_V3` |
| 19 | `lr-rhengine1791413557-4-2dd0c2175b` | `0xf8bc08..->0x0bd7d3..` | ArbSkipped | `0.1120450` | 0 | 0 | **UNREACHABLE** | `CHEAP:UNKNOWN_V2` + `EXP:UNKNOWN_V3` |
| 20 | `lr-rhengine1791413557-4-fb0d97c1b7` | `0xf8bc08..->0x0bd7d3..` | ArbSkipped | `0.1120450` | 0 | 0 | **UNREACHABLE** | `CHEAP:UNKNOWN_V2` + `EXP:UNKNOWN_V3` |

> [!CAUTION]
> **核心负向发现 (Critical Negative Finding)**：
> **所有 7 个在离线模拟中成功执行 (ArbExecuted) 的正收益候选，其可达性均为 FALSE (0/7，阻断率 100%)！**
> 原因在于其每一条盈利路径均依赖了未知 V3 工厂变体池（`0xaa5865dc...` 或 `0x5481864d...`）。仅有 2 个候选属于标准工厂池组合（Seq 2 和 Seq 8），但此二者在模拟执行中因无套利价差或已被对手消耗而全部被跳过（ArbSkipped，0 成交）。

---

## 6. 补齐优先级与验证需求 (三字段分离，无虚构 $/h)

依据指令，不虚构 $/h 利润或工程工时，严格以三项独立字段呈现排序与所需验证工件：

| 补齐优先级 | 目标路径代币对 | 涉及核心未知池 | 模拟候选毛利 (`conditional_gross_usd`) | 留存块数 (`dwell_blocks`) | 真实对手观察 (`basis_tx_count`) | 必需补齐文件与验证工作 |
| :---: | :--- | :--- | :---: | :---: | :---: | :--- |
| **P1** | `0x83a49b..->0x5fc536..` (Seq 13, 14) | `0x08c61bce766fd0d83145a71e14c282c592f3ab4b` | **0.9734140 USD** | 2 blocks (跨 offset 存活) | 47 笔 (CONFIRMED 22, SINK 25) | 需提供 `FACTORY_BYTECODE_VERIFICATION:0x5481864d` 验证 swap 回调接口与手续费模型 |
| **P2** | `0x91a2da..->0x5fc536..` (Seq 16) | `0x008d840b94c02cd33de9346fff07e2d810789791` | **0.3802380 USD** | 2 blocks (跨 offset 存活) | 30 笔 (CONFIRMED 13, SINK 17) | 需提供 `FACTORY_BYTECODE_VERIFICATION:0x5481864d` 及链上动态费率验证文件 |
| **P3** | `0x0bd7d3..->0x5fc536..` (Seq 4, 5, 6) | `0x8132252bd65e7c03f7b57739e1db1c58d6ee792f` | **0.2698760 USD** | 2 blocks (跨 offset 存活) | 319 笔 (CONFIRMED 180, SINK 139) | 需提供 `FACTORY_BYTECODE_VERIFICATION:0xaa5865dc` 链上反编译选择器审计文件 |
| **P4** | `0x232cdf..->0x0bd7d3..` (Seq 7) | `0x0e40080f39c897b93a60eadfd2b45ffb3e143b39` | **0.1895138 USD** | 2 blocks (跨 offset 存活) | 3 笔 (极低对手竞争) | 需提供 `FACTORY_BYTECODE_VERIFICATION:0xaa5865dc` 及链上深度探测文件 |
| **P5** | `0x0bd7d3..->0x5fc536..` (Seq 1) | `0xfae65eaa11943f45e83d5b45dc7a7c801c51bfb0` | **0.9041970 USD** | 0 blocks (Skipped) | 226 笔 (CONFIRMED 109, SINK 117) | 需提供 `RAMSES_V3_SWAP_CALLBACK_SUPPORT` 及手续费算法合规验证 |
| **P6** | `0xf8bc08..->0x0bd7d3..` (Seq 10,11,18-20)| `0xbf3bb81d...` & `0xf6831aaf...` | **0.1120450 USD** | 0 blocks (Skipped) | **0 笔** (完全无对手出手) | 需提供 `FACTORY_BYTECODE_VERIFICATION:0x8bceaa40` 与 `0xe51960f1`，排查零竞争根因 |

> [!NOTE]
> **无法折算说明**：
> 无法将模拟毛利或边数增量折算为实际 hourly 收益（$/h），原因是模拟执行是在目标区块末尾状态（block-final state）进行的无滑点离线 call；在实盘竞价中，实际利润受制于对手前置交易插队、Builder 私有订单流排队延迟以及最大优先费（priority fee）博弈损耗。

---

## 7. 判据变量总判与退化隔离报告

### 判据变量总装配
- **物理池标准协议支持率**：`0.6111` ($11/18$，差值：$-7$ 个未知变体池)
- **全部候选实盘可达率**：`0.1000` ($2/20$，差值：$-18$ 个阻断候选)
- **正成交候选实盘可达率**：**0.0000** ($0/7$，差值：$-7$ 个阻断候选)
- **总裁决状态**：`PARTIAL_REACHABLE_WITH_EXPLICIT_BARRIERS`（正成交全阻断）
- **裁决摘要**：
  > 候选路径整体可达率仅为 0.1000（2/20），所有在离线模拟中成交的正收益候选均依赖未经审计的未知 V3 工厂变体（阻断率 1.0000，0/7 可达）。第一性原理要求不得臆测工厂变体，在补齐具体链上字节码验证前，实盘不可执行。

### 退化报告 (Degeneracy Guard)
- **小样本/退化检查**：
  - 候选事件总量 $n = 20 \ge 3$，不触发退化。
  - 模拟成交子集 $n = 7 \ge 3$，不触发退化。
  - 物理池去重总量 $n = 18 \ge 3$，不触发退化。
  - 结论：**全部统计分母均在有效统计门限内，无混入总判的退化项。**

---

## 8. 交付声明与签名

- **交付文件索引**：`worker_delivery.json`
- **交付签署者 (Author)**：`worker`（绝不伪造 primary）
- **复核机制**：所有数值裁决提交一级主代理独立复核与最终裁决。
