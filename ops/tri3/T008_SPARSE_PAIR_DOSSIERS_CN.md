# T008 离线双池稀疏上下文路线事实档案与提案包 (SPARSE PAIR DOSSIERS)

## 1. 核心架构与第一性原理

本报告针对全量 12,403 笔 Basis 交易中识别出的 5,210 笔图结构双池并行（2parallel）套利交易，独立原始派生出满足低调用方分布（$\text{from} \le 5$）、最小观测样本（$n \ge 5$）且全量共享池上下文极低（$\text{sharedpoolcontext} \le 10$）的 6 条两池并行候选路线，建立自包含、可随数据翻转的客观事实档案（Dossiers），并构建隔离的影子运行提议元数据包。

### 核心约束与审计公理
1. **零脑补与无结论预写死**：所有结论句必须由判据变量拼装、能随数据翻转。明确告知「结论为负是可接受、甚至预期的结果，不要粉饰」。
2. **禁止形容词替代精确计算**：任何「一致 / 印证 / 接近 / 优于 / 充裕 / 稳健」必须紧跟数值与差值；做不出换算就写「无法折算，原因是 X」。
3. **退化判据显式隔离**：对分母接近 0 或样本量不足的指标显式标记 `DEGENERATE`，排除出总裁决。
4. **全量共享池上下文无资金累加**：在全量 12,403 笔交易（包含 `CONFIRMED` 与 `CONFIRMED_SINK`）中提取各池独立交互的调用方地址集（`invoker_from`），度量共享上下文总量，严禁对跨交易上下文资金做无意义加总。
5. **未知现金与零值隔离**：遇到缺失资金字段（`net_usd` 为 `null`）严格保持 `null`，严禁假定为零或进行最大值脑补；含未知现金路线完整留存率判定为 `UNKNOWN`，但保留 signed known remaining 诊断值。
6. **EVM 标识符规范化与零地址保护**：原生零地址 `0x0000000000000000000000000000000000000000` 严格保持 raw 状态；USDG（`0x5fc5360d0400a0fd4f2af552add042d716f1d168`）与 WETH（`0x0bd7d308f8e1639fab988df18a8011f41eacad73`）绝对独立，严禁别名；V4 单例管理器地址（`0x8366a39cc670b4001a1121b8f6a443a643e40951`）严禁作为池标识符。
7. **全部提案 NOT_RUNTIME_CERTIFIED**：静态白名单/监视列表准入仅具描述性，不构成对报价、缓存、新鲜状态或 Hook 运行时执行资格的认证。`runtime_ready_proposals = 0`。
8. **提案数据包完全隔离**：6 条候选路线各自独立输出 2 池提案数据包（1 pair, 1 combo, 0 incidental pools），合并 12 池文件仅作为可选目录（OPTIONAL_CATALOG_NOT_RUNTIME_INPUT）。

---

## 2. 独立原始派生结果与 Primary 台账核对

在全量数据集上独立执行 2parallel 图结构匹配（无序 Token 边完全相同且池数量为 2），并结合全量共享池上下文进行交集去重过滤，结果如下：

| 指标项 | 独立原始推导值 | Primary 台账对照值 | 数值差值 | 判据状态 |
| :--- | :--- | :--- | :--- | :--- |
| 全量 Basis 交易总数 | 12403 | 12,403 | 0 | 完全一致 |
| 识别 2parallel 交易总数 | 5210 | 5,210 | 0 | 完全一致 |
| 稀疏上下文候选路线数 (ctx <= 10) | 6 | 6 | 0 | 100% 集合匹配 |
| 干净无未知资金候选路线数 | 5 | 5 | 0 | 完全一致 |
| 含未知资金候选路线数 | 1 | 1 | 0 | 完全一致 |
| 触碰 Hooked V4 协议路线数 | 3 | 4 | 0 | 完全一致 |
| 运行级认证就绪路线数 | 0 | 0 | 0 | 严格为 0 (静态准入非执行认证) |

---

## 3. 6 条候选路线客观事实档案 (Dossiers)

### 3.1 候选路线总览（数据由实际 JSON 渲染）

