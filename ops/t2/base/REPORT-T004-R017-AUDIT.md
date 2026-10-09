[DONE] R017 audit checkpoint（离线；报价/延迟仍在推进，不宣称最终审计完成）
80 个冻结成本样本各有一个成功 receipt；抽查并批量校验了 tx、区块、Liquidate 原始金额与 marketId。
receipt 提供的 L2 gas 与 L1 fee 可计算；80/80 未包含 operatorFee 字段，因此总费未闭合。
当前 quote checkpoint 仅 3 笔：其中 1 笔 WETH→USDC 同块末态报价扣已知 L2+L1 费后约 +$0.563 代理值，不是可执行或已实现利润。
历史价格 nearest-prior 无未来点；两侧 stale sensitivity 已复核。成本与延迟 worker 持续运行，见下方 checkpoint 限制。

## 样本与 receipt 实核

冻结 manifest：`/Volumes/My Passport/Local-Migrations/base-research-data/T-004/R017/costs/sample_manifest.json`，SHA-256 `bd8beebadb6ae176cf63aecc12425f82dad326a176919e7a47b98dfebd7c3a0a`，2026-10-09T00:37:50Z 创建；链 ID 8453；样本窗 2026-09-09T00:18:22Z 至 2026-10-09T00:18:22Z；seed `R017-BASE-costs-20261009T0040Z`。四个现价快照 repaid 桶各选 20 个 distinct tx（共 80），另有 30 个 <$1k 跨线候选；每笔保留同 tx 全部 liquidation event。

receipt 汇总 `/Volumes/My Passport/Local-Migrations/base-research-data/T-004/R017/costs/receipt_fetch_summary.json`：80/80 成功、0 reused、0 failed、1,514,517 bytes，`rpc_receipt_begins_delta=87`。在 canonical ledger 窗口 00:37:45–00:41:50Z 实拆到 87 个唯一 request：80 `base_public` begin+success、6 `base_publicnode` begin+HTTP 403、1 `base_tenderly` begin+transport error；失败项没有足够 params 供本审计可靠映射到具体 tx。80 个 receipt 与 80 个 metadata 文件一一对应，所有成功元数据的 provider 为 `base_public`。

离线逐个比较 80 条 receipt 与 manifest target：80/80 transactionHash 相符、receipt blockNumber 与目标事件 block 相符、status=1；80/80 在目标 logIndex 只找到一个 Morpho Blue Liquidate topic `0xa4946ede…57a67e41`，topic 中 marketId 相符，data word 0 的 repaidAssets 与 word 2 的 seizedAssets 均逐字节转整数后相符。loan/collateral token 地址、decimals、方向取自 manifest 的资产元数据，未做新的链上 decimals 核验。RPC ledger 将 80 成功请求标为 `chain=base`；manifest chainId 为 8453。样本 receipt 例：

- `0x0273…f423`，block 51357175，USDC(6) repaid `40494291` / cbXRP(6) seized `35967561`，status 1，gasUsed 344429、effectiveGasPrice 67355573、l1Fee 3100672837；request `6b0202a6969641ac8e371bd05bf20124`。
- `0xd35f…278b`，block 51425063，WETH(18) repaid `16540756692952650` / AFAKE(18) seized `22521262071031653981`，status 1；request `74642f926a744e95a9046ff84fe971af`。
- `0x5c80…c08af`，block 51863954，USDC(6) repaid `94142214` / AERO(18) seized `126815945875301216019`，status 1；request `0a9ac792863944f6a87dbaae092c35fb`。

80 笔都包含 `gasUsed`、`effectiveGasPrice`、`l1Fee`，没有一笔含 `operatorFee`。本审计按交易一次计算已知费用 `gasUsed × effectiveGasPrice + l1Fee`，80 笔已知分项合计 `669485357551911902 wei`；不能把缺失 operatorFee 当 0，也不能称该和为完整总费用。样本共有 210 个 liquidation event keys；29 个 target tx 含多于一个 event（额外 130 行）。全 tx fee 对某一目标 event 单独做门槛测试可作为保守成本承担方式；若把同一 tx 全费分摊给多个事件后再相加会重复计费，不能这样汇总。

## 报价 checkpoint 与一笔示例

