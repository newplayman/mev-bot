[DONE] B1 stable 池报价修复完成，验收意见已处理。

- `_swapAeroV2` 改为调用 `pool.getAmountOut(amount, inputToken)`；不再读取 `tickSpacingOrFee` 作为 Aerodrome 费率，也不再使用常数乘积公式。`RouteHop` 字段保留以兼容规格中的通用路由结构。
- 新增 stable Aerodrome mock：quote 为 9.95，设置 0.9 minProfit；该门槛高于同储备 constant-product 模型可得利润，测试通过以确认使用 pool quote。
- 验收命令见 REPORT-B2；最终 B1 mock 套件 10/10 PASS。稳定路由测试 gas 526,821；非 stable Aerodrome 路由 530,410；V3 路由 220,358。均为本地 mock gas。
- 未执行 fork，真实 Aerodrome stable 池行为仍由后续 fork/本机核验。
- 最终 SHA256：合约 `88e02e9b64cdf50433b8b96defff0d29692509b11ca508e8528ac97732dd12b2`；mock 测试 `8265a9408fc7af8c26b0df9f49b272b5cda50bbc778d95d6cdd607efafc0ba7a`。
