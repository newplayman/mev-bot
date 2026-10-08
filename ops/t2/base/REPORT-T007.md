[DONE] T-007 OP冻结窗口与R-010全801详情核验完成
结论：证据不足以支持三档X的正式影子策略或收入预估；R-010近期120笔中67笔满足严格sender/fee筛选，但费后proxy P90仍低于最小X。
观察：同币129条gross达标数为0；74-pair分页去重1190事件/30日（39.67条/日仅为未证完整性的采集观测），71个异币不可raw相减。
覆盖：R-010详情801/801成功、fee等式801/801；全801 strict 550（3–10月长样本），近30日120详情/67 strict，分别报告不混池。
下一步：只保留有限只读验证source cap与TPDA价格是否共同跨阈；不启动实现/交易，完整策略净利仍unknown。
首版验证命令与输出（2026-10-08T21:17Z历史快照；当前数据见下方更新）：

```text
$ PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=. pytest -q tests/research_base/test_analyze_op_t007.py
....                                                                     [100%]
4 passed in 0.01s

$ PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=. python3 research/base/analyze_op_t007.py
captured_utc=2026-10-08T21:17:22.130767+00:00
cutoff_utc_wall_clock=2026-09-08T21:13:55Z; denominator_days=30
window_end=2026-10-08T21:13:55Z; end_block=157947629
observed_pair_logs_total=801; recent_pair_log_events=120; latest_pair_event_block=157940999; coverage=incomplete
all_captured_R010_details=298/801; recent_detail_count=8; recent_strict_sender_fee_rows=4
each target (0.0001/0.0003/0.001 WETH): observed event gross>=X=0/120; strict sender+fee rows=4; static_condition_count=0; X*count/30=WETH/day scenario=0; verified_strict_count=0; strategy_daily_net_lower_bound=null
```

R-010初始capture快照（已被full801结果补足，仍保留供历史对照）：

```text
$ T007_OUTPUT=/Volumes/My\ Passport/Local-Migrations/base-research-data/T-007/OP-r012/op_t007_candidate.json PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=. python3 research/base/analyze_op_t007.py
captured_utc=2026-10-08T21:52:22.405811+00:00
observed_pair_logs_total=801; recent_pair_log_events=120; latest_available_pair_event_block=157940999
recent_detail_count=8; total_detail_count_currently_captured=414
all three X: actual event gross >= X=0; conditional_static_event_count=0; verified_strict_count=0; strategy_daily_net_lower_bound=null
```

R-010结束后的全量离线命令与stdout（未发请求）：

```text
$ T007_OUTPUT=/Volumes/My\ Passport/Local-Migrations/base-research-data/T-007/OP-r012/op_t007_full801_r014.json PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=. python3 research/base/analyze_op_t007.py
captured_utc=2026-10-08T22:59:18.875818+00:00
recent_pair_log_events=120; recent_detail_count=120; total_detail_count_currently_captured=801
strict_sender_attributed_fee_known_events=67; all target gross>=X=0; conditional_static_event_count=0; verified_strict_count=0; strategy_daily_net_lower_bound=null
```

证据快照（外置）：coverage `/Volumes/My Passport/Local-Migrations/base-research-data/T-007/OP-r012/coverage_summary_r012.json`（generated `2026-10-08T21:58:36.723920Z`）、同币gross `/Volumes/My Passport/Local-Migrations/base-research-data/T-007/OP-r012/same_asset_weth_gross_summary.json`、最大amountIn详情 `/Volumes/My Passport/Local-Migrations/base-research-data/T-007/OP-r012/top-input-details/summary.json`、R-010离线候选 `/Volumes/My Passport/Local-Migrations/base-research-data/T-007/OP-r012/op_t007_candidate.json`。固定窗口为2026-09-08T21:13:55Z至2026-10-08T21:13:55Z；74/74地址处理到窗口边界/不完整状态，88份成功raw、89次尝试（含lost response/recovery）、0连续失败、当前cursor为0、约12.56MB raw。覆盖汇总在统一事件键去重后为1190个事件、1175个tx，25个pair有观察事件，15个跨pair多事件tx（1.2766%；e288页与旧raw重叠的50个event key已去重）；按UTC日分组见同JSON，1190/30=39.67条已观察Swap/日仅为页面观测值，不是全池发生率。最新可见日志新鲜度为37个空页且无index head证据、12个latest visible log早于窗口、23个在窗内、2个晚于截止；故即使cursor为0，也不能宣称Blockscout逐地址索引头完整。

