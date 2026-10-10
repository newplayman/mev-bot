# N015 HEDERA 任务交付说明

## 1. Git 状态与提交分支
- **分支**：`nevm/n015-hedera`
- **工作目录**：`/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-nevm-n015-hedera`
- **缓存目录**：`/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/n015/HEDERA/20261010T233647Z` (容量 1.8MB，严格 <= 2GB 外置盘)

## 2. 交付产物路径清单
1. **数据采集与普查工具**：
   - `tools/onchain_research/n015_hedera_collect.py`（探针、窗口Swap日志、合约回执与交易元数据落盘）
   - `tools/onchain_research/n015_hedera_gate.py`（严格循环判定门禁、actor失败费扣减与金融核算）
   - `tools/onchain_research/n015_hedera_test.py`（独立业务断言、离线样本与结构化验证脚本，退出码 0）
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
PASS: RESULT.json and PROPOSED_ROW.json structure verified.
=== Test 2: Independent Business Assertions on 3 Real Samples ===
PASS: Sample 1 (3-hop arb: gross out=5737249067, gross in=5846364056, net gross=109114989)
PASS: Sample 2 (5-hop arb: gross out=438708394, gross in=484283042, net gross=45574648)
PASS: Sample 3 (3-hop arb: gross out=2246317697, gross in=2352358338, net gross=106040641)
=== Test 3: Raw Cache Files Integrity ===
PASS: All key raw cache files verified.

ALL 3 TESTS PASSED (EXIT CODE 0).
```

## 4. 浏览器复核链接与真实套利样本
- **样本 1**：`0x4d99e169698ab134cd0a5b39fa2e45173893e48ddf0a32295abd0bd9c980663c`
  - 交易 ID：`0.0.8049585-1791673476-372850881`
  - HashScan: https://hashscan.io/mainnet/transaction/1791673486.058569156
  - 判定：SaucerSwap 3跳闭环套利（WHBAR -> 0.0.936383 -> 0.0.3240969 -> WHBAR），gross 利润 1.091150 HBAR，手续费 0.220390 HBAR，中间 token delta 严格为 0。
- **样本 2**：`0x7c4df0e3332176d56e1aadaa08aaabbdc338dc920dfc526416a986abc8b5311a`
  - 交易 ID：`0.0.8049585-1791673477-934442243`
  - HashScan: https://hashscan.io/mainnet/transaction/1791673485.998460104
  - 判定：SaucerSwap 5跳闭环套利，gross 利润 0.455746 HBAR，手续费 0.336641 HBAR，中间 token delta 严格为 0。
- **样本 3**：`0xb47c0102bb3a2fbf4fd1f7b3728a1f26abbc6648fe23d5c111673e437b15850e`
  - 交易 ID：`0.0.8049585-1791673477-925361507`
  - HashScan: https://hashscan.io/mainnet/transaction/1791673485.994366059
  - 判定：SaucerSwap 3跳闭环套利，gross 利润 1.060406 HBAR，手续费 0.227719 HBAR，中间 token delta 严格为 0。

## 5. 覆盖度、费用与金融核算
- 采样窗口为共识时间戳 `1791671800` 至 `1791675400`（3600 秒 / 1 小时），块号 100970950 至 100972612 共 1663 块。
- 窗口内共 107 个 Swap 事件（77 笔独立交易），检出 13 笔多池交易，其中 5 笔经 fail-closed 门禁验证为严格原子闭环套利。
- 机器人合约 `0.0.10903897` 窗口内共 10 次执行，5 次成功，5 次失败（revert 错误码 `0x994fecf5`，滑点保护）。
- 成功交易费 1.280270 HBAR，同 actor 失败交易费 0.285191 HBAR，总执行成本 1.565461 HBAR。
- 1 小时扣减失败费后净额为 2.206892 HBAR（$0.2037 USD），24 小时线性外推约 $4.8892 USD。
- 建议：低成本待命 / 研究候选（日净额低于 $100 门槛，且由单一机器人合约垄断）。
