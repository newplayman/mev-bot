# 合约第二模型独立审（Sonnet，只读，2026-10-12T06:10Z）：需修复后再审；无 High

| 严重度 | 位置 | 问题 | 修复（B5） |
|---|---|---|---|
| Medium | MorphoLiquidator.sol:164-165 | 每跳 sqrtPriceLimit 取全区间极值，没有逐跳 minOut；唯一保护是末尾 minProfit，且 minProfit 可以为 0 | Route 每跳加 minOut（或 sqrtPriceLimit），由链下按报价计算；要求 minProfit > 0 |
| Medium | :118,:129-132 | 部分成交时剩余抵押品留在合约，不报错、不计入利润 | 回调结束时断言抵押品余额回到初始值（允许极小残留上限），否则 revert；事件记残留 |
| Low | :164 | `int256(amount)` 没有上界检查 | 加 `amount <= type(int256).max` |
| Low | :201-209 | 对无代码地址调用 token 会被当作成功 | 检查 `token.code.length > 0` |
| Low | :152-171 | 不校验 pool 来源；`tickSpacingOrFee` 未使用 | 注释写明信任模型（owner 提供路由，链下白名单）；删除未用字段或加以使用 |
| Low | :56 | owner 不可轮换 | 保持，交接文档写明 |
| Info | :190-198 | Aero V2 的输出量用报价值而非余额差，fee-on-transfer 多跳时会 revert | 改为用余额差 |
| Info | :143 | Slipstream 回调函数名没有链上核实 | fork 测试里对真实 Slipstream 池实测一次 |
| Info | 重入 / 回调 / approval | 未发现可利用路径；approval 精确并清零 | — |

处理：B4 完成后派 codex B5 修复，c2 复跑 mock 测试和（缓存的）fork 测试，再交一级抽审。
