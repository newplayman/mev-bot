[DONE] R017 固定30笔小额清算区块末健康度抽核完成。
固定样本 30/30 个 distinct tx、30 borrower、12 market：<$100 20笔，$100–1k 10笔（采样桶使用 R017 清单当前 USD 代理）。
事件前 N−1 状态 30/30 完整：19 healthy、11 unhealthy；其中 4 笔 N−2 与 N−1 均为 unhealthy block-end，1 笔在最早 N−16 点仍 unhealthy。
按真实头部时间戳的最近 block-end bracket，中位上界为 2 秒（约1块），未达R017的≥2块门槛；交易内部跨线时刻仍未知。
该固定小额样本未满足“延迟中位数≥2块”的门槛；它不证伪全市场，也不等于可达净利结论。

## 范围与方法

固定采样来自 R017 30 天清算成本 manifest，seed=`R017-BASE-costs-20261009T0040Z`，manifest SHA-256=`bd8beebadb6ae176cf63aecc12425f82dad326a176919e7a47b98dfebd7c3a0a`。30 个目标 tx 全部与 80 笔成本样本重叠；当前美元桶仅为采样分层代理，不是历史美元价，也不是全仓债务桶。样本按 manifest 固定选择，不另挑盈利事件。完成后共 30 distinct tx、30 distinct borrower、12 markets。

对每个事件在 N−1 以及不健康样本的必要较早点，使用同一 marketId/borrower 读取 position、market 六字段、oracle price 和所需的 IRM `borrowRateView`，并校验返回 header.number 等于请求块、market.lastUpdate 不晚于 header.timestamp。计算沿用 R015 / Morpho Blue 官方清算健康逻辑：

- `elapsed = header.timestamp − market.lastUpdate`；若为 0，应计利息为 0，否则使用官方 IRM `borrowRateView` 和 `wTaylorCompounded`。
- `accruedBorrowAssets = totalBorrowAssets + floor(totalBorrowAssets × interestFactor / 1e18)`；以 1 虚拟资产、1e6 虚拟 shares 向上取整 borrower 债务资产。
- 抵押价值先按 oracle `price()` / `1e36` 向下取整，再乘 LLTV / `1e18` 向下取整。债务高于该上限记为 block-end unhealthy。

