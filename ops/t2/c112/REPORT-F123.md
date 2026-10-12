[DONE] F123：发送端 F1/F2/F3 修复及离线 mock 单测已交付

## 实现
- F1：`calculate_min_profit` 按机会借款币地址读取精度/USD 配置，并校验 USDC/WETH/EURC/cbBTC 符号和地址白名单；机会自带 decimals/price 时须与配置完全一致。公式按 `ceil(max(3×gas_cost_usd×(1+p), $5) / loan_token_usd × 10^decimals)` 计算。存在旧 `eth_per_loan_token` 或单一 `loan_token_decimals` 配置时构造 sender 即拒绝。
- F2：`EARLY_REVERT_GAS_CAP=100_000`；仅凭 receipt `status==0 && gasUsed<100_000` 判早退，不依赖 revert 文本。早退结果独立记录/计数，不计入每日 20 次和首 3 次人工评估；≥100k 的失败仍计普通尝试。
- F3：S1 live 每次缓存刷新经现有串行 RPC gate 调 Chainlink `latestRoundData()`；`updatedAt` 超 3600 秒、价差超 ±5% 或 RPC/解码失败时写 breaker + `eth_usd_guard_stop` 事件并抛 `CircuitBreaker`，后续发送被停止。通过时缓存链上价并用于余额、手续费预算和 minProfit 美元换算。
- 更新 fork harness 与 S1 示例配置到按地址配置；未改 `tools/base_liq/sender/` 以外文件。

## 核验
- `python3 -m py_compile sender.py s1_gates.py test_sender.py fork_integration.py`：退出码 0。
- 在 `tools/base_liq/sender/` 执行：`python3 -m unittest -v test_sender.F123MinProfitTests test_sender.F123EthUsdGuardTests test_sender.S1FinalGateTests`：18 tests，`OK`（0.017s）。覆盖四币 raw 值、配置/机会不一致与缺失、legacy 键拒绝、WETH $5 floor、早退边界/计数、±4.9% 通过、±5.1% 停机、陈旧及 RPC 异常停机。
- `git diff --check -- <5 个 sender 文件>`：退出码 0；变更仅限 `tools/base_liq/sender/`。
- 未运行完整 Anvil sender 集成测试，避免本任务触发本地部署/交易；没有部署、广播或连接主网。请 c2-gen 复跑全量测试验收。
