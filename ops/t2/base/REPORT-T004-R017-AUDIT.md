[DONE] R017 离线审计收口：成本线停止；177/210 quote events 只留内存，没有逐笔checkpoint，不能验收。
80 个冻结成本样本各有一个成功 receipt；已知L2+L1费用和四桶分布均复核，operatorFee仍未见。
receipt 提供的 L2 gas 与 L1 fee 可计算；80/80 未包含 operatorFee 字段，因此总费未闭合。
仅 1/80 target 有可复核指定路由报价；其 WETH→USDC block-end quote 扣已知L2+L1费后约 +$0.563 代理值，不是交易前可执行或已实现利润。
历史价格 nearest-prior 无未来点；30/30 延迟快照已核。未保存的177条不计入证据，其余目标净额unknown；本报告不宣称净利或采集完整。

## 样本与 receipt 实核

冻结 manifest：`/Volumes/My Passport/Local-Migrations/base-research-data/T-004/R017/costs/sample_manifest.json`，SHA-256 `bd8beebadb6ae176cf63aecc12425f82dad326a176919e7a47b98dfebd7c3a0a`，2026-10-09T00:37:50Z 创建；链 ID 8453；样本窗 2026-09-09T00:18:22Z 至 2026-10-09T00:18:22Z；seed `R017-BASE-costs-20261009T0040Z`。四个现价快照 repaid 桶各选 20 个 distinct tx（共 80），另有 30 个 <$1k 跨线候选；每笔保留同 tx 全部 liquidation event。

receipt 汇总 `/Volumes/My Passport/Local-Migrations/base-research-data/T-004/R017/costs/receipt_fetch_summary.json`：80/80 成功、0 reused、0 failed、1,514,517 bytes，`rpc_receipt_begins_delta=87`。在 canonical ledger 窗口 00:37:45–00:41:50Z 实拆到 87 个唯一 request：80 `base_public` begin+success、6 `base_publicnode` begin+HTTP 403、1 `base_tenderly` begin+transport error；失败项没有足够 params 供本审计可靠映射到具体 tx。80 个 receipt 与 80 个 metadata 文件一一对应，所有成功元数据的 provider 为 `base_public`。

离线逐个比较 80 条 receipt 与 manifest target：80/80 transactionHash 相符、receipt blockNumber 与目标事件 block 相符、status=1；80/80 在目标 logIndex 只找到一个 Morpho Blue Liquidate topic `0xa4946ede…57a67e41`，topic 中 marketId 相符，data word 0 的 repaidAssets 与 word 2 的 seizedAssets 均逐字节转整数后相符。loan/collateral token 地址、decimals、方向取自 manifest 的资产元数据，未做新的链上 decimals 核验。RPC ledger 将 80 成功请求标为 `chain=base`；manifest chainId 为 8453。样本 receipt 例：

- `0x0273…f423`，block 51357175，USDC(6) repaid `40494291` / cbXRP(6) seized `35967561`，status 1，gasUsed 344429、effectiveGasPrice 67355573、l1Fee 3100672837；request `6b0202a6969641ac8e371bd05bf20124`。
- `0xd35f…278b`，block 51425063，WETH(18) repaid `16540756692952650` / AFAKE(18) seized `22521262071031653981`，status 1；request `74642f926a744e95a9046ff84fe971af`。
- `0x5c80…c08af`，block 51863954，USDC(6) repaid `94142214` / AERO(18) seized `126815945875301216019`，status 1；request `0a9ac792863944f6a87dbaae092c35fb`。

80 笔都包含 `gasUsed`、`effectiveGasPrice`、`l1Fee`，没有一笔含 `operatorFee`。本审计按交易一次计算已知费用 `gasUsed × effectiveGasPrice + l1Fee`，80 笔已知分项合计 `669485357551911902 wei`；不能把缺失 operatorFee 当 0，也不能称该和为完整总费用。样本共有 210 个 liquidation event keys；29 个 target tx 含多于一个 event（额外 130 行）。全 tx fee 对某一目标 event 单独做门槛测试可作为保守成本承担方式；若把同一 tx 全费分摊给多个事件后再相加会重复计费，不能这样汇总。

按 manifest 四桶各 20 个交易，已知 L2+L1 fee 的分布（wei；operatorFee 仍未知）：<$100 中位 `49774682709460`、P90 `451417735809856`；$100–<$1k 中位 `73526876221722`、P90 `1383877642255722`；$1k–<$10k 中位 `52055582943675.5`、P90 `14298825691932955`；≥$10k 中位 `394955566758464`、P90 `106595620719358306`。全样本中位 `73319358727408.5`，P90 `6448558688265669`。已知费用总额的前 5 笔占 85.83%，合计 `574616380394145096 wei`，说明 `0.669485357551911902 ETH` 的和被少数极端 gas-price/费用交易主导，不能代表桶内典型成本。原始最大五笔（fee=gasUsed×effectiveGasPrice+l1Fee）：

