# T008 离线双池稀疏上下文路线事实档案与提案包 (SPARSE PAIR DOSSIERS)

## 1. 核心架构与第一性原理

本报告针对全量 12,403 笔 Basis 交易中识别出的 5,210 笔图结构双池并行（2parallel）套利交易，独立原始派生出满足低调用方分布（$\text{from} \le 5$）、最小观测样本（$n \ge 5$）且全量共享池上下文极低（$\text{sharedpoolcontext} \le 10$）的 6 条两池并行候选路线，建立自包含、可随数据翻转的客观事实档案（Dossiers），并构建隔离的影子运行提议元数据包。

### 核心约束与审计公理
1. **零脑补与无结论预写死**：结论陈述完全由判据变量与数值计算动态装配。结论为负、未认证或未知是可预期、可接受的客观事实，绝不粉饰。
2. **禁止形容词替代精确计算**：所有偏离、差值与比较均附带绝对数值；无法折算处显式标注原因。
3. **退化判据显式隔离**：对样本量不足或分母接近零的指标显式标记 `DEGENERATE`，排除出总裁决。
4. **全量共享池上下文无资金累加**：在全量 12,403 笔交易（包含 `CONFIRMED` 与 `CONFIRMED_SINK`）中提取各池独立交互的调用方地址集（`invoker_from`），度量共享上下文总量，严禁对跨交易上下文资金做无意义加总。
5. **未知现金与零值隔离**：遇到缺失资金字段（`net_usd` 为 `null`）严格保持 `null`，严禁假定为零或进行最大值脑补；含未知现金路线留存率判定为 `UNKNOWN`。
6. **EVM 标识符规范化与零地址保护**：原生零地址 `0x0000000000000000000000000000000000000000` 严格保持 raw 状态；USDG（`0x5fc5360d0400a0fd4f2af552add042d716f1d168`）与 WETH（`0x0bd7d308f8e1639fab988df18a8011f41eacad73`）绝对独立，严禁别名；V4 单例管理器地址（`0x8366a39cc670b4001a1121b8f6a443a643e40951`）严禁作为池标识符。

---

## 2. 独立原始派生结果与 Primary 台账核对

在全量数据集上独立执行 2parallel 图结构匹配（无序 Token 边完全相同且池数量为 2），并结合全量共享池上下文进行交集去重过滤，结果如下：

| 指标项 | 独立原始推导值 | Primary 台账对照值 | 数值差值 | 判据状态 |
| :--- | :--- | :--- | :--- | :--- |
| 全量 Basis 交易总数 | 12,403 | 12,403 | 0 | 完全一致 |
| 识别 2parallel 交易总数 | 5,210 | 5,210 | 0 | 完全一致 |
| 去重并行路线总数 | 881 | 881 | 0 | 完全一致 |
| 准入候选路线数 ($n \ge 5, \text{from} \le 5$) | 60 | 60 | 0 | 完全一致 |
| **稀疏上下文候选路线数 ($\text{ctx} \le 10$)** | **6** | **6** | **0** | **100% 集合匹配** |
| 干净无未知资金候选路线数 | 5 | 5 | 0 | 完全一致 |
| 含未知资金候选路线数 | 1 | 1 | 0 | 完全一致 |
| 触碰 Hooked V4 协议路线数 | 4 | 4 | 0 | 完全一致 |

---

## 3. 6 条候选路线客观事实档案 (Dossiers)

### 3.1 候选路线总览

