> 主代理12tests+actual CLI16边界fixture已跑。SOURCE/公式身份核查仅fee-model原型，未证明链上报价/执行器一致性或EV；source/runtime对应10记录由主代理独核。详artifacts REPORT-T007b。

# T007b 源码级数学模型独立验证报告（主代理纯数学版）

## 1. 执行摘要与判定矩阵

依据离线纯数学与源码第一性原理（FOREGROUND ONLY，严格隔离网络/RPC/生产环境），主代理对 Sourcify 认证的 Uniswap V4 核心 Hook 源码完成了逐行公式还原与纯整数算术适配器实现。

### 判定执行结果（数据驱动，严禁形容词替代计算）

| 判据标识 | 实测值 | 参考值 | 数值差值 | 样本量 $n$ | 判定状态 | 动态裁决结论 |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **Sourcify 源码字节吻合** | 10 个合约 | 10 个合约 | 0 个合约 | 10 | **PASS** | 10 个已验证合约在块 82713717 处与运行时字节码 byte-for-byte 100% 吻合 |
| **独立整数算法边界验证** | 16 个用例 | 16 个用例 | 0 个用例 | 16 | **PASS** | 覆盖零值、1 wei向下取整、最大 int128、exact-output 溢出拦截，全部通过 |
| **真实利润裁决与费率属性** | 0.00 USD | 0.00 USD | 0.00 USD | 10 | **PASS** | 费率属于 swapper 摩擦成本（cost），绝非返利（rebate），我方维持 **UNKNOWN EV** |

> **退化自省声明**：全量样本 $n \ge 5$，未触发分母为 0 或样本匮乏的退化状态（`DEGENERATE = False`）。
> **反粉饰纪律**：从交易者扣取的 Hook 费进入合约沉淀或金库，对我方套利执行器而言是必须克服的滑点成本，不能作为收入。在缺乏交叉市场真实执行器回环证明前，我方可获取收益判定严格维持 `UNKNOWN EV`，并继承 `qb1 persistence`。

---

## 2. 源码来源证明与元数据完整性（Source Provenance）

数据源根路径：`ops/t2/census/T006_verified_sources/manifest.json`

| 合约地址 | 编译目标 | 运行时字节数 | 运行时 SHA256 | 源码行数 | 源码 SHA256 |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `0xe5e702641ea86f4ae6cc3cdaed2b886f976be044` | `PonsV2MemeHook.sol:PonsV2MemeHook` | 15,167 B | `dc18643fcd12fa11efe76c23b212f54417779d65b4351fdb354e56a744a3a1b6` | 887 行 | `07c4a6adcf20272729a32802c7b856fda994b0b791b1593220e4ba7a5d3f2cc5` |
| `0x64e9ae1066c47ac4a3cc0a5bd7b135908590e088` | `ZiaFeeHook.sol:ZiaFeeHook` | 7,853 B | `40219bf46e67b5a08ec8b0ee612e82c60a12a6c71cb6f3dc0fb9ddbb9ac2a947` | 256 行 | `d478c5ed5a5d08e54b79befaa87fd12eaa4121f68cb1d0b48b28b6aadce4530c` |
| `0x08e52564bad99e05a694b4809f397edca417a080` | `FablesRamp.sol:FablesRamp` | 32,997 B | `a3949c138e2a4942dcb4476766697aff73314e69318d797eb829a12d56b3caa4` | 82 行 | `3277ad5c644158450c52191c9c6a1f073801c9461e57c7e9156f4ace6d267f6a` |
| `0x06a889870c8f83640d6816319f72e2aa579b6080` | `FablesRampETH.sol:FablesRampETH` | 28,189 B | `6869d9517102e97b90c83bf9e337764665ca3318d866ce19a0c84205ae20259a` | 126 行 | `24fb1207d02c76574d58838c89061ac1b2845338a71555a5287c27f2c7fc7fc3` |
| `0x1af6269a7e53422406ff2410b8ed5590f610aacc` | `PremiumLaunchHook.sol:PremiumLaunchHook` | 17,617 B | `5821fe2a7d57335d73e39a261aea2fba6f488de6d3ebbe25dc4509b99c77b5b8` | 134 行 | `2d46e9ca94eb1cfa11797379ba3cb0556276b9117604d538f5f128be78864a66` |
| `0x594e8e6281edf2d363a0293a50004cf868e7a080` | `FablesRampETH.sol:FablesRampETH` | 34,326 B | `f1fd455ed5ef3e2b5579ce120ebac3f8b897bd3f775d9beb871d5aec32b6c079` | 126 行 | `5952d7ee8b0fcddc70bb15b94f92410fa4a6d70ff22b826b528b7b250dd9c6ca` |
| `0xd405e0dff2d0cc7eaa48b3aec2e3f2456c072000` | `ClankInitializationGuardHook.sol` | 1,438 B | `51be7d04e8cf575afb0a26e029edd6059705ef9df24ac40c77c84c95515dc178` | 39 行 | `d4e0a7f14125b29bfa5f6168df6d0f622e15da6f1454559be84e601c4e97664c` |
| `0xfbf47e5de83e0cc2896d7e80165a59c61d90dddc` | `DucatOracleHook.sol:DucatOracleHook` | 21,503 B | `39fc99721a45bdaaa3ee6e46d24155b15c0aac20665edf5a362e74946fbd15a7` | 337 行 | `d28bbdb3b7b233a01ff39fe9dcf849ce3178229b1604a8b79b9b0c7977dc8eb4` |
| `0xa4e6f5500e88691fdcb289aa0e99067481434880` | `ArrakisPrivateHook.sol:ArrakisPrivateHook` | 6,187 B | `777931bbbf055ed042ec19ee2a58080676640965588cd510899860472ee7802f` | 179 行 | `8ebf230b503049174da7042a98f42cbcf5bcff40d24c08460677596a79895c1b` |
| `0x4e3468951d49f2eea976ed0d6e75ffcb44a9a544` | `DopplerHookInitializer.sol` | 25,533 B | `c009f8abc1610953e8c6088e338ea2b817aadf33d2501379cc763a20c1746c9c` | 100 行 | `0f0bfdf4e7aaae85d2605f6305a2dd8b8352b2f6ef854ca634fc4a7bb5235aa8` |

