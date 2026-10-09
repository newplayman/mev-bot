[DONE] L2 兼容性只读核对

范围：按 SPEC 核对交接/状态板引用、T6/T9 研究与工作树 Solidity。未访问 RPC/SSH/服务或 `~/rh`；未改代码。未读取 liq 角色卡（本工作树及 artifacts 未找到该文件）。

## 部署与版本
- 现有部署记录为 RH ArbExecutorV1：`0xd5285f7f548794eb09e1834a94b7a344fd72bfe9`，tx/块、代码 hash 与钉住值一致的历史记录见 `mev-bot-artifacts/MICROLIVE_CANARY_STEPS_CN.md:6-9`。**当前链上版本/地址状态 UNKNOWN**：本任务只读本地文档，所引 10/1 部署记录不能证明 10/9 链上现状；本地工作树源码不等于部署字节码。
- 现有源码 `ArbExecutorV1` 标称 Morpho 闪电贷两腿、V2/V3/V4：`contracts/ArbExecutorV1.sol:33-35,86-93`；T6 也明确称仅两跳，三腿需改合约：`docs/onchain-research/20261009/T6_RH_NO_NODE_FEASIBILITY_CN.md:89`。

## REAL 簇兼容矩阵（仅静态接口兼容；具体池与 token 仍须白名单/税核验）
| REAL 路径类型 | 轮询/报价 | ArbExecutorV1 两腿执行 | 结论 |
|---|---|---|---|
| V3 ↔ V3 | Quoter V3 exact | V3 leg 支持 | 兼容候选 |
| V3 ↔ V4 或 V4 ↔ V4 | Quoter V3/V4 exact | V3 leg + V4 PoolKey/PoolManager 支持 | 兼容候选；逐池 hook 状态须审查 |
| V2 路径 | Quoter 需明示 fee adapter | V2 leg 可编码 pair+fee 并按储备换算 | 条件兼容；REAL 集合主要是 V3/V4，NET 税 V2 必须排除 |
| hooked V4 | T9 样本无 hooks；不能据此证明 | V4 有 hook PoolKey 执行入口，但调用/钩子可失败或限调用方 | UNKNOWN，不列可执行 |
| 3+ 腿 | Quoter roundtrip 为两腿 | 合约仅两腿 | 不兼容，需改合约 |

证据：REAL 分类与收益是历史精确报价而非成交：`T9_RH_MULTILEG_LATENCY_AND_SLOWOPP_CN.md:12-17,27-30,74-94`；报价分派支持 V4/V2/V3 三种编码：`contracts/UniversalOpportunityQuoter.sol:258-274`；ArbExecutor V2/V3/V4 分派：`contracts/ArbExecutorV1.sol:527-555,627-705`。两腿 `executeArb`、Morpho flashLoan 入口及硬利润下限：`contracts/ArbExecutorV1.sol:291-318`。

## Morpho、授权、借款与税路径
- Morpho Blue 固定地址常量见 `ArbExecutorV1.sol:91-93`；执行先借 `tokenQuote`（原生 ETH 则借 WETH），回调校验 caller 与 in-flight 状态，执行两腿，精确授权 repayment：`ArbExecutorV1.sol:309-315,335-373`。因此资金源是零费闪电贷路径，但**每个 REAL 簇对应资产是否在 Morpho 可借及可借深度：UNKNOWN**；无市场/流动性状态核验。
- T9 70 簇中 REAL 37、税伪影 16、坏状态 17；税簇均为 NET V2 池，双向转账各 500 bps：`T9_RH_MULTILEG_LATENCY_AND_SLOWOPP_CN.md:13-16,78-82`。SPEC 要求排除税币：`SPEC_L2_SLOW_ARB_CN.md:14-18`。V2 执行按名义输入量计算输出后直接 transfer，未见 tax-aware 补偿，故 NET 路径明确不兼容/排除：`ArbExecutorV1.sol:600-623`。
- T9 REAL 仍是理论价差，22.64h 窗口 $0.34–1.17/h，未经任何成交验证：`T9_RH_MULTILEG_LATENCY_AND_SLOWOPP_CN.md:16-17,86-94`。不得当成交或收入。

## 采样损失与 UNKNOWN
- T9 估算块间隔 102.6 ms（约 9.75 块/s），REAL 长度多为 3–15 块：`T9_RH_MULTILEG_LATENCY_AND_SLOWOPP_CN.md:4,17`。如果实际轮询被限到总计 2 RPC/s（每次间隔约 500 ms，约 4.9 块），只持续 3 块（约 0.31s）的机会可完整落在两次采样之间；按块覆盖至少会漏约 1–2 个中间状态，瞬逝机会有实质采样损失。批量 multicall 覆盖率取决于实现/响应大小，UNKNOWN。SPEC 当前写 ≤5 rps：`SPEC_L2_SLOW_ARB_CN.md:16-18`；应报告真实频率、批量大小、缺块/漏采，不把漏采记作“无机会”。
- SPEC 要求报告连续正块、可执行数与“是否被他人吃掉”：`SPEC_L2_SLOW_ARB_CN.md:16-24`；RPC 轮询/报价只能给报价状态，交易是否成交仍需链上事后证据。