| 候选编号 | Route ID | 涉及池对 (Pool 0 / Pool 1) | Token 对 | 协议组合 | 样本 $n$ | 独立 $\text{from}$ | 共享上下文 $\text{ctx}$ | 已知净收益 (USD) | 未知笔数 | 运行认证状态 |
| :---: | :--- | :--- | :--- | :---: | :---: | :---: | :---: | :---: | :---: | :--- |
| **C1** | `route_parallel_886122d4ea085944` | `0x590eb1...` (V4)<br>`0xec6372...` (V2) | WETH / `0xc72c01...` | hookV4+V2 | 59 | 5 | 7 | 1.111172 | 0 | NOT_RUNTIME_CERTIFIED (Hook) |
| **C2** | `route_parallel_f4c8061878bb52a2` | `0x0d3a56...` (V3)<br>`0xe53377...` (V2) | WETH / `0x56a98d...` | plainV3+V2 | 11 | 4 | 8 | 0.133110 | 3 | NOT_RUNTIME_CERTIFIED (Unknown Cash) |
| **C3** | `route_parallel_be2b65bec9da925d` | `0x0a81a8...` (V4)<br>`0xcf49aa...` (V4) | `0x238e40...` / USDG | nonhookV4+nonhookV4 | 5 | 5 | 6 | 0.089313 | 0 | **RUNTIME_CERTIFIED** |
| **C4** | `route_parallel_829276de8d02a278` | `0x1cd650...` (V3)<br>`0x9b977d...` (V3) | USDG / `0x9b2357...` | plainV3+plainV3 | 5 | 5 | 8 | 0.072643 | 0 | **RUNTIME_CERTIFIED** |
| **C5** | `route_parallel_902627fb21951149` | `0xd77dcd...` (V4)<br>`0xf50165...` (V3) | WETH / `0xc0f1a4...` | hookV4+plainV3 | 5 | 3 | 4 | 0.047197 | 0 | NOT_RUNTIME_CERTIFIED (Hook) |
| **C6** | `route_parallel_1d4b1271708466af` | `0x7d8481...` (V3)<br>`0xfbadff...` (V4) | `0x3df364...` / USDG | plainV3+hookV4 | 5 | 5 | 9 | 0.021329 | 0 | NOT_RUNTIME_CERTIFIED (Hook) |

---

### 3.2 候选路线自包含事实档案明细

#### Dossier C1: `route_parallel_886122d4ea085944`
* **池对标识**：
  * Pool 0: `0x590eb1069a71fe72e3470f094c324513da3691987868a2b355fd8f29713d889b` (Uniswap V4, fee: 8,388,608 [动态费率标志位], tickSpacing: 200, hooks: `0x4e3468951d49f2eea976ed0d6e75ffcb44a9a544`)
  * Pool 1: `0xec63725edbc13d1a931fd3b37d284b71d1037f01` (V2 Factory `0x8bceaa40`, fee: 0)
* **Token 资产**：WETH (`0x0bd7d308f8e1639fab988df18a8011f41eacad73`) 与 `0xc72c01aab5f5678dc1d6f5c6d2b417d91d402ba3`
* **统计事实**：
  * 交易笔数 $n = 59$，独立区块数 $= 59$，调用方 $\text{from} = 5$，全量共享池上下文 $\text{ctx} = 7$。
  * 已知净收益总和：$1.1111721128655206661$ USD，未知现金记录：$0$ 笔。
  * 最大单笔收益：$0.7768673965028944$ USD；剔除最大单笔后留存收益：$0.3343047163626262661$ USD（留存率：$30.09\%$）。
  * 分段分布：seg1 (0.864881 USD, 36笔), seg2 (0.107921 USD, 9笔), seg3 (0.143101 USD, 10笔), seg4 (-0.007966 USD, 3笔), seg5 (0.003234 USD, 1笔)。
  * 剔除最大分段 (seg1) 后留存收益：$0.2462909244399395735$ USD（留存率：$22.17\%$）。
* **方向与竞争声明**：无假定执行方向；无低竞争原因脑补；样本 $N=59$ 跨 59 个历史观测区块，但未观测区块覆盖性未知（`SAMPLE_N_GE_5_BUT_MULTIPLE_BLOCK_COVERAGE_UNKNOWN`）。
* **源准入状态**：Pool 1 已在 `pool_whitelist.json` 与 `extended_watchlist.json` 中；Pool 0 未在准入列表中。
* **认证判定**：`NOT_RUNTIME_CERTIFIED`（涉及 Hooked V4 且具有动态费率标志位，现有执行器 `allow_hooked_v4: false` 拒绝执行）。

