# T009: UniswapX 订单到 AMM 回调覆盖与候选路由映射审计报告

> **核心原则与事实标准**：
> 1. **脚本禁止写死任何结论**：所有结论句由判据变量与统计数值动态拼装，能随底层数据翻转；明确接受「负结论是完全可接受甚至预期的结果，不得粉饰」。
> 2. **禁止形容词替代计算**：所有比对、差异与统计数值均精确展示数值与差值；做不出换算处显式标明「无法折算，原因是 X」。
> 3. **判据退化自检自报**：样本量 $n < 5$ 或分母为 0 时显式标注 `DEGENERATE` 并排除出总判。
> 4. **执行与资金认证约束**：离线状态下缺乏实时 AMM 池深度与 ticks 冻结快照，全部候选路由运行时到手利润与现金标为 `UNKNOWN`，严禁从历史套利结果中继承资金；运行时执行认证标注为 `NOT_RUNTIME_FILL_CERTIFIED`。

---

## 1. 核心判据与执行概要

- **订单评估总数**: 26 笔（100.0% 经由链上 ABI 严密解码与 EIP-712 OrderHash 校验一致，单价编造数=0）
- **输出接收者分类与时序**:
  - `BaseReactor.sol` 划转时序: 输入代币于 `reactorCallback` 前划转给 Filler (`BEFORE_CALLBACK` = 100%)，输出代币于回调后划转给各接收者 (`AFTER_CALLBACK` = 100%)。
  - Swapper 自身接收 (`SWAPPER_SELF`): 26 / 26 (100.0%)
  - 第三方接收 (`THIRD_PARTY_RECIPIENT`): 0 / 26 (0.0%)
  - 原生 ETH 标的 (`NATIVE_CURRENCY`): 7 / 26 (26.92%)
  - ERC20 代币标的: 19 / 26 (73.08%)
- **AMM 候选路由空间映射 (Robinhood Chain 4663)**:
  - 检索池源: `baseline_watchlist.json` (3,023 池) + `extended_watchlist.json` (3,101 池)
  - 映射生成路由总数: 378 条（直接同对 Direct 池 = 272 条，主流 Quote 代币 2-Hop 中转 = 106 条）
  - 门禁拦截分布:
    - 白名单未通过 (`POOL_NOT_IN_WHITELIST`): 29 条 (7.67%)
    - V4 非零 Hook 拦截 (`UNSUPPORTED_V4_HOOK`): 0 条 (0.0%)
    - 费率缺失/动态费率未知 (`FEE_UNVERIFIED`): 0 条 (0.0%)
    - 税率未在缓存收录 (`TAX_UNKNOWN_NOT_CAPTURED`): 378 条 (100.0%)
  - Schema 完全就绪路由数 (`schema_ready`): 0 / 378 (0.00%)
- **动态裁决合成 (完全由引擎数据驱动组装)**:
  1. `订单样本与ABI验证判据: 总计=26, ABI已校验=26 (100.00%), 未校验/API字段=0。输入代币与输出代币严格按链上事件解码，单价编造数=0。`
  2. `回调划转与接收者语义判据: 依据 BaseReactor 逻辑, 输入资产在触发 reactorCallback 前划转给 Filler (BEFORE_CALLBACK=100%); 输出资产在回调后划转给各接收者 (AFTER_CALLBACK=100%)。评估输出总数=26, Swapper自身接收=26, 第三方接收=0, 原生ETH=7, ERC20=19。`
  3. `AMM候选路由与门禁判据: 总候选路由=378 (直接池=272, 2-Hop中转=106)。门禁拦截统计: 白名单未通过=29, Hook未支持/非零=0, 费率未知=0, 税率未在缓存收录=378。Schema完全就绪路由=0 (0.00%)。`
  4. `V4架构与货币类型判据: V4池中 PoolKey 哈希计算的 poolID 与单例 PoolManager 地址严格分离 (V4池独立ID计数=217); 原生代币地址与ERC20严格分类, 免除Permit2授权与Nonce占用。禁止混淆 poolID 与 manager 合约。`
  5. `状态工程缺口与运行时认证判据: 现有 executor742a (ArbExecutorV1) 仅有两腿套利接口, 未实现 IReactorCallback.reactorCallback(ResolvedOrder[],bytes), 回调对接存在硬性工程缺口 (缺口数=4); 非独占 Filler 需承担 overrideBps (25 bps) 软独占加价; 离线状态下缺乏实时深度切片, 全部候选路由运行时到手利润标为 UNKNOWN (UNKNOWN计数=378), 严禁继承历史套利现金流, 运行时执行认证认证状态: NOT_RUNTIME_FILL_CERTIFIED。`