唯一已有 quote 文件为 `/Volumes/My Passport/Local-Migrations/base-research-data/T-004/R017/costs/quote_probe/probe_results.json`，SHA-256 `8253e51b6a3f844577ce14e1a23206c09dc85802184b2156a8b01b6499ede73d`，19 条结果含 head/code/pool/quote 请求与三个 target summary。完整费用/报价分层产物尚未出现，因此这里只审核已落盘的三笔，不将其外推至 80 笔。

- `0x763f…0ab4`，Liquidate event `:249`、block 52344640，manifest 方向 USDC(6) repaid `13427054`、WETH(18) seized `5807481140901426`。quote 输入 amount 与 seized raw 完全相同，输出单位为 loan token USDC raw。fee 500/3000/10000 pool 均存在；同一 block tag 的三个 Quoter 输出分别 `13997274 / 13993662 / 13999952` raw USDC，选最大路线的粗毛差为 `572898` raw USDC = `0.572898 USDC`。该笔 batch_events=1，不存在跨事件费用重复归属。
- 同 receipt 已知 L2 fee `559371 × 6926392 = 3874422819432 wei`，L1 fee `46738244193 wei`，共 `3921161063625 wei`。按该事件前最近历史小时点（WETH `$2434.6460248`、USDC `$0.9996080354`，两者 age 均 3,427 秒）换算：L2+L1 已知费用约 `$0.00954664`，quoted gross 约 `$0.57267344`，扣已知两项后约 `$0.56312681`。此估值假设历史 USD 点可作计价近似；operator fee 仍未知，USDC 不强行按 1 美元固定。
- 这是事件所在 block 的 block-end Quoter 状态，可能已受本交易及同块其他交易影响；不能称交易前可执行报价、成交净利或机会证明。另一个 cbADA→USDC target 的 fee 10000 pool 存在但 Quoter 失败；JitoSOL→USDC 三个测试 fee pool 均不存在，故二者输出 unknown，不当 0。

## 历史价格、GraphQL 发现来源与 worker checkpoint

R017 价格点原始文件为 `/Volumes/My Passport/Local-Migrations/base-research-data/T-004/R017/rewards/raw/asset_history_30d_hourly.json`，SHA-256 `217b41d6d693b1d229bbd5ca64daca8f10a0bdd2049a59f388868ef01bcdcbe3`，1,564,023 bytes。该任务的历史价格 discovery 共识别 6 个 Morpho GraphQL POST（不含旧 R016 的 28 个请求）：schema 3、WETH hourly/day 探测 2、60 asset hourly 批量 1。首个 begin `dbc87aa5c6ff401c9c74a20be848e092` 于 00:37:09.387885Z，最后成功 `8d54e855db09419e8c2fa58659834c20` 于 00:40:05.949944Z；6/6 success，全部 SHA/attempt 在同目录 schema、history_probe、meta 文件保存。六份原始 GraphQL body 总计 1,599,313 bytes。60/60 asset series 返回 43,072 点。事件估值 2,384 行中 2,108 行两资产均有价，276 unknown；逐行 loan/collateral price timestamp 均不晚于事件时间，检查 future=0、negative age=0。按两侧最旧 age=max(loan,collateral)，>1h 20 行、>6h 1 行；同时两侧≤1h 的 gross 子集 n=2,088，中位 `$14.2625` / P90 `$584.0452`；同时≤6h n=2,107，中位 `$13.7444` / P90 `$578.0113`。上述均为历史价格代理，不是块内 oracle/DEX 执行价。

成本探测 summary 于 00:43:39Z；延迟任务仍活跃。本次只读到 delay run_1（1 target、1 incomplete rate call）及新 observations checkpoint `observations_20261009T005050Z.json`（3 targets、6 successful snapshots）；延迟前态覆盖尚未收敛。run_1 的同一 N−1 block header timestamp 与 market.lastUpdate 均为 1789503695，按脚本逻辑 borrowRateView 应跳过并设 rate=0；但 meta 记了无 request_id 的 `irm_rate_at_51357174` 错误。canonical ledger 00:49:03 有 code3 attempt `5dfe9e9740384427a62efcf41505bc4c`，发生在记录中的 market query 前，不能确定它就是该失败行。tuple 签名、IRM 地址与 block tag 均与现存 R015 脚本一致；具体失败请求关联是证据缺口，已通知 T004/root。此 checkpoint 不改 cost/delay worker 文件，待最终 audit 复核后续产物。

操作记录：此前一次极小型测试 stdout 曾写入 `/tmp/r017.out`；非密钥且非数据页，未清理。外置 R017 raw 保留原状。本报告只增加离线审计摘要。
