[DONE] T-009

本任务在 Morpho 官方免费 GraphQL API 捕获 Base（chainId 8453）HF<1 的源内结果；最终两页共 183 个唯一仓位、37 个市场，页内 `count` 与实际行数一致。
API 分页采集于 2026-10-09 02:09:30–02:09:35Z，非原子快照；不健康持续时长均记 unknown。链上最多核对 4 个完整市场样本，1 个因参数调用失败未完成且未重试；无证据支持日均净利结论。

## 结论

- API 源返回的 183 行均严格 `healthFactor < 1`，最小 `1.2720460427835535e-17`、最大 `0.9972506557235422`；位置与市场均 `listed=false`。183/183 的 raw collateral 与 borrow 都非零；USD 值缺失分别为 49、13 行。`listed=false` 不等于可行动或不可行动。
- 这是一组分页期间的 indexed-state 结果，不是同一块高度的原子全集。分页 `countTotal=183` 一致、skip=0/100、count=100/83、ID 唯一；动态变化仍可能导致漏项。position state timestamp 为 02:09:31–02:09:36Z；market state block 为 52,361,077–52,361,106、时间 02:05:01–02:05:59Z。
- 当前链头检查在 Base block `52361315`，header number 与 `eth_blockNumber` 一致，header time `2026-10-09T02:12:57Z`。API market state 落后 209–238 blocks / 418–476 秒；position state 时间比该 header 早约 201–206 秒且 API 未给 position block number。chain-check 中每个 `market.lastUpdate <= header.timestamp`，未来时间会判 invalid，不用 `max(0, elapsed)` 吞掉。当前不健康持续时长仍是 **unknown**；两个端点的差不能证明连续不健康。
- 37 个市场中，API 市场级 `badDebt` 有 10 个非零；它是市场聚合值，不归因于任何账户。PT-USR/USDC 为 `$3,391.49`，RLP/USDC 为 `$555,265.999`，USR/USDC 为 `$36,428,108.06`。sAMM 市场 `badDebt=0`，但 `realizedBadDebt≈$98,703.17`。`badDebt`、`realizedBadDebt` 不与单个 HF 仓位混为一谈。

## 有限链上核对与 cap 上界

4 个成功候选都固定在同一 Base block `52361315`。按 Morpho LIF 整数公式 `min(1.15, 1/(0.7 + 0.3*LLTV))` 估算，full-collateral seize 时最大可偿还 cap 为 `min(accruedDebt, collateralLoanValue/LIF)`；这只是理论毛奖励上界，不含兑换路径、赎回/锁定、滑点、gas、竞争、token 限制，也不是净利证明。

| 市场样本 | HF(API / 链上估算) | LLTV | collateral 估值 / 累计债务（借款币最小单位） | cap / 毛奖励上界（借款币最小单位） | API 市场坏账（USD） |
|---|---:|---:|---:|---:|---:|
| PT-USR/USDC | 0.05852 / 0.05851 | 0.915 | 8,235,899 / 128,789,277 | 8,025,883 / 210,016（约 $0.210016） | 3,391.49 |
| RLP/USDC | 0.02827 / 0.02827 | 0.86 | 18,837,858,135 / 573,053,150,138 | 18,046,668,093 / 791,190,042（约 $791.19） | 555,266.00 |
| sAMM-USDC/cUSDO | 0.06534 / 0.04839 | 0.86 | 4 / 62 | 3 / 1（约 $0.000001） | 0（realizedBadDebt $98,703.17） |
| AFAKE/WETH | 0.99128 / 0.99128 | 0.86 | 5,468,250,000,000,000 / 4,744,055,433,965,268 | 4,744,055,433,965,268 / 207,985,728,837,726（约 0.00020799 WETH） | 0 |

sAMM 链上 market params 的 collateral ABI 地址是 `0x5fede9d65714907381a76aa9bf949219dd1c5023`；T008 初次 quote 使用了错误的 AERO 地址 `0x940181...`，其三个报价全部排除，不据此判断有无流动性。T008 对 PT/RLP 的即时赎回/锁期核查仍待交叉证据。USDS/USDC 交集单仓 API 为 collateral `113856068744` raw / `$0.0000001137519200`，borrow `2245` raw / `$0.00224413`，HF `0.0000497011`，LLTV `.98`，oracle type `Unknown`，position/market `listed=false`，市场 badDebt `null`；由于抵押估值为 dust，不替换失败样本做链核。