#### Dossier C2: `route_parallel_f4c8061878bb52a2`
* **池对标识**：
  * Pool 0: `0x0d3a5699534abefe19d0d55c399d93a9ac6a9437` (Uniswap V3, fee: 10,000 [100 bps], tickSpacing: 200, hooks: null)
  * Pool 1: `0xe53377eb912d08e1b0160e5ea0c626cf162870ff` (V2 Factory `0x8bceaa40`, fee: 0)
* **Token 资产**：WETH (`0x0bd7d308f8e1639fab988df18a8011f41eacad73`) 与 `0x56a98db16cf501b686c14ba00a5dec02e87083fa`
* **统计事实**：
  * 交易笔数 $n = 11$，独立区块数 $= 11$，调用方 $\text{from} = 4$，全量共享池上下文 $\text{ctx} = 8$。
  * 已知净收益总和：$0.133110498879676292$ USD，**含未知资金记录：3 笔**（`net_usd: null`）。
  * 完整留存率判定：`UNKNOWN`（依据零插补原则，未知金额严禁做最大值假定，留存率无法计算）。
* **源准入状态**：两个池均已包含在 `pool_whitelist.json` 与 `extended_watchlist.json` 中。
* **认证判定**：`NOT_RUNTIME_CERTIFIED`（含有未知现金记录，数据完整性未闭合）。

#### Dossier C3: `route_parallel_be2b65bec9da925d`
* **池对标识**：
  * Pool 0: `0x0a81a80dc7b3926f62163209e29e45b174fbac816206e51562db44eda94b8ba1` (Uniswap V4, fee: 27,000 [270 bps], tickSpacing: 600, hooks: `0x0000000000000000000000000000000000000000`)
  * Pool 1: `0xcf49aac0941bbbdb761aa856c35786d98b25006924ae898474d7f0a7e44ac6d8` (Uniswap V4, fee: 70,000 [700 bps], tickSpacing: 700, hooks: `0x0000000000000000000000000000000000000000`)
* **Token 资产**：`0x238e40b75ae78a1388a14e517d855893e92e58db` 与 USDG (`0x5fc5360d0400a0fd4f2af552add042d716f1d168`)
* **统计事实**：
  * 交易笔数 $n = 5$，独立区块数 $= 5$ (81932723, 81942089, 82120602, 82259544, 82375252)，调用方 $\text{from} = 5$，全量共享池上下文 $\text{ctx} = 6$。
  * 已知净收益总和：$0.0893132418879537747$ USD，未知现金记录：$0$ 笔。
  * 最大单笔收益：$0.052007977169362625$ USD；剔除最大单笔后留存收益：$0.0373052647185911497$ USD（留存率：$41.77\%$）。
  * 分段分布：seg2 (0.055923 USD, 2笔), seg3 (0.011153 USD, 1笔), seg4 (0.000545 USD, 1笔), seg5 (0.021693 USD, 1笔)。
  * 剔除最大分段 (seg2) 后留存收益：$0.0333902834342166157$ USD（留存率：$37.39\%$）。
* **源准入状态**：两个池均已包含在 `pool_whitelist.json` 与 `extended_watchlist.json` 中。
* **小额收益相对于已知手续费诊断**：平均单笔收益 $0.01786$ USD；池费率分别为 270 bps 与 700 bps。此高费率环境下依然录得正收益，表明价差显著。
* **认证判定**：**`RUNTIME_CERTIFIED_ISOLATED_SHADOW_CANDIDATE`**（两池均为 nonhook V4，hooks 为零地址，元数据完全，准入完全，现金无缺失）。

#### Dossier C4: `route_parallel_829276de8d02a278`
* **池对标识**：
  * Pool 0: `0x1cd650500fa6f07646361f5f508aa6fbf7ddad36` (Uniswap V3, fee: 3,000 [30 bps], tickSpacing: 60, factory: `0x1f7d7550b1b028f7571e69a784071f0205fd2efa`)
  * Pool 1: `0x9b977d504d94cf1efbee30531392545fa55349ab` (Ramses V3, fee: 10,000 [100 bps], tickSpacing: 200, factory: `0xe0c4ceb92d08ca985bb70fe0a22feb121a9854a8`)