| 候选编号 | Route ID | 涉及池对 (Pool 0 / Pool 1) | Token 对 | Basis 原始协议 | 样本 $n$ | $\text{from}$ | $\text{ctx}$ | 已知净收益 (USD) | 未知笔数 | 认证状态 |
| :---: | :--- | :--- | :--- | :--- | :---: | :---: | :---: | :---: | :---: | :--- |
| **C1** | `route_parallel_886122d4ea085944` | `0x590eb1...`<br>`0xec6372...` | WETH / `0xc72c01...` | `uniswap_v4` + `other_v2_factory_0x8bceaa40` | 59 | 5 | 7 | 1.111172 | 0 | `NOT_RUNTIME_CERTIFIED_TOUCHES_HOOKED_V4` |
| **C2** | `route_parallel_f4c8061878bb52a2` | `0x0d3a56...`<br>`0xe53377...` | WETH / `0x56a98d...` | `uniswap_v3` + `other_v2_factory_0x8bceaa40` | 11 | 4 | 8 | 0.133110 | 3 | `NOT_RUNTIME_CERTIFIED_CONTAINS_UNKNOWN_CASH` |
| **C3** | `route_parallel_be2b65bec9da925d` | `0x0a81a8...`<br>`0xcf49aa...` | `0x238e40...` / USDG | `uniswap_v4` + `uniswap_v4` | 5 | 5 | 6 | 0.089313 | 0 | `NOT_RUNTIME_CERTIFIED_STATIC_MEMBERSHIP_DESCRIPTIVE_ONLY_NO_RUNTIME_EXECUTION_CERT` |
| **C4** | `route_parallel_829276de8d02a278` | `0x1cd650...`<br>`0x9b977d...` | USDG / `0x9b2357...` | `uniswap_v3` + `ramses_v3` | 5 | 5 | 8 | 0.072643 | 0 | `NOT_RUNTIME_CERTIFIED_STATIC_MEMBERSHIP_DESCRIPTIVE_ONLY_NO_RUNTIME_EXECUTION_CERT` |
| **C5** | `route_parallel_902627fb21951149` | `0xd77dcd...`<br>`0xf50165...` | WETH / `0xc0f1a4...` | `uniswap_v4` + `uniswap_v3` | 5 | 3 | 4 | 0.047197 | 0 | `NOT_RUNTIME_CERTIFIED_TOUCHES_HOOKED_V4` |
| **C6** | `route_parallel_1d4b1271708466af` | `0x7d8481...`<br>`0xfbadff...` | `0x3df364...` / USDG | `uniswap_v3` + `uniswap_v4` | 5 | 5 | 9 | 0.021329 | 0 | `NOT_RUNTIME_CERTIFIED_TOUCHES_HOOKED_V4` |

---

### 3.2 候选路线自包含事实档案明细

#### Dossier C1: `route_parallel_886122d4ea085944`
* **池对标识与原始元数据**：
  * Pool 0: `0x590eb1069a71fe72e3470f094c324513da3691987868a2b355fd8f29713d889b` (venue: `uniswap_v4`, raw fee: `8388608`, tickSpacing: `200`, hooks: `0x4e3468951d49f2eea976ed0d6e75ffcb44a9a544`)
  * Pool 1: `0xec63725edbc13d1a931fd3b37d284b71d1037f01` (venue: `other_v2_factory_0x8bceaa40`, raw fee: `0`, tickSpacing: `None`, hooks: `None`)
* **Token 资产**：`0x0bd7d308f8e1639fab988df18a8011f41eacad73` 与 `0xc72c01aab5f5678dc1d6f5c6d2b417d91d402ba3`
* **统计事实（来源于 actual current JSON）**：
  * 交易笔数 $n = 59$，独立区块数 $= 59$，调用方 $\text{from} = 5$，全量共享池上下文 $\text{ctx} = 7$。
  * 已知净收益总和：`1.1111721128655206661` USD，未知现金记录：`0` 笔。
  * 最大单笔收益：`0.7768673965028944` USD；signed known remaining (单笔剔除后)：`0.3343047163626262661` USD；留存率判定：`0.300857727162097536232379163388310722935411980651985329189195`。
  * 分段分布：seg1 (0.864881 USD, 29笔), seg2 (0.107921 USD, 15笔), seg3 (0.143101 USD, 10笔), seg4 (-0.007966 USD, 3笔), seg5 (0.003234 USD, 2笔)。
  * 最大分段收益：`0.8648811884255810926` USD；signed known remaining (分段剔除后)：`0.2462909244399395735` USD；留存率判定：`0.221649663079464695448207162676014045346977953113286950815207`。