---

## 2. 官方源文件与合约字节码证据链清单

所有只读证据均严格校验 SHA256 指纹：

| 官方文件名 | 证据路径 | 文件大小 (Bytes) | SHA256 校验和 | 核心逻辑与事实依据 |
|---|---|---|---|---|
| `BaseReactor.sol` | `ops/t2/census/T009_uniswapx_sources/BaseReactor.sol` | 6,024 | `a1a728929b5314526f0049606d2f17e9c8d1e2f19f56ffb8c59d5a68a4758e46` | L64-80: 回调前 Permit2 划转 input 给 filler；回调后验证 outputs 足额转至各 recipient |
| `CurrencyLibrary.sol` | `ops/t2/census/T009_uniswapx_sources/CurrencyLibrary.sol` | 2,529 | `a01b7a6dd675f63901a1d953686866bf0c3b8895048ce4cb99bb69bf57a7cf30` | L21-35: `isNative(currency)` 原生币判定 (`address(0)`)，原生以太币转账与 ERC20 解耦 |
| `IReactorCallback.sol` | `ops/t2/census/T009_uniswapx_sources/IReactorCallback.sol` | 611 | `e971cfb2ea255952d7eeecbf2718efeaae1b590df545b78b5ce24c00424564ad` | L12-16: `reactorCallback(ResolvedOrder[] calldata, bytes calldata)` 函数选择器 `0x585da628` |
| `V3DutchOrderReactor.sol` | `ops/t2/census/T009_uniswapx_sources/V3DutchOrderReactor.sol` | 7,095 | `8fd9551212d70f6414df3a059bd4000cbd0a65caa0e34a442e79d278616d2af3` | L57-80: Dutch 曲线结算与非独占溢价校验 |
| `primary_chain_deployment_probe.json` | `ops/t2/census/T009_uniswapx_sources/primary_chain_deployment_probe.json` | 48,275 | `4cfc1341d3b379e4d41fa6e1dd0c2393282247c47d7dd59b58e7a08b53df4057` | Robinhood 4663 fixed blockHash: `0xe5786c13ea432eb3be55e39fc8d7b8a935a95bbb1870f3a729fe8a012926f269` |

---

## 3. 典型订单与 AMM 池元数据匹配分析

### 3.1 USDG 输入与 ccee82 输出订单匹配剖析
在评估样本中，典型订单（如 `0x0960fa8d...`）：
- **Swapper**: `0xb475bc2bed71c15c1cddd94d954b27f3354ac223`
- **InputToken**: `0x5fc5360d0400a0fd4f2af552add042d716f1d168` (USDG, 6 decimals)
- **InputStartAmount**: `98,421,357` (98.421 USDG)
- **OutputToken**: `0xccee82fe024c36fa15e1005ede3e9e4787e23d09`
- **RequiredAmountAtHead**: `3,245,301,112,890,119,878` (约 3.245 枚)
- **Recipient**: `0xb475bc2bed71c15c1cddd94d954b27f3354ac223` (与 Swapper 完全一致，无第三方抽佣)