所依据的执行与健康机制见 Morpho 官方 [`Morpho.sol`](https://github.com/morpho-org/morpho-blue/blob/main/src/Morpho.sol#L318-L333)，其清算流程在执行时检查利息、oracle 与仓位健康；具体历史快照字段及复算式也见本树 [R015 健康度报告](REPORT-T004-R015-DELAY.md) 和 [R015 计算脚本](../../../tools/t004_r015_health_probe.py)。

R017 的 position/market/oracle 状态读取共 53 个完整快照，来源均为 `base_public`；其中 36 个 `borrowRateView` 实读成功，17 个因 `elapsed=0` 按公式跳过。另经 `base_publicnode` 对 30 个 liquidation block 读取真实 header，30/30 成功，header 时间戳与 manifest event timestamp 全部相同；N−1 到 N 的头部时间差 30/30 为 2 秒。未用 N 块结束健康度冒充交易执行前状态：N 事件只作为 liquidation 成功发生的终点，精确 transaction-internal prestate 不在本任务读取范围。

首轮曾因 snapshot 的 `finally` 在 IRM 读取前恢复 exact-block permit，导致本地 `No eligible endpoint` guard；旧 raw/meta 保留，缺失样本按 event key 续跑。修正后的 snapshot 将 IRM call 也置于逐块内存许可内并在 finally 恢复原始 endpoint 配置；补了两个离线回归测试。最终 30 条事件的 N−1 与所需前序 snapshot 均完整。旧累计 metadata 中 7 条 `No eligible endpoint for chain base` 是本地路由 guard、无实际 provider request ID，不计作公共节点失败；修复后对应样本已复取完成。采集全程只用公共池，没有 Alchemy 成功请求。

## 30 笔区块末观测

秒数列是以实际 header timestamp 衡量“最近健康/不健康 block-end 状态到事件块”的观察 bracket，不是精确首次跨线时刻。`N−1 healthy` 的 `[0,2]` 表示 N−1 块末仍健康，而清算在 N 块；同一块内的借还/抵押变动仍可能改变执行前状态。较早相邻状态边界同样不保证中间每笔交易前状态未重置。

| 事件 key（tx 前缀:logIndex） | 桶 | 最近观测 | 到 N 事件的 header 时间 bracket |
|---|---|---|---:|
| `0x5c8051a9…:207` | <$100 | N−1 健康 | 0–2 秒 |
| `0xb7054f32…:12` | <$100 | N−1 健康 | 0–2 秒 |
| `0x763f6664…:249` | <$100 | N−2 健康 → N−1 不健康 | 2–4 秒 |
| `0xa0eb5e89…:521` | <$100 | N−1 健康 | 0–2 秒 |
| `0x0058d653…:1753` | <$100 | N−1 健康 | 0–2 秒 |
| `0xb6f6ffb4…:310` | <$100 | N−2 健康 → N−1 不健康 | 2–4 秒 |
| `0x0273a821…:1771` | <$100 | N−2 健康 → N−1 不健康 | 2–4 秒 |
| `0xd35f8670…:7` | <$100 | N−1 健康 | 0–2 秒 |
| `0xd82eea37…:175` | <$100 | N−3 健康 → N−2 不健康 | 4–6 秒 |
| `0x92118253…:499` | <$100 | N−1 健康 | 0–2 秒 |
| `0x00fa86a2…:413` | <$100 | N−1 健康 | 0–2 秒 |
| `0xed50b97b…:1429` | <$100 | N−1 健康 | 0–2 秒 |
| `0xbb9d0dbc…:36` | <$100 | N−1 健康 | 0–2 秒 |
| `0x75135cda…:1828` | <$100 | N−1 健康 | 0–2 秒 |
| `0xe2fb4df0…:564` | <$100 | N−2/N−1 均不健康；N−4/N−8/N−16 采样点也不健康 | 观测窗起点删失；未找到更早健康点 |
| `0xbd703b99…:1593` | <$100 | N−1 健康 | 0–2 秒 |
| `0xdab55f8f…:727` | <$100 | N−7 健康 → N−6 不健康 | 12–14 秒 |
| `0x2f5f733d…:287` | <$100 | N−2 健康 → N−1 不健康 | 2–4 秒 |
| `0x7f2c7bf2…:699` | <$100 | N−1 健康 | 0–2 秒 |
| `0xc4b39f70…:120` | <$100 | N−3 健康 → N−2 不健康 | 4–6 秒 |
| `0x3d17ee97…:320` | $100–1k | N−2 健康 → N−1 不健康 | 2–4 秒 |
| `0xa592271b…:373` | $100–1k | N−1 健康 | 0–2 秒 |
| `0x13e4cb93…:711` | $100–1k | N−1 健康 | 0–2 秒 |
| `0x79e53719…:2` | $100–1k | N−1 健康 | 0–2 秒 |
| `0xb02f0486…:1049` | $100–1k | N−2 健康 → N−1 不健康 | 2–4 秒 |
| `0x5e37b993…:540` | $100–1k | N−1 健康 | 0–2 秒 |
| `0xfc37f75b…:1207` | $100–1k | N−1 健康 | 0–2 秒 |
| `0x2f034668…:963` | $100–1k | N−1 健康 | 0–2 秒 |
| `0xf6daba70…:604` | $100–1k | N−2 健康 → N−1 不健康 | 2–4 秒 |
| `0x1091af9d…:557` | $100–1k | N−1 健康 | 0–2 秒 |

分桶结果：<$100 的 N−1 为健康 12/20、不健康 8/20；其中 4 笔 N−2 与 N−1 均为 block-end 不健康，1 笔更早采样点观测窗起点删失。$100–1k 的 N−1 为健康 7/10、不健康 3/10，3 笔都在 N−2 健康。全样本最近状态 bracket 的区间计数为 `[0,2]` 19 笔、`[2,4]` 7 笔、`[4,6]` 2 笔、`[12,14]` 1 笔、观测窗起点删失 1 笔。两桶的 bracket 中位上界均为 2 秒；中位精确值仍 unknown。

4/30 的 N−2 与 N−1 块末均不健康，是唯一能满足“至少两个连续不健康块末观测”这一近似筛选的事件组；但样本整体 19/30 在 N−1 块末仍健康，1/30 观测窗起点删失。因此按块末近似区间，30笔小额样本的中位上界≤1块（实测2秒/块），未达到R017要求的≥2块（约4秒）。该判断只适用于固定采样的 block-end 健康观察；不代表全市场或历史首次跨线延迟。缺少 borrower 在各快照间的逐笔 Borrow/Repay/Withdraw 事件对照，也没有交易内部 prestate，无法证明观测区间内持续不健康或排除中途重置。

## 复现与资源

- 固定清单：`/Volumes/My Passport/Local-Migrations/base-research-data/T-004/R017/costs/sample_manifest.json`，SHA-256 `bd8beebadb6ae176cf63aecc12425f82dad326a176919e7a47b98dfebd7c3a0a`。
- 30 笔最终快照与所有记录请求 ID：`/Volumes/My Passport/Local-Migrations/base-research-data/T-004/R017/delay/meta/run_30_20261009T010150Z.json`，SHA-256 `2eca5620a924498dabc3a9547cf834c1ab93a25b8991393e14b513639ece4367`。54 MB 是整个 delay 外置目录当前体量（含各保留旧 checkpoint 与 raw），低于 200 MB。
- liquidation event block 的真实头：`/Volumes/My Passport/Local-Migrations/base-research-data/T-004/R017/delay/meta/event_headers_20261009T011456Z.json`，SHA-256 `0785d9d73b846c658a44b962e482eed85072a2675d50a9bbcb87f5f6f3c1c926`；30/30 成功，header 与 event timestamp 一致。
- 首个重算 N−1/N−2 request ID 示例：`0x0273…:1771` 的 `position_at_51357174=a269fdcf…`、`market_at_51357174=ac116589…`、`oracle_at_51357174=8d5570bc…`；N−2 的 `position=428f6128…`、`market=6145a5bc…`、`oracle=25502e9b…`、`borrowRateView=36ad58a0…`。完整 request/attempt ID、tag、结果、raw 路径均在上述 run JSON。
- R017 累计公共 ledger 从首个本任务 request 行起到 event-header 核验的保守 upper bound 为 771 begins；该区间包含其它并发 Base 任务，不能当作本任务独占用量。当前 run metadata 中有 406 条成功 query response 与 7 条本地 `No eligible endpoint` guard error row（没有 begin ID），另 30 个 event header request 全成功。无 Alchemy 成功请求。
- 实际命令：`python3 tools/t004_r017_delay.py --limit 30 --resume`（30/30，run `successful_queries=406`, old/local-guard `failed_queries=7`, exit 0）；`python3 tools/t004_r017_delay.py --limit 30 --event-headers`（30 成功、0 错）；`python3 -m py_compile tools/t004_r017_delay.py`（exit 0）；`python3 tests/research_base/test_t004_r017_delay.py -v`（2 tests OK）。`ps aux | grep '[t]004_r017_delay.py'` 无采样进程输出。

修复后的离线回归覆盖：elapsed>0 的 borrowRateView 只在目标块临时 permit 内发出，成功后恢复 archive/probe/capability；header.number 或 market.lastUpdate 与请求块时间不一致时，snapshot 不产生 healthy 字段。另在最终网络任务结束后将完整、可解码零 position 视为“尚未建仓”证据，而非 endpoint 故障；本次 53 个最终快照里没有 zero borrowShares+zero collateral 样本，因此该小修不改变这批结果。首轮不完整 raw、旧 run 与中断 checkpoint 全部保留，没有删除或覆盖。

最终 `run_30_20261009T010150Z.json` 的 `stop_reason` 字段因 resume 实现以 pending 子集长度比较累计30条观察而写成 `unknown`；实际 `processed_targets=30/30`、函数返回 exit 0，采样进程已自然退出。此 metadata 状态缺陷不影响数据；审计时以30条唯一 event key 和进程退出检查为准。脚本现已修正后续 run 的 stop 判定，没有为此重发请求或覆盖旧文件。