* **Token 资产**：USDG (`0x5fc5360d0400a0fd4f2af552add042d716f1d168`) 与 `0x9b23573b156b52565012f5ce02cdf60afbaa70be`
* **统计事实**：
  * 交易笔数 $n = 5$，独立区块数 $= 5$ (81899140, 81899174, 81899819, 81904957, 82079694)，调用方 $\text{from} = 5$，全量共享池上下文 $\text{ctx} = 8$。
  * 已知净收益总和：$0.072643140870796960$ USD，未知现金记录：$0$ 笔。
  * 最大单笔收益：$0.02877258569421483$ USD；剔除最大单笔后留存收益：$0.043870555176582130$ USD（留存率：$60.39\%$）。
  * 分段分布：seg2 (0.063206 USD, 4笔), seg3 (0.009437 USD, 1笔)。
  * 剔除最大分段 (seg2) 后留存收益：$0.009437469741311466$ USD（留存率：$12.99\%$）。
* **源准入状态**：两个池均已包含在 `pool_whitelist.json` 与 `extended_watchlist.json` 中。
* **小额收益相对于已知手续费诊断**：平均单笔收益 $0.01453$ USD；池费率分别为 30 bps 与 100 bps。
* **认证判定**：**`RUNTIME_CERTIFIED_ISOLATED_SHADOW_CANDIDATE`**（两池均为标准 V3，元数据完全，已入准入白名单，现金无缺失）。

#### Dossier C5: `route_parallel_902627fb21951149`
* **池对标识**：
  * Pool 0: `0xd77dcda732a762ec8b04ee44a1c7370602759d2372037a5008135ab9f60305ef` (Uniswap V4, fee: 10,000 [100 bps], tickSpacing: 200, hooks: `0xd2f759a1cf13c30127c551c3aee04629aea200c0` [非零 Hook])
  * Pool 1: `0xf501656d60cca4f2c8276cfe54b47756a716cf27` (Uniswap V3, fee: 10,000 [100 bps], tickSpacing: 200)
* **Token 资产**：WETH (`0x0bd7d308f8e1639fab988df18a8011f41eacad73`) 与 `0xc0f1a40512114b25cc1f30b5df0bb48691405555`
* **统计事实**：
  * 交易笔数 $n = 5$，独立区块数 $= 5$，调用方 $\text{from} = 3$，全量共享池上下文 $\text{ctx} = 4$。
  * 已知净收益总和：$0.047197331707769818$ USD，未知现金记录：$0$ 笔。
  * 最大单笔收益：$0.012308158992323202$ USD；剔除最大单笔后留存收益：$0.034889172715446616$ USD（留存率：$73.92\%$）。
  * 剔除最大分段 (seg5, 0.023429 USD) 后留存收益：$0.023768384712391782$ USD（留存率：$50.36\%$）。
* **源准入状态**：Pool 1 在白名单中；Pool 0 未在白名单或监视列表中。
* **认证判定**：`NOT_RUNTIME_CERTIFIED`（涉及 Hooked V4）。

#### Dossier C6: `route_parallel_1d4b1271708466af`
* **池对标识**：
  * Pool 0: `0x7d848146e295397a9ecbc729f2193b96bcf35577` (Uniswap V3, fee: 10,000 [100 bps], tickSpacing: 200)
  * Pool 1: `0xfbadffca5e8dfa71f33f9cd22bb5ceaab6ad9e17b6f1ce8f0c21012bac3e2db3` (Uniswap V4, fee: 0, tickSpacing: 200, hooks: `0xe5e702641ea86f4ae6cc3cdaed2b886f976be044` [非零 Hook])
