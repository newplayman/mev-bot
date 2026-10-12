[DONE] R12A 已完成；c2 可复跑验收

## 实现
- R1：`settle_receipt` 明确校验 status、gasUsed、blockNumber 及消费所需的 transactionIndex；缺失、格式错误或越界时写 circuit breaker、事件并抛 CircuitBreaker，不默认成功。
- R2：WETH 只以 S1 F3 已验证并缓存的 Chainlink ETH/USD 作为 loan token 价格；缺少有效缓存或非 Base canonical WETH 地址时拒绝。可选静态 WETH 价格只作 F3 偏离参考；其他白名单币价格保持静态配置。
- A：新增 schema 校验；opportunity generator 校验 observer、路由报价和注册表根及市场行；S0 启动前校验 observer/candidate，文件重载时再次校验。错误写 `.schema_alerts.jsonl` 并输出 stderr，含字段/行号，generator 非零退出、S0 停止。
- golden fixture 来自外置 G2 / observer 真实记录：`tools/base_liq/research/fixtures/` 下三份 head5 JSONL。SHA256：positions `e967c13f…f9df6`、quotes `236d0196…946a6`、registry `d0cd0823…903db`。

## 验证
- `cd tools/base_liq && python3 -m unittest research.test_research.R12ASchemaTests research.test_research.S0Tests -v`：8 tests，OK；覆盖真实 fixture、缺字段和类型错误报警、S0 停机。
- `cd tools/base_liq/sender && python3 -m unittest test_sender.F123EthUsdGuardTests test_sender.F123MinProfitTests test_sender.R12AReceiptTests -v`：13 tests，OK；覆盖 Chainlink 缓存/静态参考、WETH 动态 minProfit、缺价拒绝、receipt status 0x1/0x0 与缺 status 熔断。
- `python3 -m py_compile` 涉及的 sender、schema、generator、S0 文件通过；`git diff --check` 通过。
- 将外置完整 `collateral_registry.json` 和 `route_quotes.jsonl` 喂入校验器，241 个市场/报价行通过；positions head5 真实 fixture 5 行通过。

## 边界
- 未部署、未广播、未连接主网；未执行 sender 中可能向 Anvil 广播的集成测试。请 c2 复跑其完整验收套件。
