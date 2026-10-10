# N015 Koinos 复核交付

## 状态与范围
严格循环数 UNKNOWN（不等于 0）。公开免 key JSON-RPC 可用（<=0.5rps 探测）。结论为负是预期结果，不粉饰。冻结 ~1h 窗口高度 [40100602, 40101801] 共 1200 块，覆盖率 100.0%（1200/1200）；总交易数 n=8（2 个 payer）。退化声明：样本交易数 n=8 过小（差值 12 低于阈值 20），显式标 DEGENERATE 并排除出总判，不外推全网为 0。

## 文件与数据
- 采集与分析：[n015_koinos_collector.py](../../../../../tools/onchain_research/n015_koinos_collector.py)、[n015_koinos_analyzer.py](../../../../../tools/onchain_research/n015_koinos_analyzer.py)
- 文档与指标：[N015_KOINOS_CN.md](../../../../../docs/onchain-research/nevm/N015_KOINOS_CN.md)（10 行）、[RESULT.json](RESULT.json)、[PROPOSED_ROW.json](PROPOSED_ROW.json)
- 原始缓存目录：`/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/n015/KOINOS/20261010T232518Z/`
- 账本及交易提取 SHA256：账本 `af9f05c41bf1ef477848c417ec82483e0c6dfda7336fd0a416dbc826e9dea665`，交易 `ac4701b74fa5b4df2cdecbe8ce12d8515264607cdc8c1302ed987328f4b52101`
- 3 笔实样（均为真实链上交易非模拟）：`0x1220f7c5eb103f...` (高 40100717, RC 75775669)、`0x122003088ff184...` (高 40101002, RC 107817047)、`0x12200459fbe167...` (高 40101485, RC 34568115)。均缺同资产 A 正循环与 DEX 成交证明，判定 REJECT_UNKNOWN。
- 资源与费用：直接 gas 费 0 KOIN（Koinos 免 gas 协议，消耗 Mana 抵扣）；8 笔交易共消耗 667,219,631 RC；无法折算 USD，原因是缺乏窗口内 DEX 实际成交价格与 Mana 租赁折算基准。
- 数据源：`https://api.koinos.io`、`https://api.koinosblocks.com`、`https://koinosblocks.com`。

## 验证输出
```text
$ python3 tools/onchain_research/n015_koinos_analyzer.py
RESULT.json written to ops/t2/nevm/N015/KOINOS/RESULT.json
PROPOSED_ROW.json written to ops/t2/nevm/N015/KOINOS/PROPOSED_ROW.json
Degeneracy: True (DEGENERATE: Total sampled transactions n=8 is too small (diff=12 below threshold 20); window of 1h cannot rule out whole-chain activity)
Synthetic Gate: Positive=PASS, Negatives=6/6 REJECTED.
Real Samples: 3 audited, all classified as REJECT_UNKNOWN.
$ python3 -m py_compile tools/onchain_research/n015_koinos_collector.py tools/onchain_research/n015_koinos_analyzer.py
(exit 0; no output)
```
合成正例通过同 owner、正向资产 A 循环、dust 界内与 2 次实际 DEX 调用；6 个合成反例分别验证错误 payer、失败、dust 超限、非正循环、调用不足与未识别 DEX 均拒绝。

## Git 状态与提交
- 分支：`nevm/n015-koinos`
- Commit SHA：`5b4d4e17`
- Git 状态：`git status --short --branch` -> `## nevm/n015-koinos`（干净工作区）
