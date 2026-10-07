# T005g: Hook 机制与可达性离线证据关联报告

> **第一性原理与纪律防线**：
> 1. 结论严格随数据判据动态拼装，结论为负或收益不可达是可接受、符合预期的客观事实；
> 2. 严禁使用形容词替代计算，所有对比指标均带精确绝对值与相对差值；
> 3. 严格隔离 20h 已实现净额、4h 探针视图与 22.643h 旁路回滚视图，严禁时间或主体等同化；
> 4. 权限位仅为能力位，绝非返利证明；调用者回滚仅为采样探针，非永久黑名单；
> 5. 代码家族未验证者严格标为 UNKNOWN_CODEFAMILY；我方可获取期望收益严格标为 UNKNOWN。

## 1. 证据源与时间窗口严格隔离表

| 证据源 | 窗口标签 | 覆盖范围 / 时长 | 样本性质 | 核心指标 |
|---|---|---:|---|---|
| `--basis` | 基准全链实盘 | 19.999837h | 严格已实现套利 (CONFIRMED/CONFIRMED_SINK) | 已知总净额 $2081.602212 ($104.0810/h) |
| `--hook-census` | 历史短窗探针 | 4.0000h | 节点主动报价探针 (QUOTED / REVERT) | 包含 88 个排名 Hook，3272 条权限映射 |
| `--bypass` | 旁路存量流量 | 22.6430h (6段) | 理论旁路报价与回滚捕获 | 总回滚记录 101568 行 |

> **窗口隔离声明**：
> 严禁将 20h 已实现净额、4h 历史探针与 22.643h 旁路回滚视图做时间或调用者等同合并；回滚仅代表特定调用者与特定块探针表现，非全局永久名单。

## 2. Hooked 交易聚合与重叠不可相加性验证

- **去重 Hooked 交易数**：2860 笔（已知净额 2793 笔，未知净额 67 笔）
- **去重 Hooked 已知净额**：$991.869207（$49.593865/h，占全链已知净额 47.6493%）
- **Hook 组分别求和金额**：$1101.674107
- **组求和与去重净额重叠差额**：+$109.804899（+11.0705%）
- **数理判定**：单笔交易同时触及多个 Hook 池时归入多个组，组间存在交集，**组求和严禁相加作为总收益**。

## 3. 前 15 个 Hook 机制与可达性关联总表