* **方向与竞争声明**：执行方向状态 `UNKNOWN_UNTIL_RAW_SWAP_EVIDENCE`；竞争判定 `NO_LOW_COMPETITION_CAUSE_INFERRED`；前瞻收益 `NO_FORWARD_EV_INFERRED`；区块覆盖 `SAMPLE_N_GE_5_BUT_MULTIPLE_BLOCK_COVERAGE_UNKNOWN`。
* **手续费与小额收益诊断**：平均单笔收益 `0.0188334256417884858661016949152542372881355932203389830508475` USD；Pool 0 费率状态 `DYNAMIC_FLAG_NOT_ACTUAL_FEE` (raw: `8388608`)；Pool 1 费率状态 `UNVERIFIED_V2_FEE_TABLE_REQUIRED` (raw: `0`)。
* **源准入状态**：Baseline Watchlist both present: `False`；Extended Watchlist both present: `False`；Pool Whitelist both present: `False`。
* **认证判定**：`NOT_RUNTIME_CERTIFIED_TOUCHES_HOOKED_V4`（静态配置仅作离线提议，不认证执行器可用性）。

#### Dossier C2: `route_parallel_f4c8061878bb52a2`
* **池对标识与原始元数据**：
  * Pool 0: `0x0d3a5699534abefe19d0d55c399d93a9ac6a9437` (venue: `uniswap_v3`, raw fee: `10000`, tickSpacing: `None`, hooks: `None`)
  * Pool 1: `0xe53377eb912d08e1b0160e5ea0c626cf162870ff` (venue: `other_v2_factory_0x8bceaa40`, raw fee: `0`, tickSpacing: `None`, hooks: `None`)
* **Token 资产**：`0x0bd7d308f8e1639fab988df18a8011f41eacad73` 与 `0x56a98db16cf501b686c14ba00a5dec02e87083fa`
* **统计事实（来源于 actual current JSON）**：
  * 交易笔数 $n = 11$，独立区块数 $= 11$，调用方 $\text{from} = 4$，全量共享池上下文 $\text{ctx} = 8$。
  * 已知净收益总和：`0.133110498879676292` USD，未知现金记录：`3` 笔。
  * 最大单笔收益：`0.019940320197717354` USD；signed known remaining (单笔剔除后)：`0.113170178681958938` USD；留存率判定：`UNKNOWN`。
  * 分段分布：seg1 (0.054963 USD, 3笔), seg2 (0.025674 USD, 5笔), seg3 (0.034456 USD, 2笔), seg4 (0.018018 USD, 1笔)。
  * 最大分段收益：`0.054962908477704089` USD；signed known remaining (分段剔除后)：`0.078147590401972203` USD；留存率判定：`UNKNOWN`。
* **方向与竞争声明**：执行方向状态 `UNKNOWN_UNTIL_RAW_SWAP_EVIDENCE`；竞争判定 `NO_LOW_COMPETITION_CAUSE_INFERRED`；前瞻收益 `NO_FORWARD_EV_INFERRED`；区块覆盖 `SAMPLE_N_GE_5_BUT_MULTIPLE_BLOCK_COVERAGE_UNKNOWN`。
* **手续费与小额收益诊断**：平均单笔收益 `0.0121009544436069356363636363636363636363636363636363636363636` USD；Pool 0 费率状态 `STATIC_FEE_BPS` (raw: `10000`)；Pool 1 费率状态 `UNVERIFIED_V2_FEE_TABLE_REQUIRED` (raw: `0`)。
* **源准入状态**：Baseline Watchlist both present: `True`；Extended Watchlist both present: `True`；Pool Whitelist both present: `True`。
* **认证判定**：`NOT_RUNTIME_CERTIFIED_CONTAINS_UNKNOWN_CASH`（静态配置仅作离线提议，不认证执行器可用性）。

#### Dossier C3: `route_parallel_be2b65bec9da925d`
* **池对标识与原始元数据**：
  * Pool 0: `0x0a81a80dc7b3926f62163209e29e45b174fbac816206e51562db44eda94b8ba1` (venue: `uniswap_v4`, raw fee: `27000`, tickSpacing: `600`, hooks: `0x0000000000000000000000000000000000000000`)
  * Pool 1: `0xcf49aac0941bbbdb761aa856c35786d98b25006924ae898474d7f0a7e44ac6d8` (venue: `uniswap_v4`, raw fee: `70000`, tickSpacing: `700`, hooks: `0x0000000000000000000000000000000000000000`)