3个WETH/WETH pair已有捕获e288 120、294a 9、64a 0条，共129；三档实际事件gross诊断为0/129。e288的最新API页50条与R009已知末条按blockHash/txHash/index重叠并去重（request `d057100d7b704181b4543b41088b79a1`）；该pair尾部已做API source交叉检查，但不构成独立索引完整性证明。其余71个pair输出非WETH，未做历史估值。R-010最终离线输出于`2026-10-08T22:59:18Z`为801/801唯一详情、801/801 status=ok、fee=gas×price+L1相符、transfer_complete；e288冻结窗口120/120详情，其中67条满足旧严格sender/fee筛选。原capture终端输出`completed_additional=751 total_details=801 failures_stop=False`，在22:59Z前观测完成；最后Blockscout PRO success为22:56:49.874551Z。Canonical ledger按detail attempt核得801 unique request IDs、801 begin+801 success、0 missing/0 error。

## 统一阈值表与判断

| 目标 X（WETH） | 同币129条gross达标 | 异币4笔proxy达标 | R-010全801历史strict proxy达标 | R-010近30日120笔中strict proxy达标 | 已证可抢样本（笔/30日） | 同币静态情景（WETH/日） | 严格样本已计入额（WETH/日） | 全OP日净利 |
|---:|---:|---:|---:|---:|---:|---:|---:|---|
| 0.0001 | 0/129 | 0/4 | 366/550 | 0/67 | 0/30 | 0 | 0 | 无法识别 |
| 0.0003 | 0/129 | 0/4 | 363/550 | 0/67 | 0/30 | 0 | 0 | 无法识别 |
| 0.001 | 0/129 | 0/4 | 105/550 | 0/67 | 0/30 | 0 | 0 | 无法识别 |

上述0只表示当前已观察/已证样本的计入额，不是全OP无机会结论、策略收益保证或亏损下限。四笔异币sender可见proxy依次为0.000025380440341144、0.000004937990936099、0.000000350685987961、0.000000004582501489 WETH，均低于最小X；它们不是全体分布，也没有USD定价。其余71个非WETH输出资产未经历史估值，不能按raw amount与WETH比较。

## R-010全801与冻结近30日费后proxy对账

R-010交易详情全量覆盖801/801，每条status成功、transfer未溢出且reported fee均等于gas×price+L1。原50条分层样本结果保留；以下full801独立重算使用全801条，不覆盖样本50文件。严格proxy条件为tx.from直接WETH净流等于pair的`amountOut−amountIn`、无其他直接ERC-20净变化、`tx.value=0`、非pending、status ok、transfer完整且fee等式匹配。fee以1 ETH=1 WETH作计算；这是sender可见proxy，不含internal native/operator归属或USD，不代表完整净利。

全801跨2026年3–10月，严格行550/801，proxy中位数0.000459851236671767 WETH、P90 0.003021276043937662 WETH；其中366/550、363/550、105/550分别达到三个X。这是长跨度历史观察，不能套成近期日率。冻结近30日`2026-09-08T21:13:55Z`至`2026-10-08T21:13:55Z`内120/120有详情，67/120满足严格筛选；proxy中位数0.000005465763711960 WETH、P90 0.000025921081081413 WETH，67条均为正，但三个X均0/67。该月度变化显示较早长样本分布不能替代近期结果。

| UTC月（自然月部分段） | 事件数 | strict sender/fee行 | proxy中位数（WETH） | proxy P90（WETH） |
|---|---:|---:|---:|---:|
| 2026-03 | 43 | 43 | 0.002561500889708862 | 0.009546885970928570 |
| 2026-04 | 117 | 117 | 0.000474926846179952 | 0.004185746703193001 |
| 2026-05 | 124 | 124 | 0.000479431730489640 | 0.000526840355733207 |
| 2026-06 | 117 | 71 | 0.000625752993611129 | 0.002818397544469010 |
| 2026-07 | 125 | 10 | 0.003102347251695130 | 0.004039494979184135 |
| 2026-08 | 124 | 87 | 0.000029416667362835 | 0.000060565246551743 |
| 2026-09 | 120 | 89 | 0.000008932656469514 | 0.000041602823594034 |
| 2026-10 | 31 | 9 | 0.000000431183300632 | 0.000001057397433871 |

9月/10月自然月行与固定30日窗口不同，首尾均是部分月份。窗口120笔的pair gross三档达标数仍为0；fee后proxy未改变这一结论。sender地址数13；top1/3/5交易份额42.20%/75.91%/89.89%，仅表示交易发送地址集中度，不证明同一受益人。所有801笔来自一个pair，一tx一pair事件；多pair批量占比不适用于该801子样本，74-pair全表中15/1175 tx跨pair有多个事件（1.2766%）。

产物：full801细目 `/Volumes/My Passport/Local-Migrations/base-research-data/T-003b/OP-r010/analysis_full801_r014.json`（SHA-256 `cba0168b4001f7a80e6cd19e82a84b26437915d119e6b50e07f257ff5c2e3f0e`）；月度与近30日摘要 `/Volumes/My Passport/Local-Migrations/base-research-data/T-007/OP-r012/r010_full801_monthly_recent_summary.json`（SHA-256 `4177ef5d0b4121870e85d44a728298c2072f11eb394c34ad97f5878231081a19`）；全量T007窗口输出 `/Volumes/My Passport/Local-Migrations/base-research-data/T-007/OP-r012/op_t007_full801_r014.json`（SHA-256 `d3bb5d3c05f45f275bacc14070435ff446f936cecc9392824f70c0308fd4f6a7`）。canonical ledger：801 unique detail request IDs，801 begin/801 success，无缺行或失败。

