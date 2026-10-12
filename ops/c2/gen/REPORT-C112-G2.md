# C112 G2 注册表初版 + 只读报价（c2-gen 2026-10-12T10:40Z）
执行器：codex t2-c112 写代码（G1/G2）；c2 新机实跑 + ≤30 行小修。
## 结论
- 注册表初版：348 个 runtime 市场（= observer heartbeat 348）→ 借款币属 USDC/WETH/EURC/cbBTC 的 **241 个**；全部 `review_status=pending`、`s1_eligible=false`、安全属性全 null → **待一级人工审核**，审核前 S1 不可用、S0 可用。
- 报价（块 52503707，mainnet.base.org，1 并发 ≤2.96 rps，0 闸门错误）：133 有路由报价，108 `no_route_quote`（HERMES 25、MDLP/CBHP/cbHYPE/MOCK 各 3、PT-*/yoUSD/sUSDe 等长尾）。
- 抽查一致：WETH→USDC 2550.17；cbBTC→USDC 83,359.7；cbBTC→WETH 32.686（×2550≈83,350 ✓）；wstETH→WETH 1.246；venue 为 UniV3 / Slipstream。报价为 1 枚抵押品参考量，不代表清算量深度。
## c2 小修
- observer 市场参数只在内存，runtime 目录无落盘 → 扫描器拒写。新增 `tools/base_liq/research/dump_runtime_markets.py`（Morpho GraphQL，同 observer 宇宙 borrowAssets≥1，1 并发 ≥10 s，4xx 即停，最坏 360 req/h）写 `~/base/c112/run_7d/runtime/markets_snapshot.json`，348/348、缺参数 0。
- 单测 12/12 PASS。
## 证据
- 新机：`~/base/c112/opportunities/{collateral_registry.json,g2_once.out}`、`~/base/c112/route_quotes.jsonl`
- 本地副本：`onchain-research-data/gen/c2/c112/g2/`
## 待一级
- 逐市场审核注册表（建议先只放主流抵押品 WETH/cbBTC/wstETH/cbETH 等已报价市场）；108 无路由市场默认排除。
- 报价器周期运行（30 min）尚未挂；审核后与 S0 一起挂。

## oracle_type 补识别（2026-10-12，执行器 agy 断连 → Haiku high；c2 验收 ACCEPT）
- 241 市场：morpho_chainlink_v2 88 / morpho_chainlink_v2_nonchainlink_feed 34 / custom 79 / UNKNOWN 40（UNKNOWN 与 custom 默认排除）。review_status / s1_eligible 241 个均仍 pending/false（c2 逐行对比原注册表，0 处改动）。
- 工厂 0x2dc205f24bcb6b311e5cdf0745b0741648aebd3d（Morpho 文档 Base 地址表）；c2 独立 cast call：rETH 市场 oracle 0x4ec7… → true、USDS 市场 oracle 0xcf1e… → false，与输出一致。
- 限制：Chainlink 身份仅以 feed 有 aggregator() 判定（保守）；41 个无 aggregator 的 feed → UNKNOWN；Morpho API 交叉核对 2 次均 400 未完成。45 次 RPC 0 错误；单测 5/5（真实原始返回 fixture），worktree wt-gen-c112-oracle commit be708b4e。
- 产物：DATA/gen/c2/c112/oracle/collateral_registry.oracle_typed.json、REPORT_ORACLE_CN.md → **交一级人审**（建议只审 morpho_chainlink_v2 的 88 个）。