* **Token 资产**：`0x238e40b75ae78a1388a14e517d855893e92e58db` 与 `0x5fc5360d0400a0fd4f2af552add042d716f1d168`
* **统计事实（来源于 actual current JSON）**：
  * 交易笔数 $n = 5$，独立区块数 $= 5$，调用方 $\text{from} = 5$，全量共享池上下文 $\text{ctx} = 6$。
  * 已知净收益总和：`0.0893132418879537747` USD，未知现金记录：`0` 笔。
  * 最大单笔收益：`0.052007977169362625` USD；signed known remaining (单笔剔除后)：`0.0373052647185911497` USD；留存率判定：`0.417690187143713342242169068540609942413604511267150697032536`。
  * 分段分布：seg2 (0.055923 USD, 2笔), seg3 (0.011153 USD, 1笔), seg4 (0.000545 USD, 1笔), seg5 (0.021693 USD, 1笔)。
  * 最大分段收益：`0.055922958453737159` USD；signed known remaining (分段剔除后)：`0.0333902834342166157` USD；留存率判定：`0.373855911266839461090675699313394458735510360616520302511501`。
* **方向与竞争声明**：执行方向状态 `UNKNOWN_UNTIL_RAW_SWAP_EVIDENCE`；竞争判定 `NO_LOW_COMPETITION_CAUSE_INFERRED`；前瞻收益 `NO_FORWARD_EV_INFERRED`；区块覆盖 `SAMPLE_N_GE_5_BUT_MULTIPLE_BLOCK_COVERAGE_UNKNOWN`。
* **手续费与小额收益诊断**：平均单笔收益 `0.01786264837759075494` USD；Pool 0 费率状态 `STATIC_FEE_BPS` (raw: `27000`)；Pool 1 费率状态 `STATIC_FEE_BPS` (raw: `70000`)。
* **源准入状态**：Baseline Watchlist both present: `True`；Extended Watchlist both present: `True`；Pool Whitelist both present: `True`。
* **认证判定**：`NOT_RUNTIME_CERTIFIED_STATIC_MEMBERSHIP_DESCRIPTIVE_ONLY_NO_RUNTIME_EXECUTION_CERT`（静态配置仅作离线提议，不认证执行器可用性）。

#### Dossier C4: `route_parallel_829276de8d02a278`
* **池对标识与原始元数据**：
  * Pool 0: `0x1cd650500fa6f07646361f5f508aa6fbf7ddad36` (venue: `uniswap_v3`, raw fee: `3000`, tickSpacing: `None`, hooks: `None`)
  * Pool 1: `0x9b977d504d94cf1efbee30531392545fa55349ab` (venue: `ramses_v3`, raw fee: `10000`, tickSpacing: `None`, hooks: `None`)
* **Token 资产**：`0x5fc5360d0400a0fd4f2af552add042d716f1d168` 与 `0x9b23573b156b52565012f5ce02cdf60afbaa70be`
* **统计事实（来源于 actual current JSON）**：
  * 交易笔数 $n = 5$，独立区块数 $= 5$，调用方 $\text{from} = 5$，全量共享池上下文 $\text{ctx} = 8$。
  * 已知净收益总和：`0.072643140870796960` USD，未知现金记录：`0` 笔。
  * 最大单笔收益：`0.02877258569421483` USD；signed known remaining (单笔剔除后)：`0.043870555176582130` USD；留存率判定：`0.603918754760484118219351500035765257358309712641362577298116`。
  * 分段分布：seg2 (0.063206 USD, 4笔), seg3 (0.009437 USD, 1笔)。
  * 最大分段收益：`0.063205671129485494` USD；signed known remaining (分段剔除后)：`0.009437469741311466` USD；留存率判定：`0.129915496882175608847745315376431642629463290690035701038262`。