| tx | gasUsed | effectiveGasPrice (wei) | L1 fee (wei) | 已知 L2+L1 (wei) |
|---|---:|---:|---:|---:|
| `0xa778c23ea8dd217aa95b833e2779c387ef0064e5db462f33f958f6d60fb7aed2` | 808733 | 214108521874 | 142232811303 | 173156769453536945 |
| `0x80e8070fe1ef22040525468af554c8f2a943bcfc9d92c1795c423d75a13d62b9` | 1848931 | 59713056780 | 6144986679 | 110405327930288859 |
| `0x0301e21c9e22d6536d6c113b6cb440fd8e3a667b3deff8a372e30161c9b8192d` | 672283 | 158557611494 | 33991337504 | 106595620719358306 |
| `0x9a2c2b0b99880a99ef1a1375fbb29f816864fbbd906f49985c8d7d31bf6b48af` | 724478 | 139564198069 | 33291307370 | 101111224379940352 |
| `0x3b5ae7fb833b5d092f3a3f5e7ea33ba0f999a61464c9ca331a2641de65a0ba38` | 755868 | 110267169759 | 12839624822 | 83347437911020634 |

这五笔已知费用主要由 L2 `gasUsed×effectiveGasPrice` 构成；该描述仅是 receipt 字段分解，operator fee 缺失仍未补零。30 笔小额跨线目标与 80 笔主样本的 tx 集合交集为 30/30，没有增加 receipt 覆盖。

## 报价 checkpoint 与一笔示例

唯一已有 quote 文件为 `/Volumes/My Passport/Local-Migrations/base-research-data/T-004/R017/costs/quote_probe/probe_results.json`，SHA-256 `8253e51b6a3f844577ce14e1a23206c09dc85802184b2156a8b01b6499ede73d`，19 条结果含 head/code/pool/quote 请求与三个 target summary。完整费用/报价分层产物尚未出现，因此这里只审核已落盘的三笔，不将其外推至 80 笔。

- `0x763f…0ab4`，Liquidate event `:249`、block 52344640，manifest 方向 USDC(6) repaid `13427054`、WETH(18) seized `5807481140901426`。quote 输入 amount 与 seized raw 完全相同，输出单位为 loan token USDC raw。fee 500/3000/10000 pool 均存在；同一 block tag 的三个 Quoter 输出分别 `13997274 / 13993662 / 13999952` raw USDC，选最大路线的粗毛差为 `572898` raw USDC = `0.572898 USDC`。该笔 batch_events=1，不存在跨事件费用重复归属。
- 同 receipt 已知 L2 fee `559371 × 6926392 = 3874422819432 wei`，L1 fee `46738244193 wei`，共 `3921161063625 wei`。按该事件前最近历史小时点（WETH `$2434.6460248`、USDC `$0.9996080354`，两者 age 均 3,427 秒）换算：L2+L1 已知费用约 `$0.00954664`，quoted gross 约 `$0.57267344`，扣已知两项后约 `$0.56312681`。此估值假设历史 USD 点可作计价近似；operator fee 仍未知，USDC 不强行按 1 美元固定。
- 这是事件所在 block 的 block-end Quoter 状态，可能已受本交易及同块其他交易影响；不能称交易前可执行报价、成交净利或机会证明。另一个 cbADA→USDC target 的 fee 10000 pool 存在但 Quoter 失败，probe 没有 request_id/attempt_id，不能与 ledger 请求逐项关联；JitoSOL→USDC 三个测试 fee pool 均不存在，故二者输出 unknown，不当 0。

## 成本与历史价格审计

## 成本线最终停止与报价覆盖

成本线停止证据见 T005 的 `REPORT-T004-R017-COSTS.md` 及外置汇总 `/Volumes/My Passport/Local-Migrations/base-research-data/T-004/R017/costs/analysis_summary.json`（SHA-256 `d7f4c42a5cdab24291a5be0efec1a50c359a3dfdac86ba1fd77a7c76787dbf86`，96,104 bytes）。停止 stdout 为 `events_progress=177/210, eth_calls=293, ok=176, errors=117`；对 session 18058 的 Ctrl-C 在 RpcPool endpoint cooldown sleep 中收到 `KeyboardInterrupt`，其后没有发下一次网络请求。177条结果仅在内存，没有逐条raw/meta/checkpoint，`selected_batch_event_quotes.json` 不存在，故全部排除而记 unknown；这是一轮未持久化交付缺口，不能把它计为第二次失败，也不能宣称可从该进度恢复。新增 quote 脚本只是离线草案：预算前检查不等价于 pool 内多个物理 begin 的硬限制，resume 也不能精确匹配所有子请求/块许可；未经联网验证，不构成177条恢复或采集保证。

