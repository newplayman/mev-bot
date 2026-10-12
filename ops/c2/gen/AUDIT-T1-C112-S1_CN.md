# 一级亲审：C112 S1 实盘栈（2026-10-12 ~10:00Z，审计对象 commit 10cbe024）

结论：**暂不注资**。合约可以上线；发送端有 2 个必须修的问题（F1、F2），修完、复测、一级复核之后，再把热钱包地址交给用户注资。

## 合约 `MorphoLiquidator.sol`（源码 SHA-256 前缀 53123de8）——通过
- 回调：`onMorphoLiquidate` 同时校验 msg.sender == morpho、inLiquidation、未消费、data 哈希，外部无法伪造回调。
- 资金流与 Morpho Blue 的 liquidate 顺序一致（先转抵押品 → 回调 → transferFrom 还款）；approve 只批本次还款额，结束后清零。
- swap 回调只认当前池子，付款币种和金额有上限；UniV3 价格极限常量核对无误（MIN+1 / MAX−1）。
- 每跳 minOut、抵押品残留 ≤1 wei、利润 ≥ minProfit 且 minProfit > 0；健康度计算与 Morpho Blue `_isHealthy` 逐项一致；健康仓位在约 75k gas 处 revert（fork 实测 74,914）。
- 入口 onlyOwner、无任意调用、无升级路径、不可接收 ETH；withdraw 仅限 owner，且不能在清算中调用。
- 小问题（不阻断）：多跳路由里中间那一跳若只部分成交，中间币会留在合约里（owner 可提取）。每日对账要覆盖合约里**全部**代币余额，不只借款币。

## 发送端 `sender.py` / `s1_gates.py`——2 个必须修
- **F1（必须）最低利润按错的代币单位计算**：`calculate_min_profit` 用的是配置里**单一**的 `eth_per_loan_token` / `loan_token_decimals`，而合同允许 USDC / WETH / EURC / cbBTC 四种借款币。配置按 USDC（6 位）、机会却是 WETH（18 位）时，\$5 门槛会变成 5×10⁶ wei 的 WETH，约等于 0，合约会接受零利润清算，每笔净亏 gas。修法：按每个机会自己的 `loan_token_decimals` 和 `loan_token_usd`（或链上价格）计算；缺失则 fail closed。测试要覆盖四种借款币，以及"配置与机会代币不一致"的反例。
- **F2（必须）提前回滚识别不到**：`is_early_health_revert` 的阈值是 60k，而合约实测 74.9k、§9 已放宽到 100k；而且 `eth_getTransactionReceipt` 不带 revert 原因，所以目前任何提前回滚都识别不出来，全部计入每日尝试次数和"3 次人工评估"——S1 会因为几次被抢先就停下。修法：status = 0 且 gasUsed < 100k 即判为提前回滚（这个 gas 区间里只可能是 swap 之前的 revert，成本都很小）；如需原因，再用只读 eth_call 在该块重放取 selector，作为补充证据。补测试。
- **F3（应该）静态 ETH 价格**：`eth_usd` / `eth_per_loan_token` 取自静态配置，72 h 内 ETH 波动会让各项美元上限一起漂移。修法：每次刷新缓存时读链上 Chainlink ETH/USD（只读）；与配置值偏离 >5% 就停机报一级。
- 其余闸门核对通过：S1 路径走 `calculate_s1_priority_fee`（min(10% 利润, \$1.50)）；签名前依次检查停机文件、白名单与硬过滤、余额 ≥\$40、累计净亏 >−\$10、日尝试 <20、3 / 10 次人工复核点、72 h 窗口、日 gas ≤\$4；必须有匹配的 S0 影子签名引用；nonce 与预算在广播前预留；回执超时即停、不重试；RPC 必须是单一、HTTPS、白名单内的端点，并经串行闸门（4xx 永久停）。

## 部署脚本 `deploy_s1.py`——通过（附操作要求）
- 部署前要求源码 SHA 与创建字节码 SHA 都等于环境变量给定值，部署后再核对 runtime 字节码。**一级会在部署时亲自填入已审版本的 SHA**（源码 53123de8…），不交给执行器自填。

## 上线前仍缺
- F1、F2（必须），F3（应该）：codex 修复 → c2-gen 验收 → 一级复核。
- G2 注册表初版 → 一级人工审核，只启用通过的市场。
- S0 影子必须先产出"本可发送"的签名引用（S1 每笔都必须有对应 S0 引用）。
- 以上完成后：生成热钱包 → 一级把地址交给用户注资 → 一级做上线前检查 → 部署 → 开 LIVE。
