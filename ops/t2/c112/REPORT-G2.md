[DONE] G2：全市场注册表扫描与只读周期报价器已交付，需 c2 在新机运行生成实数输出

## 交付
- `tools/base_liq/research/runtime_market_registry.py`：递归扫描 `~/base/c112/run_7d/runtime` JSON/JSONL 中完整 Morpho market 参数；以 heartbeat `markets_tracked` 校验扫描不完整时拒绝写注册表。
- `tools/base_liq/research/route_quote_producer.py` + `run_route_quote_producer.sh`：运行态全市场筛选链上借款币 symbol（USDC/WETH/EURC/cbBTC），写抵押品注册表；每项合约/安全属性均 `null`、`review_status=pending`、`s1_eligible=false`、`s0_shadow_allowed=true`。
- 报价器对抵押品按 r2 route set 用只读 `eth_call` 报价：Uni V3 四档、Slipstream 五档、Aero V2 stable/volatile；覆盖直连和经 WETH/USDC 两跳，输出每轮 block、时间、逐跳 pool/min_out、最佳报价与候选路线至 JSONL。
- 缺省参考输入量为 1 个完整抵押品 token，标记为参考报价，不代表实际仓位清算量或深度；S1 仍关闭。
- runner 使用单一 HTTPS RPC、串行请求，限制 ≤3 rps；HTTP 4xx/429 与 RPC rate-limit 即停止、不重试；默认 30 分钟刷新。未使用 key2、密钥、签名或广播。

## 核验与限制
- `py_compile`（报价器、runtime registry、机会生成器）：退出码 0。
- 两个 runner 的 `bash -n`：退出码 0；`route_quote_producer.py --help` 正常。
- 本机可见 heartbeat 报 `markets_tracked=350`；新机 `~/base/c112/run_7d/runtime` 未挂载。一次只读 SSH 检查返回 `Permission denied (publickey)`，因此本报告不伪报已扫描市场数或报价行数；未连接公共 RPC。
- c2 请在新机配置 `C112_PUBLIC_RPC_URL` 后运行 `bash tools/base_liq/research/run_route_quote_producer.sh`。启动前先确认 runtime heartbeat 与市场参数文件齐全；正常 stdout JSON 应显示 `runtime_markets`、`whitelisted_loan_markets`、`quote_rows` 及 gate 指标。429/4xx 停止后需人工排查，不自动换端点。
- 注册表与报价输出默认位于 `~/base/c112/opportunities/collateral_registry.json`、`~/base/c112/route_quotes.jsonl`；随后可运行 `run_opportunity_generator.sh`。初版注册表须一级人工审核后才可开放 S1。