### 3.2 同对直接池候选检索结果
在离线池快照中检索到 4 个同对直接池：
1. `0xa7b26f2f7d0fdddbbe626845948f92eb006ff7df732ffc40d59d560453db8c2a`:
   - 协议: `uniswap_v4`
   - 费率: 20 bps (`fee = 2000`, `tick_spacing = 20`)
   - Hook: `0x0000000000000000000000000000000000000000` (无 Hook，支持)
   - 白名单: `True` (在 `pool_whitelist.json` 中)
2. `0xc8c90d3a1c1a24967e773ac2ad0d456ba3e31f64`:
   - 协议: `uniswap_v3`
   - 费率: 30 bps (`fee = 3000`)
   - 工厂: `0x1f7d7550b1b028f7571e69a784071f0205fd2efa`
   - 白名单: `True`
3. `0x92ccd397d3e3d74d92553e3634691f773ef8776f`:
   - 协议: `other_v3_factory_0xece6ecd6`
   - 费率: 20 bps (`fee = 2000`)
   - 白名单: `True`
4. `0xfe0551ff9cecf9a4e6a6c0e3254da395e721016a`:
   - 协议: `other_v3_factory_0x1ac9db4a`
   - 费率: 5 bps (`fee = 500`)
   - 白名单: `False` (不在 `pool_whitelist.json` 中，被门禁拦截)

---

## 4. 架构硬约束与四大工程缺口 (State Engineering Gaps)

基于严格事实判定，当前生产环境若要执行 UniswapX 订单结算，存在以下关键工程缺口：

### 缺口 1: 执行器 `executor742a` 缺少 `IReactorCallback` 实现
- **事实**: 现有套利合约 `ArbExecutorV1` (`0x742d...` / `executor742a`) 仅实现了自营两腿套利函数：
  `executeTwoLegArb(address poolIn, address poolOut, ...)`
- **后果**: UniswapX 反应器在触发结算时会执行：
  `IReactorCallback(msg.sender).reactorCallback(resolvedOrders, callbackData)`
  选择器为 `0x585da628`。由于现有合约无此函数选择器，调用将无条件发生 `revert`。

### 缺口 2: 非独占 Filler 的软独占加价惩罚 (`overrideBps`)
- **事实**: 在 Robinhood 4663 上，所有公开订单在衰减开始前设有独占 Filler 保护期。非独占 Filler 抢单必须加价：
  `overrideBps = 25` (0.25% 输出加价)。
- **后果**: 若通过 AMM 对冲产出的代币无法覆盖此 25 bps 惩罚及 Gas 成本，交易必亏损。

### 缺口 3: 税费缓存未收录 (`TAX_UNKNOWN_NOT_CAPTURED`)
- **事实**: `tax_cache.json` 中未记录 USDG (`0x5fc...`) 与 ccee82 (`0xccee...`) 的买卖税。
- **后果**: 无法假定代币无转账税；若代币具有收取扣除税（Fee-on-Transfer）机制，回调转账后 swapper 收到的金额将低于 `minAmount`，导致整体交易在 Reactor 结算检查时 revert。

### 缺口 4: 离线深度未冻结与资金不可认证
- **事实**: 当前处于离线审计阶段，未冻结各池在 `headHash` 处的实时 ticks/reserves 快照。
- **后果**: 无法精确折算 AMM 输出金额；无法折算原因是「缺乏 fixed blockHash 下各 AMM 池的完整 slot0/ticks 状态快照」。所有到手利润标为 `UNKNOWN`，严禁假造通过。

---

## 5. 产出工件清单与 SHA256 交付物

生成工件位于 `ops/t2/census/T009_uniswapxquotemap/`：

1. `source_manifest.json` (SHA256: 见清单): 官方源码与链上探针 SHA256 清单。
2. `route_proposals.json` (SHA256: 见清单): 针对 Primary 评估的 26 笔订单路由提议数据包，含完整 ABI 选择器与固定块高。
3. `mapping_summary.json` (SHA256: 见清单): 包含 378 条候选路由的门禁统计与动态拼装裁决。