已落盘汇总的历史小时价 gross 与已知 L2+L1 fee（历史价为nearest-prior代理，fee按整笔receipt归目标事件；operator fee仍未知）如下。此列 gross−fee 不扣DEX兑换成本，绝非净利；79/80个 target 无可复核指定路由quote。

| 冻结现价桶 | 样本tx | 历史gross已知 / unknown | 收据L2+L1 fee USD median / P90 | gross USD median / P90 | gross−整笔fee median / P90（无DEX） | 可复核路线quote |
|---|---:|---:|---:|---:|---:|---:|
| <$100 | 20 | 15 / 5 | $0.1278 / $1.2004 | $2.5902 / $11.7325 | $1.3434 / $9.5583 | 1；其余19 unknown |
| $100–<$1k | 20 | 20 / 0 | $0.1785 / $3.6251 | $40.0992 / $121.5785 | $39.7846 / $121.1453 | 0；20 unknown |
| $1k–<$10k | 20 | 20 / 0 | $0.1288 / $38.5612 | $448.9966 / $616.8718 | $424.3292 / $609.3315 | 0；20 unknown |
| ≥$10k | 20 | 20 / 0 | $0.9812 / $261.5084 | $6,039.6973 / $14,236.2615 | $5,964.3192 / $14,235.9488 | 0；20 unknown |

唯一完整可复核的 target 为事件 `0x763f…:249`（block 52344640，WETH seized 输入→USDC repaid 输出）；三种 V3 fee quote 取最好值后 gross `$0.57267344`，该tx已知 L2+L1 fee `$0.00954664`，目标事件粗差 `$0.56312681`。这是 block-end Quoter 状态，不是prestate可执行报价；该tx单事件，未涉及batch分摊。其余历史gross为历史小时价代理，不能代替逐事件真实路由或已实现收入。80/80 receipt 的 operatorFee均缺失，不把缺字段当0。

### 统一共享 ledger 冻结

共享 canonical ledger `/Volumes/My Passport/Local-Migrations/base-research-data/shared/base_rpc_requests_20261008T1820.jsonl` 离线按首个 R017 API begin `2026-10-09T00:37:09.387885Z` 至停止前最后 begin `2026-10-09T01:39:00.116620Z` 冻结；共1205 begins/unique request IDs，关联 outcomes 为961 success、243 error、1 pending（`6efd887fa833487db4ea08ec6b22d874`，attempt `a4dadf645d504d8e8b63e8afbc0702ef`，`base_public eth_call` begin 01:01:37.877Z）。1201 的保守共享上限计数从 00:37:45Z 开始，故比“首个API begin”窗口少4个先行请求。汇总区间仍包括共享RpcPool中的其他并发R017 worker，不能精确归属为成本独占请求数；不混入OP历史采集。

该保守共享窗口1201 begins 的 provider 分布：`base_public`934、`base_publicnode`49、`base_developer_access`81、`base_tenderly`51、`alchemy_base`84、`morpho_graphql`2。method分布：`eth_call`782、`eth_chainId`119、`eth_getBlockByNumber`108、`eth_blockNumber`99、`eth_getTransactionReceipt`87、`eth_getCode`4、`morpho_graphql_query`2。chain为Base 1199、multichain GraphQL 2，未计入OP链请求。receipt子集可精确映射87个唯一ID：80个base_public成功、6个base_publicnode 403、1个base_tenderly传输错误；已落盘80个成功receipt ID。GraphQL discovery有6个独立成功POST ID（其中4个早于00:37:45保守窗口）。`probe_results.json` 19行中15个有request ID、4行无ID；ID行中15个唯一，可作为quote调用已留痕下界，不能据此推断所有177个内存结果的链请求数。其余调用仅以共享时段数作为上界，不将服务商attempt臆算为同一target或worker。

delay报告的稀疏筛查与最终追加快照边界见下一节；以上 ledger 计数均为请求尝试(begin)口径，pending不伪造outcome。

## 延迟复核与两条独立快照

