# S1-P7-v2：崩盘档 repay 按出场深度截断（c2-gen 2026-10-13T00:1xZ；一级 20:48Z，用户 19:55Z 授权）
**唯一规格变更**：崩盘档 repay = min(该仓位可清算量, 发送时实测出场深度 / 3)，取消 $200 固定上限（`s1_gates.py:14 CRASH_TIER_REPAY_CAP_USD`、`:62–63`）；深度不足 3 × 最小有意义 repay（使截断后 LIF 收益仍 ≥ minProfit 的 repay）即跳过。
**不变**：出价 min(10% 利润, $1.50)；minProfit = max(5×gas, $10)（按**截断后**金额计算的预期收益判定）；链上 minProfit 强制（MorphoLiquidator.sol:187–189）；崩盘档日 gas $6、两档合计 $10；累计 −$10 止损；早退 <130k；10 分钟 ≤10 次；冷却规则；普通档参数全不动。
**实现**：s1_gates.py / sender.py 崩盘档 repay 逻辑——机会给出可清算量（repaidShares/assets）与路由深度 route_depth_usd；sender 计算截断 repay 并相应缩放 repaidShares（或 seizedAssets）传给合约；minOut/minProfit 按截断后金额重算。
**测试**（真实 fixture 为正例；手写仅反例；通知 mock）：深度/3 截断生效；深度不足跳过；大额仓位部分清算（repaidShares 缩放正确、取整方向安全）；minProfit 按截断后金额；普通档行为不变（回归）；$200 常量已移除且无配置可恢复固定上限以外的放宽。
**c2 彩排（你只写或调整脚本，c2 运行）**：禁止改写预言机/setCode。最小两项：①大额仓位截断：fork 在 P3 已验证可清算的 idx128（块 50293053，状态本身可清算）上，把出场深度参数设成小于 3×全额 repay，断言只清算截断部分且成交、利润到账；②链上 minProfit 回滚：同一 fork 传入高于实际可得的 minProfit，断言整笔回滚（status 0）且无资金变化。
**范围**：只写代码 + 测试；不部署、不起 sender、不广播、不上主网。全量 `python3 -m unittest` 贴尾行，写 ops/t2/c112/REPORT-S1-P7-V2.md + t2-notify。
