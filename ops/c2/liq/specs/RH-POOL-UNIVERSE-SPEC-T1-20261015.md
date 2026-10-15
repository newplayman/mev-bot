# RH 全池子普查 + 风险建模（一级 spec，2026-10-15 05:2xZ，用户方向）

用户原话：如何能查遍所有池子，包括 uniswap v4、hook 的，对这些建模计算，尤其是偏小众的币和池子可能会有较大的机会，不过，对这些币和池子要注意交易税或 hook 的机制要有充分的了解和计算，避免损失。

原则：**先精确模拟、后解析模型**。解析模型只用来快速筛候选；是否可做由"我方执行器 + stateOverride 的整条路线 eth_call/REVM 精确模拟"决定——交易税、hook、rebase 都自然包含在内。链上 minProfit 兜底，最坏只损 gas。
资源：家庭节点（可放开，≤20 rps，节点落后 >50 块降速），AMD 写 `/data2`，0 官方 feed，0 签发。执行器：agy medium 默认，本 spec 各阶段与独审用 high。

## 阶段 1 池子全集（目标：链上所有可交易池，一个不漏）
- V2 类：所有工厂的 `PairCreated`；工厂集合 = 普查 Swap emitter 的 `factory()` 去重 + 已知工厂。
- V3 类（含 Algebra/Ramses/Pancake 等变体）：`PoolCreated` / 变体事件；按 emitter runtime codehash 归类。
- V4：PoolManager `Initialize` 事件取完整 PoolKey（currency0/1、fee、tickSpacing、hooks）；Swap 由 PoolManager 发出，以 poolId 关联。
- 其他（Curve/稳定池/自定义）：按 codehash 分组，标 `UNMODELED`，只观察。
- 产出：pools 表（地址/poolId、类型、codehash、token0/1、fee、hook、创建块、24h Swap 次数与成交额、TVL 粗估）。

## 阶段 2 代币风险画像（每个出现过的 token）
- 实测转账税：eth_call + stateOverride 给测试地址余额，`transfer` 后比较收发差；买/卖方向分别测（经池子 swap 精确模拟）。
- 代码特征：codehash、是否代理（EIP-1967 槽）、owner 可调 fee/黑名单/暂停/最大持仓/冷却期等 selector 探测；rebase / 份额型余额。
- RH 股票代币：`currentMultiplier`/`pendingMultiplier`、交易状态（休市/暂停）、转账限制。
- 产出：token 风险等级 SAFE / TAXED(常数可算) / DYNAMIC / BLOCKED，附证据。DYNAMIC/BLOCKED 不进执行白名单。

## 阶段 3 hook 机制画像（V4）
- 从 hook 地址低位读权限位（beforeSwap/afterSwap/beforeSwapReturnsDelta/afterSwapReturnsDelta/动态费等）；按 hook codehash 去重。
- 无 swap 相关权限的 hook = 等同普通池；有 delta/动态费的 = 必须以精确模拟定价，并在多块历史回放中核"模型 vs 实际"一致后才可用。
- 注意：冻结合约 ArbExecutorV3 只支持 无 hook V4 + `MODELED_C018_HOOK`；其他 hook 池即便有机会也**不能用现合约执行**——列为"需新合约版本"的候选清单（新版本部署须用户另批）。

## 阶段 4 机会计算（接普查）
- 对全集池子建图，2–4 腿闭环；对每块（或普查中竞品出手的块）做解析筛选 → Top 候选用我方执行器精确模拟（含税/hook）→ 扣我方 gas 与 minProfit 余量。
- 分层报告：大池（竞品已覆盖）vs 小众币/小池（竞品少或无），给每层的日机会数、净额分位、可执行性（合约是否支持、代币风险等级）。

## 安全白名单准入（进入实盘候选前全部满足）
池类型已建模且 codehash 已审 ∧ 代币 SAFE 或 TAXED(常数已纳入模拟) ∧ hook 无 swap 权限或为 C018 ∧ 近 N 块历史回放"模型=精确模拟"一致 ∧ 合约支持该路线。任何 UNKNOWN 只观察不执行。

## 交付节奏
阶段 1+2 先出（目标 2–3 h），阶段 3 并行，阶段 4 在普查终表后接。每阶段交原始数据 + SHA + 独审(high)。
