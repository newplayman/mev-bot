# N015 HEDERA 任务交付说明

## 1. Git 状态与提交分支
- **分支**：`nevm/n015-hedera`
- **提交 SHA**：`e78b0cb084465ada4567b94502e04301ac33aeef`
- **工作目录**：`/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-nevm-n015-hedera`
- **缓存目录**：`/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/n015/HEDERA/20261010T233647Z` (容量 1.8MB，严格 <= 2GB 外置盘)
- **Manifest SHA256**：`f07fab4e2ab545fdfd4775a6b790ddb01b2a87c0d5bbc68eb55e2aa446bb264b`

## 2. 交付产物路径清单
1. **数据与门禁脚本**：
   - `tools/onchain_research/n015_hedera_gate.py`（全 flows 派生中间资产、反例回归拦截、所有权与 pool 证明 fail-closed 门禁、判据退化动态生成）
   - `tools/onchain_research/n015_hedera_test.py`（独立业务断言、3 个真实 raw 样本核算、反例 B 净损失 900 拦截、结构化 UNKNOWN/退化检验，退出码 0）
2. **研究报告**：
   - `docs/onchain-research/nevm/N015_HEDERA_CN.md`（<= 40 行简报）
3. **结构化产物**：
   - `ops/t2/nevm/N015/HEDERA/RESULT.json`（结构化数字、scope、UNKNOWN、公式、SHA、端点）
   - `ops/t2/nevm/N015/HEDERA/PROPOSED_ROW.json`（拟新增汇总行）
   - `ops/t2/nevm/N015/HEDERA/DELIVERY_CN.md`（本交付说明）

## 3. 测试命令与实际输出
- **执行命令**：`python3 tools/onchain_research/n015_hedera_test.py`
- **实际输出**：
```
=== Test 1: Validate RESULT.json and PROPOSED_ROW.json ===
PASS: RESULT.json and PROPOSED_ROW.json structure verified (strict=0, DEGENERATE, UNKNOWNs present).
=== Test 2: Independent Business Assertions on 3 Real Samples & Regression Counterexample ===
PASS: Sample 1 verified (gross out=5737249067, gross in=5846364056, diff=109114989, fee=22038968, owner_proven=False)
PASS: Sample 2 verified (gross out=438708394, gross in=484283042, diff=45574648, fee=33664088, owner_proven=False)
PASS: Sample 3 verified (gross out=2246317697, gross in=2352358338, diff=106040641, fee=22771932, owner_proven=False)
PASS: Regression counterexample verified (Token B net loss -900 rejected with reason: intermediate_deltas_incomplete_vs_flows).
=== Test 3: Raw Cache Files Integrity ===
PASS: All key raw cache files verified (contract_results=82, mirror_transactions=82).

ALL 3 TESTS PASSED (EXIT CODE 0).
```

## 4. 浏览器复核链接与真实样本 Raw 账本核验
- **样本 1**：`0x4d99e169698ab134cd0a5b39fa2e45173893e48ddf0a32295abd0bd9c980663c`
  - 交易 ID：`0.0.8049585-1791673476-372850881`
  - HashScan: https://hashscan.io/mainnet/transaction/1791673486.058569156
  - Raw 事实：3 跳交互；合约 `to` WHBAR 流出 5,737,249,067 tinybar，流入 5,846,364,056 tinybar，毛差 109,114,989 tinybar；扣费 22,038,968 tinybar；nonce=0，scheduled=False，parent_consensus_timestamp=None；owner_proven=False，pools_attributed=False。
- **样本 2**：`0x7c4df0e3332176d56e1aadaa08aaabbdc338dc920dfc526416a986abc8b5311a`
  - 交易 ID：`0.0.8049585-1791673477-934442243`
  - HashScan: https://hashscan.io/mainnet/transaction/1791673485.998460104
  - Raw 事实：5 跳交互；合约 `to` WHBAR 流出 438,708,394 tinybar，流入 484,283,042 tinybar，毛差 45,574,648 tinybar；扣费 33,664,088 tinybar；nonce=0，scheduled=False，parent_consensus_timestamp=None；owner_proven=False，pools_attributed=False。
- **样本 3**：`0xb47c0102bb3a2fbf4fd1f7b3728a1f26abbc6648fe23d5c111673e437b15850e`
  - 交易 ID：`0.0.8049585-1791673477-925361507`
  - HashScan: https://hashscan.io/mainnet/transaction/1791673485.994366059
  - Raw 事实：3 跳交互；合约 `to` WHBAR 流出 2,246,317,697 tinybar，流入 2,352,358,338 tinybar，毛差 106,040,641 tinybar；扣费 22,771,932 tinybar；nonce=0，scheduled=False，parent_consensus_timestamp=None；owner_proven=False，pools_attributed=False。

## 5. 有限 Raw 账本与缺证 UNKNOWN 声明
- **时间与范围**：共识时间戳 `1791671800` 至 `1791675400`（3600 秒 / 1 小时），块号 100970950 至 100972612 共 1663 块。
- **合约执行账本**：机器人合约 `0.0.10903897` 窗口内共 10 笔执行，5 笔成功，5 笔失败（revert 错误码均为 `0x994fecf5`）。成功交易费 128,027,016 tinybar，已知失败交易费 28,519,080 tinybar，总手续费 156,546,096 tinybar（1.565461 HBAR）。
- **缺证项（显式标 UNKNOWN）**：
  1. `owner_proven`: **UNKNOWN**（离线缓存缺少合约 bytecode admin_key 或共同 owner 存证）。
  2. `pools_attributed`: **UNKNOWN**（Swap topic 缺少 DEX Factory / Pair 链上归属注册证明）。
  3. `tips`: **UNKNOWN**（缺少节点转账及侧信道完整性证据，不作 0 假设）。
  4. `payer_failure_coverage`: **UNKNOWN**（仅拉取合约 10 笔，缺少 payer 账户全量交易存证）。
  5. `whbar_decimals`: **UNKNOWN**（缺少 `/api/v1/tokens/0.0.1456986` 元数据 probe 存证）。
  6. `net_profit_hbar` / `net_profit_usd`: **UNKNOWN**（无法折算，原因是：证据链断裂，禁止在 owner/pool/payer 未闭环时强行轧差）。
  7. `projected_24h_net_usd` / `annualized_rate`: **UNKNOWN**（无法折算，原因是：底层套利未确证且无跨天统计覆盖支持）。
- **裁决与退化**：严格确证套利数=0，判据状态=`DEGENERATE`（有效样本 n=0 退化排除出总判），最终决策为“放弃（缺证退化）”。已删除废弃的 100USD 门槛，保留 Binance 与链上 ExchangeRate 价格来源。