R017 价格点原始文件为 `/Volumes/My Passport/Local-Migrations/base-research-data/T-004/R017/rewards/raw/asset_history_30d_hourly.json`，SHA-256 `217b41d6d693b1d229bbd5ca64daca8f10a0bdd2049a59f388868ef01bcdcbe3`，1,564,023 bytes。该任务的历史价格 discovery 共识别 6 个 Morpho GraphQL POST（不含旧 R016 的 28 个请求）：schema 3、WETH hourly/day 探测 2、60 asset hourly 批量 1。首个 begin `dbc87aa5c6ff401c9c74a20be848e092` 于 00:37:09.387885Z，最后成功 `8d54e855db09419e8c2fa58659834c20` 于 00:40:05.949944Z；6/6 success，全部 SHA/attempt 在同目录 schema、history_probe、meta 文件保存。六份原始 GraphQL body 总计 1,599,313 bytes。60/60 asset series 返回 43,072 点。事件估值 2,384 行中 2,108 行两资产均有价，276 unknown；逐行 loan/collateral price timestamp 均不晚于事件时间，检查 future=0、negative age=0。按两侧最旧 age=max(loan,collateral)，>1h 20 行、>6h 1 行；同时两侧≤1h 的 gross 子集 n=2,088，中位 `$14.2625` / P90 `$584.0452`；同时两侧≤6h n=2,107，中位 `$13.7444` / P90 `$578.0113`。上述均为历史价格代理，不是块内 oracle/DEX 执行价。

截至 01:12:53Z，R017 delay 修正版已处理固定 manifest 30/30 targets（T004确认完成；checkpoint的`stop_reason`仍为null），53/53 block snapshots 为 success；checkpoint `/Volumes/My Passport/Local-Migrations/base-research-data/T-004/R017/delay/meta/checkpoint_20261009T010150Z.json` (10,597,487 bytes, SHA-256 `5c7764b2c0ccaac677c2cf002d4d0c90ad3bf44d809df7ba3bb2fb05cd85b345`) 和同批 observations (4,876,316 bytes, SHA-256 `f2b4dbd42a9a900f1282b3c491231ed46df5327c63351a21d1beb1bcac08785b`) 保存了实际字段。离线核验 53/53 header number 与请求 block 相符、timestamp 存在且 `market.lastUpdate ≤ header.timestamp`；checkpoint计406个success、7个error。36 个需要计息的 borrowRateView 均成功、有 request_id 并使用相同 block tag，另 17 个 rate 调用按 timestamp==lastUpdate 合理跳过。顶层保留 7 个无 request_id 的 rate error 记录；对每个失败 block，均存在同 market / 同 block 的成功 rate snapshot，未把 error 视为 0。旧 run_1 的 1 target 失败仍记录作关联异常，不视作正确 rate 结果。R017 门槛以区块计：要求至少 2 blocks（约 4 秒），不能写成“至少 2 秒”；19/30 个 N−1 healthy 样本的 median bracket upper 为 2 秒（≤1 block），因此未证明跨过 2-block 门槛，但也不能据此排除恰好 2 秒边界。延迟抽样先按 1/2/4/8/16 block-end 做稀疏初筛，之后补了与候选跨线相邻的 block 快照；它仍不能把区块末观察等同于交易内部首次跨线时间，也未证明精确16-block latency。

对两条快照另做独立整数复算（直接使用保存的 market/position/oracle/rate 原始字段，未调用 delay worker 的计算函数）：elapsed=0 的 `0xd82eea…ad68:175` 在 N−1 block 52342203，rate=0，市场借款资产 `56681851796619`、借款份额 `54159346860896214962`，账户 borrowShares `21757209500500`，抵押 `27061574`、oracle `1354830000000000000000000000000000000`、LLTV `625000000000000000`。零 elapsed 时 accrued assets 不变；按 Morpho 虚拟份额换算 `ceil(shares×(assets+1)/(totalShares+1e6))` 得 debt `22770565`，collateral value `36663832`，max borrow `22914895`，healthy=true，与快照一致。elapsed>0 的 `0xe2fb4d…05ae:564` 在 N−1 block 51891380，rate `252290460688`/s、elapsed `238614`；按 WAD 整数 Taylor 三项 `first + floor(first²/(2WAD)) + floor(second×first/(3WAD))` 得 interest factor `62048419419542608`，accrued assets `12351269907051583831`；虚拟份额向上换算 debt `9010694550524118162`。抵押价值 `10296831690037734669`、LLTV `860000000000000000` 得 max borrow `8855275253432451815`，healthy=false；均与快照字段逐项相符。这两点只验证公式实现，不代表延迟分布。

停止后quote raw仍只有19条调用结果/15个唯一 request IDs及3个target摘要，其中summary计1个target有可复核指定路线quote；177/210 in-memory quotes不属于持久证据。costs summary SHA和停止 stdout、未落盘限制已在本报告注明。延迟线30/30已完成并在上文核算。本独立审计不改 cost/delay worker 文件。

操作记录：此前一次极小型测试 stdout 曾写入 `/tmp/r017.out`；非密钥且非数据页，未清理。外置 R017 raw 保留原状。本报告只增加离线审计摘要。