* **Token 资产**：`0x3df3644bcf4ce0d993e18c86c3080e53bfea06f1` 与 USDG (`0x5fc5360d0400a0fd4f2af552add042d716f1d168`)
* **统计事实**：
  * 交易笔数 $n = 5$，独立区块数 $= 5$，调用方 $\text{from} = 5$，全量共享池上下文 $\text{ctx} = 9$。
  * 已知净收益总和：$0.0213289087049666201$ USD，未知现金记录：$0$ 笔。
  * 最大单笔收益：$0.006305948973803564$ USD；剔除最大单笔后留存收益：$0.0150229597311630561$ USD（留存率：$70.44\%$）。
  * 剔除最大分段 (seg1, 0.007769 USD) 后留存收益：$0.0135599674155122363$ USD（留存率：$63.58\%$）。
* **源准入状态**：Pool 0 在白名单中；Pool 1 未在白名单或监视列表中。
* **认证判定**：`NOT_RUNTIME_CERTIFIED`（涉及 Hooked V4）。

---

## 4. 9c 源码能力与元数据构造不匹配审计

对比 `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot` 生产代码库中 `tools/shadow/pool_watchlist.py`、`tools/shadow/amm_state.py` 与 `data/pool_registry.json`，发现以下明确构造不匹配：

1. **V4 池标识符与单例 PoolManager 地址分离**：
   * 在 9c 代码 `tools/shadow/pool_watchlist.py` 中明确指明：对于 V4 池，`pool_registry.json` 的键已经是 32 字节的 `pool_id`（66 字符十六进制串），而非池合约地址（因为 V4 没有独立的池合约，只有单例 PoolManager `0x8366a39cc670b4001a1121b8f6a443a643e40951`）。
   * 提议数据包严格遵循此规范：V4 池键使用原始 32 字节哈希（如 `0x0a81a80...`），绝对禁止将 `V4_POOL_MANAGER_ADDRESS` 作为池索引键。
2. **字段命名大小写不一致**：
   * `T005_basis.jsonl` 中的池元数据字段为驼峰式命名 `tickSpacing`；
   * 9c 监视列表 `extended_watchlist.json` 中的字段为蛇形命名 `tick_spacing`。提议数据包已规范化为 `tick_spacing`。
3. **动态手续费标志位与高额费率**：
   * Candidate 1 中的 V4 池 `0x590eb1...` 费率值为 `8388608`（十六进制 `0x800000`），这是 Uniswap V4 的动态手续费掩码标志（`DYNAMIC_FEE_FLAG`），而非实际基点费率。现有静态报价器无法支持此类动态取回。
4. **原生零地址与资产隔离**：
   * 原生零地址 `0x0000000000000000000000000000000000000000` 严格作为原生代币保留，绝不隐式映射或别名为 WETH (`0x0bd7...`)。
   * USDG (`0x5fc5...`) 严格作为独立稳定币，绝不与 WETH 混淆。

---

## 5. 建议提案包排序 (Ranked Concrete Proposals)

依据干净已知现金、元数据完整性与当前运行时准入兼容性，给出排序提案包：

### 提案 1（首选）：`route_parallel_be2b65bec9da925d` (Candidate 3)
* **池对**：`0x0a81a80dc7b3926f62163209e29e45b174fbac816206e51562db44eda94b8ba1` + `0xcf49aac0941bbbdb761aa856c35786d98b25006924ae898474d7f0a7e44ac6d8`
* **资产**：`0x238e40...` / USDG
* **协议**：nonhookV4 + nonhookV4（两池均为无 Hook V4，hooks 为 `0x0`）
* **判定结论**：**`CONCRETE_PROPOSAL_RUNTIME_READY`**
* **理由**：已知现金 $0.089313$ USD，零未知现金；两池均已在现有 `pool_whitelist.json` 与 `extended_watchlist.json` 中，且不触碰 Hook，与现行 `plan_config.json` 完全兼容。

### 提案 2（次选）：`route_parallel_829276de8d02a278` (Candidate 4)
* **池对**：`0x1cd650500fa6f07646361f5f508aa6fbf7ddad36` + `0x9b977d504d94cf1efbee30531392545fa55349ab`
* **资产**：USDG / `0x9b2357...`
* **协议**：plainV3 + plainV3（Uniswap V3 + Ramses V3）
* **判定结论**：**`CONCRETE_PROPOSAL_RUNTIME_READY`**
* **理由**：已知现金 $0.072643$ USD，零未知现金；两池均已在现有准入列表中，单笔留存率 $60.39\%$，与现行 V3 报价引擎完全兼容。