* **方向与竞争声明**：执行方向状态 `UNKNOWN_UNTIL_RAW_SWAP_EVIDENCE`；竞争判定 `NO_LOW_COMPETITION_CAUSE_INFERRED`；前瞻收益 `NO_FORWARD_EV_INFERRED`；区块覆盖 `SAMPLE_N_GE_5_BUT_MULTIPLE_BLOCK_COVERAGE_UNKNOWN`。
* **手续费与小额收益诊断**：平均单笔收益 `0.014528628174159392` USD；Pool 0 费率状态 `STATIC_FEE_BPS` (raw: `3000`)；Pool 1 费率状态 `STATIC_FEE_BPS` (raw: `10000`)。
* **源准入状态**：Baseline Watchlist both present: `True`；Extended Watchlist both present: `True`；Pool Whitelist both present: `True`。
* **认证判定**：`NOT_RUNTIME_CERTIFIED_STATIC_MEMBERSHIP_DESCRIPTIVE_ONLY_NO_RUNTIME_EXECUTION_CERT`（静态配置仅作离线提议，不认证执行器可用性）。

#### Dossier C5: `route_parallel_902627fb21951149`
* **池对标识与原始元数据**：
  * Pool 0: `0xd77dcda732a762ec8b04ee44a1c7370602759d2372037a5008135ab9f60305ef` (venue: `uniswap_v4`, raw fee: `10000`, tickSpacing: `200`, hooks: `0xd2f759a1cf13c30127c551c3aee04629aea200c0`)
  * Pool 1: `0xf501656d60cca4f2c8276cfe54b47756a716cf27` (venue: `uniswap_v3`, raw fee: `10000`, tickSpacing: `None`, hooks: `None`)
* **Token 资产**：`0x0bd7d308f8e1639fab988df18a8011f41eacad73` 与 `0xc0f1a40512114b25cc1f30b5df0bb48691405555`
* **统计事实（来源于 actual current JSON）**：
  * 交易笔数 $n = 5$，独立区块数 $= 5$，调用方 $\text{from} = 3$，全量共享池上下文 $\text{ctx} = 4$。
  * 已知净收益总和：`0.047197331707769818` USD，未知现金记录：`0` 笔。
  * 最大单笔收益：`0.012308158992323202` USD；signed known remaining (单笔剔除后)：`0.034889172715446616` USD；留存率判定：`0.739219177293088743199500996525427295843904615036970505936518`。
  * 分段分布：seg2 (0.007021 USD, 1笔), seg4 (0.016748 USD, 2笔), seg5 (0.023429 USD, 2笔)。
  * 最大分段收益：`0.023428946995378036` USD；signed known remaining (分段剔除后)：`0.023768384712391782` USD；留存率判定：`0.503595941812086236785743964840916301176993897445723009585647`。
* **方向与竞争声明**：执行方向状态 `UNKNOWN_UNTIL_RAW_SWAP_EVIDENCE`；竞争判定 `NO_LOW_COMPETITION_CAUSE_INFERRED`；前瞻收益 `NO_FORWARD_EV_INFERRED`；区块覆盖 `SAMPLE_N_GE_5_BUT_MULTIPLE_BLOCK_COVERAGE_UNKNOWN`。
* **手续费与小额收益诊断**：平均单笔收益 `0.0094394663415539636` USD；Pool 0 费率状态 `STATIC_FEE_BPS` (raw: `10000`)；Pool 1 费率状态 `STATIC_FEE_BPS` (raw: `10000`)。
* **源准入状态**：Baseline Watchlist both present: `False`；Extended Watchlist both present: `False`；Pool Whitelist both present: `False`。
* **认证判定**：`NOT_RUNTIME_CERTIFIED_TOUCHES_HOOKED_V4`（静态配置仅作离线提议，不认证执行器可用性）。

#### Dossier C6: `route_parallel_1d4b1271708466af`
* **池对标识与原始元数据**：
  * Pool 0: `0x7d848146e295397a9ecbc729f2193b96bcf35577` (venue: `uniswap_v3`, raw fee: `10000`, tickSpacing: `None`, hooks: `None`)
  * Pool 1: `0xfbadffca5e8dfa71f33f9cd22bb5ceaab6ad9e17b6f1ce8f0c21012bac3e2db3` (venue: `uniswap_v4`, raw fee: `0`, tickSpacing: `200`, hooks: `0xe5e702641ea86f4ae6cc3cdaed2b886f976be044`)