USR/USDC 最大美元抵押用户的链上参数读取未成功，状态 `incomplete_chain_check`，未重试；其 API HF≈0.03279、collateralUsd≈$63,578.02、borrowAssetsUsd≈$21,582,136.65，不可引用 API 估值替代链上 oracle/LLTV 和可执行 cap。sAMM 链上市场 accrued debt 为 62 raw USDC，而 API position state 是 61 raw，市场 state borrow 是 61 raw；报告 cap 采用 pinned-chain shares accrue/up-rounded debt=62，二者不混用。

## T008 离线交叉核验

T008 输入 17 页、3,224 events（3,224 unique）、78 市场；T009 的 37 市场与之精确交集 10 个。交集重点：PT-USR 20 仓、30d/90d 事件 0/2；RLP 8 仓、0/1；sAMM 1 仓、2/2；USDS 1 仓、1/1；AFAKE/WETH 4 仓、267/267；USR/USDC 79 仓、0/3。USDS、sAMM 是当前数据中的近期低地址数交集，但仓位分别只有约 `$0.000000114` 抵押及 4 raw USDC oracle collateral value，均为 dust。PT/RLP/USR 历史 30d 事件为 0 或低频线索，不能外推日收入。

T008 delay 资料仅有一条可报告的 event-specific crossing bracket：market `0x3b3769cf...`（90d 57 events、30d 10、15 liquidators）在该事件观测到 lag 7 healthy、lag 6 unhealthy；当前 T009 快照在该市场 0 仓。它不能代表普遍预警窗口或收益率。

## 请求、完整性与审计

- 使用 `RpcPool.morpho_graphql_query` 免费 API；共 14 个 POST ID（13 success、1 HTTP 400），schema 请求 9/10。分页响应：page 0 request `f77ad70096a74232be1dd19802474c1f`，135,414 bytes，SHA256 `859a9e368e4928e3058141e9890b5c5c865268758dc8403f4dac1966b3cefc07`；page 100 request `07e85389130b4f01aa62906fb98762a0`，113,790 bytes，SHA256 `4957de16a219621733da9ba069b4386097bd0614ea6eaa90dc89c65a8fc08655`。GraphQL error ID `726329cb4b6c4c0db30f0ac89b6bf2f7` 的 body 未由 adapter 保存。
- 首次成功的临时页响应 `0c29259b2c874444a46d9c316a61820c` 因同名重采被覆盖，未能按原 ID 留存；最终两页 raw 与 meta 均保留，结论只依赖最终页对。13 个成功 ID 中 12 个原始 body 归档可用，已记录该缺口，不伪称逐响应完备。
- 匹配共享账本有 25 个唯一 RPC request/attempt，25 begin、25 success：`eth_call` 22、`eth_blockNumber` 2、`eth_getBlockByNumber` 1。含失败参数调用请求阶段中断后，5 个候选只有 4 个完整核对。总 raw 613,571 bytes，meta 67,152 bytes；未达到 150 MB、300 次物理 RPC、200 API 调用预算。没有持续轮询或复观。
- 数据与生成文件位于外置盘 `/Volumes/My Passport/Local-Migrations/base-research-data/T-009/R018/`；核心摘要 `meta/snapshot_summary.json` 与 `meta/market_positions_summary.csv`。GraphQL 查询筛选为 `chainId_in:[8453]`、`healthFactor_lte:1`；最终行全部满足严格 `<1`。API schema 确认了该筛选、position state、market state 与市场级 badDebt 字段。

## 验证

在本工作树运行：

```text
python3 -m py_compile tools/t009_probe.py tools/t009_chain_checks.py tools/t009_analyze_snapshot.py
python3 tools/t009_analyze_snapshot.py
python3 -m unittest tools.test_t009_snapshot -v
```

两个离线测试通过：分页 count/唯一 ID/HF 约束；header=head 与 market.lastUpdate 不晚于 header，并确认只存在一个 incomplete 样本。测试不会访问网络。