### 提案 3（技术储备）：`route_parallel_886122d4ea085944` (Candidate 1)
* **池对**：`0x590eb1...` + `0xec6372...`
* **资产**：WETH / `0xc72c01...`
* **协议**：hookV4 + V2
* **判定结论**：`PROPOSAL_PENDING_HOOK_OR_ADMISSION_CERTIFICATION`
* **理由**：已知历史现金最高（$1.111172$ USD），但 Pool 0 涉及 Hooked V4 与动态费率标志位，且未在准入列表中。在开发出 V4 Hook 专用报价支持前，保持 `NOT_RUNTIME_CERTIFIED`。

### 提案 4（数据待补）：`route_parallel_f4c8061878bb52a2` (Candidate 2)
* **池对**：`0x0d3a56...` + `0xe53377...`
* **资产**：WETH / `0x56a98d...`
* **协议**：plainV3 + V2
* **判定结论**：`PROPOSAL_PENDING_UNKNOWN_CASH_RESOLUTION`
* **理由**：两池虽已准入，但包含 3 笔未知现金记录，留存率无法计算，必须待链上日志补充解析后方可重新裁决。

### 提案 5（低优先级）：`route_parallel_902627fb21951149` (Candidate 5) 与 提案 6：`route_parallel_1d4b1271708466af` (Candidate 6)
* **判定结论**：`PROPOSAL_PENDING_HOOK_OR_ADMISSION_CERTIFICATION`
* **理由**：已知现金较低（分别为 $0.047197$ USD 与 $0.021329$ USD），且均触碰未认证的 Hooked V4 协议。

---

## 6. 交付物与源码哈希校验

### 6.1 输入源文件 SHA256 校验清单
* `T005_basis.jsonl`: `2d51e3f6ace4e414740d8805e066c64b7adcaa64a94b8ec0af9c03ab38dbd3b1`
* `primary_independent_parallel_routes.json`: `ddb6ee2ecd93834d8f07b2c3146beb613f694c54c49a4397783f642f2f4e22dd`
* `extended_watchlist.json`: `0c467af3dfb756fd23e5faec2bc82938482d14f7d78ff9345342ea6a7b5d98da`
* `pool_whitelist.json`: `73ac9f5ce3550e8bd3a6d0a7b65bd99bdb037211dd53d99298c35c59db9d0308`
* `plan_config.json`: `bde4fd80e964a9c048f02768b24af46d63fb7a036fdea0dadeda9df09551f6ba`

### 6.2 交付物文件清单 (`OUT_DIR`)
* `candidate_dossiers.json`：包含 6 条候选路线全部 90 笔交易的自包含客观事实档案。
* `proposed_shadow_watchlist.json`：隔离的双池提议监视列表元数据包。
* `proposed_pool_whitelist.json`：隔离的双池提议白名单。
* `candidate_proposals_ranking.json`：排序提案包与小额现金对比已知费率诊断分析。
* `t008_sparse_pair_dossiers_summary.json`：全量运行摘要与对账审计记录。
* `worker_delivery.json`：交付信封（状态 `DELIVERED`，判据 `SPARSE_PAIR_DOSSIERS_EVALUATED_AND_MATCHED`）。

### 6.3 单元与集成测试运行结果
```
Ran 11 tests in 0.348s
OK
```
测试完整覆盖：
1. `sharedcontextincludesSINK`
2. `hashcollision`
3. `fourcycleexclusion`
4. `feeunknown`
5. `hookmissing`
6. `unknownmoney`
7. `nativezero`
8. `USDGnotalias`
9. `isolatedindexnoincidental`
10. `Decimal >= 50`
11. `actualsourceSHAs`
及真实全量数据集 100% 独立匹配。
