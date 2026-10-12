# R1 / R2 / A（字段断言）——c2-gen 2026-10-12T11:10Z，依据 ops/c2/gen/REVIEW-T1-F123_CN.md + INBOX「F123 一级复核 11:00Z」
范围：只改 tools/base_liq/sender/ 与 tools/base_liq/research/{opportunity_generator.py,s0_continuous.py} 及其测试；不改合约、不改新机在跑的 observer 进程、不部署、不广播、不连主网。

## R1（必须）
- `sender.py` settle_receipt：回执缺 `status` 或 `gasUsed` 或 `blockNumber` → 写熔断文件 + event `receipt_missing_field` 并抛 CircuitBreaker（fail closed），不得默认成功。测试：缺 status → 熔断；status=0x1/0x0 正常。

## R2（应该）
- WETH 借款币的 loan_token_usd 改用 F3 已校验的 Chainlink ETH/USD 缓存价（未校验/熔断时 fail closed），不再读静态配置；配置里 WETH 的静态价若存在仅作 F3 偏离基准。cbBTC/USDC/EURC 保持静态。测试：WETH minProfit 随链上价变化；链上价不可用 → 拒绝。

## A（顾问 #5 Q3，必须）observer 输入字段存在性断言
- 在 observer 输出的**消费入口**加断言：`opportunity_generator.py` 读 positions 时、`s0_continuous.py` 读 observer 时。所需字段（至少 market_id、borrower、first_liq_block_B0、block_timestamp、hf_at_b0、borrow_assets_raw、max_borrow_raw、b0_censored；以代码实际使用为准，列成常量 REQUIRED_OBSERVER_FIELDS）任一缺失或类型不对 → 不得静默跳过：写 alert 事件（文件 + stderr，含缺失字段名与行号）并以非零退出 / 停止 S0 循环。禁止用 `.get(..., " ")` 之类默认值吞掉缺失字段。
- 同样对路由报价行（route_quotes.jsonl）与注册表行做所需字段断言。
- **测试规则（一级全线生效）**：正例 golden fixture 必须是真实录制数据——从仓库外复制：`/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/g2/route_quotes.jsonl`、`collateral_registry.json`（真实 G2 输出）取前若干行，以及新机 observer 的真实 positions_liq.jsonl 前 5 行（c2 已放到 `/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/g2/positions_liq.head5.jsonl`），存为 tools/base_liq/research/fixtures/*.jsonl；手写/删字段的行只能作反例。
- 测试：真实 fixture 通过；删去任一必需字段 → alert + 非零退出；类型错 → 同上。

## 交付
- `python3 -m unittest`（sender 与 research 全量）全过，Foundry 不受影响。写 ops/t2/c112/REPORT-R12A.md（改动文件、命令与输出）并 t2-notify "[DONE] R12A …"。c2 复跑验收。