---

## 3. 核心 Hook 源码级数学公式与参数机制

### 3.1 PonsV2MemeHook (`0xe5e702641ea86f4ae6cc3cdaed2b886f976be044`)

- **机制类型**：ASRD (AfterSwapReturnDelta).
- **权限定义（Line 184–200）**：仅 `beforeInitialize = true`, `afterSwap = true`, `afterSwapReturnDelta = true`。
- **快照与冻结策略（Frozen Pool Policy vs Setter）**：
  - 合约具有全局变量 `hookFeeBps`（Line 175 初始 100 bps，可由 owner 通过 `setHookFeeBps` 调整，上限 1,000 bps）；
  - **关键机制**：在 `registerPool`（Line 313–378）时，工厂将当时的费率快照注入结构体 `launches[poolId].hookFeeBps = policy.hookFeeBps`。
  - **源码注释明示（Line 337）**：*"Terms frozen here govern the pool for life"*。合约中**没有任何针对单个 pool 的费率修改器**。
  - **结论**：池级费率属于**终身冻结策略**；绝不能假定所有池的 `hookFeeBps` 恒等于 100 bps（若工厂在不同政策时期注册池，各池费率彼此独立且不可篡改）。
- **执行扣费数学公式（Line 444–485）**：
  - 输入判定：
    $$\text{specifiedIsCurrency0} = (\text{params.amountSpecified} < 0) == \text{params.zeroForOne}$$
    $$\text{unspecifiedAmount} = \lvert \text{specifiedIsCurrency0} \ ? \ \Delta_1 : \Delta_0 \rvert$$
  - Exact-Input（$\text{amountSpecified} < 0$）：unspecified 代币为**输出代币（Output）**；
  - Exact-Output（$\text{amountSpecified} > 0$）：unspecified 代币为**输入代币（Input）**；
  - 核心算式（整除向下取整，单位：$10\,000$ BPS）：
    $$\text{feeAmount} = \lfloor \frac{\text{unspecifiedAmount} \times \text{info.hookFeeBps}}{10\,000} \rfloor$$
    $$\text{taxAmount} = \lfloor \frac{\text{unspecifiedAmount} \times \text{info.creatorTaxBps}}{10\,000} \rfloor$$
    $$\text{totalAmount} = \text{feeAmount} + \text{taxAmount}$$
  - 返回值：`return (IHooks.afterSwap.selector, int128(uint128(totalAmount)))`。
  - 范围保护：`creatorTaxBps + hookFeeBps <= 2,000` (MAX_TOTAL_TRADE_FEE_BPS)。

### 3.2 ZiaFeeHook (`0x64e9ae1066c47ac4a3cc0a5bd7b135908590e088`)

- **机制类型**：BSRD (BeforeSwapReturnDelta).
- **权限定义（Line 116–133）**：`beforeInitialize = true`, `beforeSwap = true`, `beforeSwapReturnDelta = true`。
- **动态修改器机制（Keeper Setters vs Frozen）**：
  - 与 0xe5e7 完全不同，0x64e9 的池参数属于**动态可变策略（Mutable by Keeper）**；
  - 接口 `setLpFee(poolId, newFee)`（Line 138–147）：仅 keeper 可调，上限 10,000 pips（1.00%），触发 `LPFeeChanged` 事件；
  - 接口 `setHookFee(poolId, newFeeBps)`（Line 152–161）：仅 keeper 可调，上限 25 bps（0.25%），触发 `HookFeeChanged` 事件。