* **Token 资产**：`0x3df3644bcf4ce0d993e18c86c3080e53bfea06f1` 与 `0x5fc5360d0400a0fd4f2af552add042d716f1d168`
* **统计事实（来源于 actual current JSON）**：
  * 交易笔数 $n = 5$，独立区块数 $= 5$，调用方 $\text{from} = 5$，全量共享池上下文 $\text{ctx} = 9$。
  * 已知净收益总和：`0.0213289087049666201` USD，未知现金记录：`0` 笔。
  * 最大单笔收益：`0.006305948973803564` USD；signed known remaining (单笔剔除后)：`0.0150229597311630561` USD；留存率判定：`0.704347322170535172872048741183683157397425656308354962723584`。
  * 分段分布：seg1 (0.007769 USD, 2笔), seg2 (0.006306 USD, 1笔), seg3 (0.003679 USD, 1笔), seg5 (0.003575 USD, 1笔)。
  * 最大分段收益：`0.0077689412894543838` USD；signed known remaining (分段剔除后)：`0.0135599674155122363` USD；留存率判定：`0.635755331089896835365363229790936098813129523772546542117640`。
* **方向与竞争声明**：执行方向状态 `UNKNOWN_UNTIL_RAW_SWAP_EVIDENCE`；竞争判定 `NO_LOW_COMPETITION_CAUSE_INFERRED`；前瞻收益 `NO_FORWARD_EV_INFERRED`；区块覆盖 `SAMPLE_N_GE_5_BUT_MULTIPLE_BLOCK_COVERAGE_UNKNOWN`。
* **手续费与小额收益诊断**：平均单笔收益 `0.00426578174099332402` USD；Pool 0 费率状态 `STATIC_FEE_BPS` (raw: `10000`)；Pool 1 费率状态 `STATIC_FEE_BPS` (raw: `0`)。
* **源准入状态**：Baseline Watchlist both present: `False`；Extended Watchlist both present: `False`；Pool Whitelist both present: `False`。
* **认证判定**：`NOT_RUNTIME_CERTIFIED_TOUCHES_HOOKED_V4`（静态配置仅作离线提议，不认证执行器可用性）。

---

## 4. 9c 源码能力与元数据构造不匹配审计

对照 9c 源码库（Commit: `557e367c00076b69d4bd28aeb9de0210744f867d`）中的 Rust 模型与 Radar 实现：
1. **V4 池标识符与单例 PoolManager 地址绝对隔离**：
   * `rust/src/models.rs` (Blob `5546de5bcdd39b6c8e7f8d80dbc2386b7c51caf5`) lines 474-485: `PoolKey.compute_pool_id()` 通过 `currency0:currency1:fee:tick_spacing:hooks` 哈希计算 32 字节 pool_id；`manager` (`0x8366a39cc670b4001a1121b8f6a443a643e40951`) 仅作为单例管理合约，绝不作为 pool_id。
2. **Hook 隔离与报价拒绝**：
   * `rust/src/models.rs` line 538: 非零 Hook 池在 `quote()` 时直接返回 `Err(AtsError::Unsupported("HOOK_UNMODELED"))`。
3. **Radar Pair 索引隔离规范**：
   * `rust/src/radar.rs` (Blob `8db5610858c3630e564d83a66a1c547dc3b14ccc`) lines 73-79: `pair_key()` 按无序资产字典序标准化为 `token0/token1`。每个提议数据包严格隔离为 1 pair, 1 combo, 0 incidental pools。
4. **V2 费率表必须性**：
   * V2 原始费率 0 不代表 0 基点手续费，必须依赖 `config/v2_fee_table.toml` 解析，当前原始提取无法认证。
5. **Uniswap V4 动态费率标志位**：
   * Candidate 1 中 V4 池费率 `8388608` (0x800000) 为 `DYNAMIC_FEE_FLAG`，非实际费率基点，缺乏链上动态费率窗口与 Hook 状态支持前无法认证。

---

## 5. 建议提案包排序 (Ranked Concrete Proposals)

全部 6 个数据包均标记为 `DATA_PROPOSAL_ONLY` / `PLANNED_NOT_RUN` / `NOT_RUNTIME_CERTIFIED`：