R-010的fee-adjusted固定lot保本阈时中位2310秒（38.5分钟）、P90 14690秒，是将后续获胜lot及拍卖状态固定后向前反推的条件曲线值，不是实时可见盈利窗口。source余额可能随时间累积或到账；实时只读判断必须同时观察当时 `maxAmountOut(t)` 与TPDA输入价格是否共同跨净阈值，不能拿后来事件的 `amountOut` 倒推实时可抢机会。严格样本仍要求阈值前至少两个实测区块及对应lot的source cap；当前已证计入额为0。

作为成本情景，V3每跳0.05%、0.30%、1.00%手续费可作敏感度假设；WETH/WETH至少需经中间资产往返两跳。未核具体池、深度和可用规模，因此这些档位不是实际费用、可执行报价或净利润，也不据此推gas。

### 最大WETH输入额两笔详情核验

选择方式：从当时冻结窗口已抓取的74-pair页面按Swap `amountIn`（WETH）降序，排除已缓存hash，取前两个distinct候选。该排名基于采样时的分页快照，不称全窗口全量极值。

| tx hash / block / amountIn | direct tx.from WETH净流 | API fee（含L1） | 后费proxy | 完整性/归属 |
|---|---:|---:|---:|---|
| `0xed5ddaea…cc7bde5c` / 157945098 / 0.007727389057151951 WETH | 25,405,954,344,765 wei | 25,514,003,621 wei | 0.000025380440341144 WETH | verified ShareFlashLiquidatorV2 custom flashLiquidate；tx.from=receiver、11 transfer页完整 |
| `0xde43b364…f862eeb03` / 157913304 / 0.007293371175071949 WETH | 5,074,615,624,361 wei | 136,624,688,262 wei | 0.000004937990936099 WETH | tx.to未verified、method未解码；inline 10 transfer完整 |

新raw外置 `/Volumes/My Passport/Local-Migrations/base-research-data/T-007/OP-r012/top-input-details/`，摘要 `summary.json`。新请求均由RpcPool走统一ledger：ed5d detail request/attempt=`4585448aa37e4c7abb5683be4504068a` / `eef0eaf83e5e4b259cb46d43554eb448`，必要transfer=`a3a74d988fd746b99a2229b460620f3e` / `af118e2ab1c445d9a9d71037fcd13316`；de43 detail=`acb3768cca5b466fb9bd4e72f6949799` / `ff551eb067084510a6e6ed9f4739b17d`。合并前已记PRO累计7次（含一次意外重复），本次新增3次。两笔后费sender proxy都低于最小X，且不证明官方flash helper路径、可执行机会或USD净利。

两笔候选方法结果：

```text
PRO GETs (canonical ledger, provider=blockscout_pro; all success):
6211 detail request=8ea58fae37ed43c38a6dc5967257ba31 attempt=a85fbef566b44c90b3550271a5bef96c; fee=143264746012; gas*price+L1=143264746012; tx.from WETH delta=493950733973; after-reported-fee=350685987961 wei.
6211 transfer request=f389c915e1b342ddb561c2884641e8c2 attempt=558ee99b6fbc429c86256fc7a2217fad; 11 items; next_page_params=null; credits_remaining=91260.
322a detail request=9169ea681e2d495b92896a3c44ebb8db attempt=2434d9d87c9a4c3fa2cb4ee266fbdaa4; fee=2025183077; gas*price+L1=2025183077; tx.from WETH delta=6607684566; after-reported-fee=4582501489 wei.
322a accidental duplicate detail request=0021646e3fe14123bbbdac0458eccac3 attempt=8477c85c2249477fb69ce363897759f5; same hash, excluded as a distinct sample, credits_remaining=91420.
```

第二笔有7条 inline transfers、`token_transfers_overflow=false`；两笔均 `status=ok`、`is_pending_update=false`、`tx.value=0`、费用等式匹配且 `tx.from` 无其它直接 ERC-20净变化。高活跃候选完整transfer数据来自独立资源页，API展示的przOP/WELL token symbol与decimals仅用于识别，不做跨资产定价。意外重复发生在前一个exec仍运行但没有stdout后再次调用；已计入总资源，后续严格先poll/wait、不再对该hash查询。

调用路径核验：高活跃tx `0x6211…` to合约未verified且decoded input为空，helper ABI未知。WELL tx `0x322a…` to `ShareFlashLiquidatorV2`（Blockscout verified）并解码为6顶层参数custom-tuple `flashLiquidate(...)` selector `0xc913e5ea`；不匹配官方PoolTogether UniswapFlashLiquidation 7参ABI。故其实际gas仅作为这个自定义合约样本，不推广到官方helper；无version/hash核对。