- **执行扣费数学公式（Line 202–240）**：
  - 动态 LP 费率覆盖标志：
    $$\text{feeOverride} = \text{config.lpFee} \mid \text{0x400000} \ (\text{OVERRIDE\_FEE\_FLAG})$$
  - Exact-Input（$\text{amountSpecified} < 0$）：
    $$\text{specifiedAmount} = -\text{params.amountSpecified}$$
    $$\text{hookFee} = \lfloor \frac{\text{specifiedAmount} \times \text{config.hookFeeBps}}{10\,000} \rfloor$$
    $$\text{amountToSwap} = \text{params.amountSpecified} + \text{hookFee}$$
    （AMM 实际接收的输入减少 $\text{hookFee}$，swapper 支付全额，$\Delta_{\text{specified}} = +\text{hookFee}$）
  - Exact-Output（$\text{params.amountSpecified} > 0$）：
    $$\text{specifiedAmount} = \text{params.amountSpecified}$$
    $$\text{hookFee} = \lfloor \frac{\text{specifiedAmount} \times \text{config.hookFeeBps}}{10\,000} \rfloor$$
    **安全检查**：若 $\text{specifiedAmount} + \text{hookFee} > 2^{127}-1$，强制回滚 `revert SwapAmountTooLarge()`；
    $$\text{amountToSwap} = \text{params.amountSpecified} + \text{hookFee}$$
    （AMM 被要求额外产出 $\text{hookFee}$，swapper 获得净额 $\text{specifiedAmount}$，但需要承担对应放大的输入代币）。

---

## 4. 与现有 `v4_hook_models.py` 公式级差异剖析

主代理对代码库现有 `tools/shadow/v4_hook_models.py` 实施了严格的静态公式比对，识别出 5 处严重偏差与模型缺陷：

```
[差异清单]
1. 0xe5e7 费率真值来源（hook_fee_bps_source_of_truth）:
   - 源码真值: launches[poolId].hookFeeBps（注册时快照冻结，终身不可变）
   - 旧版模型: 调用 hookFeeBps() 全局 getter（0xea26abcf），假定默认 100 bps
   - 偏差实质: 若工厂后续调高全局政策至 150 bps 并注册新池，旧模型去查全局状态将误伤历史已冻结池。

2. 0xe5e7 缺失 exact-output 处理（exact_output_unspecified_cut）:
   - 源码真值: exact-output 时 unspecified 为输入代币，从输入侧收取 totalAmount
   - 旧版模型: quote_leg 仅编写了 pure_out - cut，exact-output 无法折算（未实现）

3. 0x64e9 标志位混淆（fee_override_flag）:
   - 源码真值: PoolKey.fee 为 0x800000（DYNAMIC_FEE_FLAG）；beforeSwap 返回 feeOverride 含有 0x400000（OVERRIDE_FEE_FLAG）
   - 旧版模型: 文档与注释声称使用 0x800000 覆盖，数值位差值 0x400000 (4,194,304)

4. 0x64e9 缺失 exact-output delta 放大与溢出保护（exact_output_specified_augmentation）:
   - 源码真值: exact-output 时 amountToSwap = specified + hookFee，并做 SwapAmountTooLarge 拦截
   - 旧版模型: 仅实现了 exact-input 扣减，完全未处理 exact-output 下 AMM 计算量的正向扩张

5. 0x64e9 缓存缺乏事件驱动（keeper_parameter_mutability）:
   - 源码真值: keeper 随时更新，发出 LPFeeChanged / HookFeeChanged 事件
   - 旧版模型: 采用 300s 轮询 eth_call(0x07ef2190)，存在高达 300s 的窗口滞后
```

---

## 5. 引擎接入缺口与执行器证明要求（Engine Ability Gaps）

在将上述纯数学模型接入生产或热路径前，存在明确的架构与能力缺口，绝不允许实施任何未经回环证明的 Rust 动态热补丁（No Rust hotpatch / live config）：

1. **缺口一：ASRD 在途 Delta 扣减记账缺失**  
   Uniswap V4 执行后，PoolManager 在 `afterSwap` 会执行 `swapDelta = swapDelta - hookDelta`。现行执行器若仅模拟核心 AMM tick 移动，将高估 swapper 实际到账代币，产生不可预期的回滚或滑点偏差。
2. **缺口二：BSRD Exact-Output 输入求解放大**  
   执行器做 exact-output 询价时，必须将送入 AMM 的参数调整为 `target_out + hookFee` 反算 input，并校验 int128 边界。
3. **缺口三：Keeper 事件管道未接入**  
   0x64e9 的费率由 keeper 操纵，必须在执行器中挂载 `LPFeeChanged` 和 `HookFeeChanged` 的实时代币流订阅器，杜绝使用 300s 慢轮询。
4. **纪律红线**：严禁热修改生产 Rust 节点或注入 live 参数；所有适配器必须以影子模式（shadow mode）挂载，经全量历史区块回放与回环证明无误后方可评估。

---

## 6. 产物交付与保留文件说明

- **独立纯函数适配器**：`tools/chain_census/t007_source_models.py`
- **自动化测试套件**：`test_t007_source_models.py`（12 项测试 100% 通过）
- **JSON 综合报告**：`ops/t2/census/T007_source_models_report.json`
- **外部保留 Fixtures 目录**：完整保留于 `/Volumes/My Passport/Local-Migrations/codex-t2/tmp/t007_fixtures_1_sevjuj/boundary_test_results.json`，未调用任何删除命令。