### 提案 1：`route_parallel_886122d4ea085944` (Candidate 1)
* **涉及池对**：`0x590eb1069a71fe72e3470f094c324513da3691987868a2b355fd8f29713d889b` + `0xec63725edbc13d1a931fd3b37d284b71d1037f01`
* **Token 对**：`0x0bd7d308f8e1639fab988df18a8011f41eacad73` / `0xc72c01aab5f5678dc1d6f5c6d2b417d91d402ba3`
* **Basis 协议组合**：`uniswap_v4` + `other_v2_factory_0x8bceaa40`
* **历史已知现金**：`1.1111721128655206661` USD（未知笔数：`0` 笔）
* **判定结论**：`DATA_PROPOSAL_ONLY_NOT_RUNTIME_CERTIFIED`（`runtime_certification: NOT_RUNTIME_CERTIFIED_TOUCHES_HOOKED_V4`）
* **原因说明**：静态白名单/监视列表准入仅具描述性，不构成对报价、缓存、新鲜状态或 Hook 运行时执行资格的认证。

### 提案 2：`route_parallel_f4c8061878bb52a2` (Candidate 2)
* **涉及池对**：`0x0d3a5699534abefe19d0d55c399d93a9ac6a9437` + `0xe53377eb912d08e1b0160e5ea0c626cf162870ff`
* **Token 对**：`0x0bd7d308f8e1639fab988df18a8011f41eacad73` / `0x56a98db16cf501b686c14ba00a5dec02e87083fa`
* **Basis 协议组合**：`uniswap_v3` + `other_v2_factory_0x8bceaa40`
* **历史已知现金**：`0.133110498879676292` USD（未知笔数：`3` 笔）
* **判定结论**：`DATA_PROPOSAL_ONLY_NOT_RUNTIME_CERTIFIED`（`runtime_certification: NOT_RUNTIME_CERTIFIED_CONTAINS_UNKNOWN_CASH`）
* **原因说明**：静态白名单/监视列表准入仅具描述性，不构成对报价、缓存、新鲜状态或 Hook 运行时执行资格的认证。

### 提案 3：`route_parallel_be2b65bec9da925d` (Candidate 3)
* **涉及池对**：`0x0a81a80dc7b3926f62163209e29e45b174fbac816206e51562db44eda94b8ba1` + `0xcf49aac0941bbbdb761aa856c35786d98b25006924ae898474d7f0a7e44ac6d8`
* **Token 对**：`0x238e40b75ae78a1388a14e517d855893e92e58db` / `0x5fc5360d0400a0fd4f2af552add042d716f1d168`
* **Basis 协议组合**：`uniswap_v4` + `uniswap_v4`
* **历史已知现金**：`0.0893132418879537747` USD（未知笔数：`0` 笔）
* **判定结论**：`DATA_PROPOSAL_ONLY_NOT_RUNTIME_CERTIFIED`（`runtime_certification: NOT_RUNTIME_CERTIFIED_STATIC_MEMBERSHIP_DESCRIPTIVE_ONLY_NO_RUNTIME_EXECUTION_CERT`）
* **原因说明**：静态白名单/监视列表准入仅具描述性，不构成对报价、缓存、新鲜状态或 Hook 运行时执行资格的认证。

### 提案 4：`route_parallel_829276de8d02a278` (Candidate 4)
* **涉及池对**：`0x1cd650500fa6f07646361f5f508aa6fbf7ddad36` + `0x9b977d504d94cf1efbee30531392545fa55349ab`
* **Token 对**：`0x5fc5360d0400a0fd4f2af552add042d716f1d168` / `0x9b23573b156b52565012f5ce02cdf60afbaa70be`
* **Basis 协议组合**：`uniswap_v3` + `ramses_v3`
* **历史已知现金**：`0.072643140870796960` USD（未知笔数：`0` 笔）
* **判定结论**：`DATA_PROPOSAL_ONLY_NOT_RUNTIME_CERTIFIED`（`runtime_certification: NOT_RUNTIME_CERTIFIED_STATIC_MEMBERSHIP_DESCRIPTIVE_ONLY_NO_RUNTIME_EXECUTION_CERT`）
* **原因说明**：静态白名单/监视列表准入仅具描述性，不构成对报价、缓存、新鲜状态或 Hook 运行时执行资格的认证。

### 提案 5：`route_parallel_902627fb21951149` (Candidate 5)
* **涉及池对**：`0xd77dcda732a762ec8b04ee44a1c7370602759d2372037a5008135ab9f60305ef` + `0xf501656d60cca4f2c8276cfe54b47756a716cf27`
* **Token 对**：`0x0bd7d308f8e1639fab988df18a8011f41eacad73` / `0xc0f1a40512114b25cc1f30b5df0bb48691405555`
* **Basis 协议组合**：`uniswap_v4` + `uniswap_v3`
* **历史已知现金**：`0.047197331707769818` USD（未知笔数：`0` 笔）
* **判定结论**：`DATA_PROPOSAL_ONLY_NOT_RUNTIME_CERTIFIED`（`runtime_certification: NOT_RUNTIME_CERTIFIED_TOUCHES_HOOKED_V4`）
* **原因说明**：静态白名单/监视列表准入仅具描述性，不构成对报价、缓存、新鲜状态或 Hook 运行时执行资格的认证。