| 排名 | Hook 地址 | 已实现净额 ($) | 笔数 (已知/总) | 权限掩码 | 权限位摘要 | 代码家族 | 机制分类 | 机制说明 | 短窗探针 | 旁路回滚 | 我方可获取EV |
|---:|---|---:|---:|---|---|---|---|---|---|---:|---|
| 1 | `0xe5e702641ea86f4ae6cc3cdaed2b886f976be044` | $303.91 | 675/722 | `0x2044` | before_initialize,after_swap,after_swap_returns_delta | `CREATOR_FEE_ASRD` | **OBSERVED** | ASRD输出侧抽成(floor(out*creatorBps/1e4)+floor(out*100/1e4)) | QUOTED | 14行 | **UNKNOWN** |
| 2 | `0x08e52564bad99e05a694b4809f397edca417a080` | $210.07 | 578/585 | `0x2080` | before_initialize,before_swap | `C2_DYNAMIC_FEE` | **OBSERVED** | beforeSwap返回currentFee(poolId, zfo)阶跃覆盖费率 | QUOTED | 0 | **UNKNOWN** |
| 3 | `0x64e9ae1066c47ac4a3cc0a5bd7b135908590e088` | $145.15 | 298/298 | `0x2088` | before_initialize,before_swap,before_swap_returns_delta | `DYNAMIC_BSRD` | **OBSERVED** | BSRD输入侧抽成(floor(A*b/1e4))+动态LP费F覆盖 | QUOTED | 0 | **UNKNOWN** |
| 4 | `0x06a889870c8f83640d6816319f72e2aa579b6080` | $124.49 | 74/74 | `0x2080` | before_initialize,before_swap | `C2_DYNAMIC_FEE` | **OBSERVED** | beforeSwap返回currentFee(恒定700 pips)覆盖费率 | QUOTED | 0 | **UNKNOWN** |
| 5 | `UNKNOWN_HOOK` | $99.59 | 123/123 | `N/A` | 无 | `UNKNOWN_CODEFAMILY` | **UNKNOWN** | 无字节码反编译或实测残差证据，机制未知 | NO_DATA | 0 | **UNKNOWN** |
| 6 | `0x1af6269a7e53422406ff2410b8ed5590f610aacc` | $30.66 | 2/2 | `0x2acc` | before_initialize,before_add_liquidity,before_remove_liquidity... | `UNKNOWN_CODEFAMILY` | **UNKNOWN** | 无字节码反编译或实测残差证据，机制未知 | NO_DATA | 0 | **UNKNOWN** |
| 7 | `0x594e8e6281edf2d363a0293a50004cf868e7a080` | $30.49 | 50/50 | `0x2080` | before_initialize,before_swap | `C2_DYNAMIC_FEE` | **OBSERVED** | beforeSwap返回currentFee(poolId, zfo)覆盖费率 | QUOTED | 0 | **UNKNOWN** |
| 8 | `0xd405e0dff2d0cc7eaa48b3aec2e3f2456c072000` | $30.02 | 84/84 | `0x2000` | before_initialize | `STANDARD_AMM_NO_SWAP` | **OBSERVED** | 仅beforeInitialize权限，不在swap路径，原生复用Uniswap V4数学 | NO_DATA | 0 | **UNKNOWN** |
| 9 | `0xfbf47e5de83e0cc2896d7e80165a59c61d90dddc` | $29.44 | 86/86 | `0x1ddc` | after_initialize,before_add_liquidity,after_add_liquidity... | `CONSTANT_FEE_RETURN_DELTA` | **OBSERVED** | 纯本地常量200 bps抽成扣减(currency0恒扣200 bps) | QUOTED | 0 | **UNKNOWN** |
| 10 | `0xa4e6f5500e88691fdcb289aa0e99067481434880` | $23.66 | 2/2 | `0x0880` | before_add_liquidity,before_swap | `UNKNOWN_CODEFAMILY` | **HYPOTHESIZED** | beforeSwap返回动态费率，无公开currentFee视图，需eth_call实时报价 | QUOTED | 0 | **UNKNOWN** |
| 11 | `0x4e3468951d49f2eea976ed0d6e75ffcb44a9a544` | $21.18 | 122/122 | `0x2544` | before_initialize,after_add_liquidity,after_remove_liquidity... | `UNKNOWN_CODEFAMILY` | **HYPOTHESIZED** | 疑似ASRD输出抽成，但抽成公式与计算槽位未确定 | QUOTED | 0 | **UNKNOWN** |
| 12 | `0xa0e8fbff13e24af2b5e61a72800e08a161bde080` | $4.78 | 42/42 | `0x2080` | before_initialize,before_swap | `C2_DYNAMIC_FEE` | **OBSERVED** | beforeSwap返回currentFee覆盖费率 | QUOTED | 0 | **UNKNOWN** |
| 13 | `0x16d1560630ce74af4478d9b8ad46548a092a2000` | $4.31 | 31/31 | `0x2000` | before_initialize | `STANDARD_AMM_NO_SWAP` | **OBSERVED** | 仅beforeInitialize权限，不在swap路径，原生复用标准V4数学 | UNKNOWN | 0 | **UNKNOWN** |
| 14 | `0x2d7689e48fd71d9a0f225c673d7b8f8a693368cc` | $4.20 | 2/2 | `0x28cc` | before_initialize,before_add_liquidity,before_swap... | `UNKNOWN_CODEFAMILY` | **HYPOTHESIZED** | 包含BSRD与ASRD，扣减逻辑与动态覆盖未确定 | NO_DATA | 0 | **UNKNOWN** |
| 15 | `0x5afd41ecfab151bf37107eb68a0dec646dff90c4` | $3.85 | 102/102 | `0x10c4` | after_initialize,before_swap,after_swap... | `UNKNOWN_CODEFAMILY` | **HYPOTHESIZED** | 含ASRD疑似输出抽成，比例与逻辑未确定 | UNKNOWN | 1748行 | **UNKNOWN** |

> **机制分类与可达性说明**：
> 1. **OBSERVED**（已观测）：已完成字节码逆向或数学验证，残差为 0；
> 2. **HYPOTHESIZED**（假说）：具备权限位能力但抽成参数槽位尚未闭环，需后续反编译或单测探针推导；
> 3. **UNKNOWN**（未知）：无反编译或链上实测证据，严格保持 UNKNOWN，绝不凭空推断；
> 4. **可达性探针**：回滚仅代表特定调用者在历史特定块探针失败，不代表永久黑名单；
> 5. **我方可获取 EV**：因缺乏生产实测竞争时延、执行器计费模拟与对手盘防守证据，全部标注为 UNKNOWN。

## 4. 关联覆盖度与未关联精确定量

- **Hook 地址总数**：110 个（解析地址 109 个，未解析 UNKNOWN_HOOK 1 个）
- **权限掩码关联覆盖**：109/109 (100.00%)
- **短窗探针证据覆盖**：71/110 (64.55%)，覆盖已实现净额 $911.32 (91.88%)
- **旁路回滚证据覆盖**：2/110 (1.82%)
- **代码家族已知覆盖**：10/110 (9.09%)，覆盖已实现净额 $886.27 (89.35%)
- **未确定代码家族（UNKNOWN）**：100/110，对应净额 $215.40 (占 Hooked 净额 10.65%)

## 5. 退化检测与总裁决

- **退化检测结果**：OK
  - DEGENERATE: 共 54 个 Hook 样本量 n < 5，独立标识不混入高置信度机制总判
- **总裁决状态**：`EVIDENCE_JOIN_SUCCESSFUL`
- **裁决陈述**：结论证实 (EVIDENCE_JOIN_SUCCESSFUL)：成功完成 110 个 Hook 离线证据关联。去重 Hooked 净额 $991.8692，已知代码家族覆盖率 89.35%，未确定家族（UNKNOWN）占 10.65%。各时间窗口严格隔离，权限位仅为能力，我方期望收益严格标为 UNKNOWN。
- **基准对账差值**：对账基准比对: 当前计算Hooked净额=991.869207$, Acceptance基准Hooked净额=991.869207$, 差值(当前计算Hooked净额-Acceptance基准Hooked净额)=+0.000000$ (+0.0000%)