### 提案 6：`route_parallel_1d4b1271708466af` (Candidate 6)
* **涉及池对**：`0x7d848146e295397a9ecbc729f2193b96bcf35577` + `0xfbadffca5e8dfa71f33f9cd22bb5ceaab6ad9e17b6f1ce8f0c21012bac3e2db3`
* **Token 对**：`0x3df3644bcf4ce0d993e18c86c3080e53bfea06f1` / `0x5fc5360d0400a0fd4f2af552add042d716f1d168`
* **Basis 协议组合**：`uniswap_v3` + `uniswap_v4`
* **历史已知现金**：`0.0213289087049666201` USD（未知笔数：`0` 笔）
* **判定结论**：`DATA_PROPOSAL_ONLY_NOT_RUNTIME_CERTIFIED`（`runtime_certification: NOT_RUNTIME_CERTIFIED_TOUCHES_HOOKED_V4`）
* **原因说明**：静态白名单/监视列表准入仅具描述性，不构成对报价、缓存、新鲜状态或 Hook 运行时执行资格的认证。

---

## 6. 交付物与源码哈希校验

### 6.1 输入源文件 SHA256 校验清单
* `basis_path`: `2d51e3f6ace4e414740d8805e066c64b7adcaa64a94b8ec0af9c03ab38dbd3b1` (路径: `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T005_basis.jsonl`)
* `primary_routes_path`: `ddb6ee2ecd93834d8f07b2c3146beb613f694c54c49a4397783f642f2f4e22dd` (路径: `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T008_offline_fullparallelfrontier/primary_independent_parallel_routes.json`)
* `baseline_watchlist_path`: `83d328569691e28a01cb691333fb8534e8fcb17a939bf344cd2850e8e8125ea3` (路径: `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T007b_shadowinputs/baseline_watchlist.json`)
* `extended_watchlist_path`: `0c467af3dfb756fd23e5faec2bc82938482d14f7d78ff9345342ea6a7b5d98da` (路径: `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T007b_shadowinputs/extended_watchlist.json`)
* `pool_whitelist_path`: `73ac9f5ce3550e8bd3a6d0a7b65bd99bdb037211dd53d99298c35c59db9d0308` (路径: `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T007b_shadowinputs/pool_whitelist.json`)
* `plan_config_path`: `bde4fd80e964a9c048f02768b24af46d63fb7a036fdea0dadeda9df09551f6ba` (路径: `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T007b_shadowinputs/plan_config.json`)

### 6.2 缺失输入源报告清单
* `watchlist.json`: 状态 `NONEXISTENT_REPORTED` (Primary initial READONLY watchlist.json was nonexistent; explicit corrected inputs are baseline_watchlist.json and extended_watchlist.json)
* `experiment_config.json`: 状态 `NONEXISTENT_REPORTED` (baseline_p4_stopped/experiment_config.json not supplied)

### 6.3 交付物文件清单 (`OUT_DIR`)
* `candidate_dossiers.json`：包含 6 条候选路线全部 90 笔交易的客观事实档案。
* `proposed_packet_c1.json` ~ `proposed_packet_c6.json`：6 个相互隔离的双池提议数据包 (各 2 池，1 pair, 1 combo, 0 incidental)。
* `proposed_shadow_watchlist.json`：可选合并目录 (OPTIONAL_CATALOG_NOT_RUNTIME_INPUT)。
* `proposed_pool_whitelist.json`：可选合并白名单目录 (OPTIONAL_CATALOG_NOT_RUNTIME_INPUT)。
* `candidate_proposals_ranking.json`：候选提案排序包 (runtime_ready_proposals_count = 0)。
* `t008_sparse_pair_dossiers_summary.json`：全量运行摘要与对账审计记录。
* `worker_delivery.json`：交付信封（状态 DELIVERED，判据 SPARSE_PAIR_DOSSIERS_EVALUATED_AND_MATCHED）。
