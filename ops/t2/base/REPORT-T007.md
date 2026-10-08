[DONE] T-007 OP TPDA 反事实首版（冻结窗口观测更新）
结论：现有证据不足以支持 X=0.0001/0.0003/0.001 WETH 的正式影子策略或收入预估；只建议有限只读核验价格与maxAmountOut是否共同跨阈。
观察：3个同币pair捕获129条、零费gross达三档均0；4笔异币详细样本扣tx.from已报fee后均低于0.0001 WETH，不能代表全71个异币pair。
覆盖：74/74 pair首屏、e288最新页与R009已知末条精确重叠；2个pair游标仍活跃，71个异币未估值。
下一步：等R-010详情收尾及T-003b分页checkpoint后一次离线重算；费用/可执行库存与策略日净利仍不可识别，无待批。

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

最新离线统计命令与实得摘要（仅使用已落盘日志/详情，无网络）：

```text
$ T007_OUTPUT=/Volumes/My\ Passport/Local-Migrations/base-research-data/T-007/OP-r012/op_t007_candidate.json PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=. python3 research/base/analyze_op_t007.py
captured_utc=2026-10-08T21:52:22.405811+00:00
observed_pair_logs_total=801; recent_pair_log_events=120; latest_available_pair_event_block=157940999
recent_detail_count=8; total_detail_count_currently_captured=414
all three X: actual event gross >= X=0; conditional_static_event_count=0; verified_strict_count=0; strategy_daily_net_lower_bound=null
```

证据快照（外置）：`/Volumes/My Passport/Local-Migrations/base-research-data/T-007/OP-r012/same_asset_weth_gross_summary.json`、`/Volumes/My Passport/Local-Migrations/base-research-data/T-007/OP-r012/scan_state.json`、`/Volumes/My Passport/Local-Migrations/base-research-data/T-007/OP-r012/top-input-details/summary.json`；R-010离线候选 `/Volumes/My Passport/Local-Migrations/base-research-data/T-007/OP-r012/op_t007_candidate.json`。冻结期内3个WETH/WETH pair有e288 120、294a 9、64a 0条已观察Swap，共129；三档gross诊断为0/129。e288的Blockscout最新页50条与R009日志按blockHash/txHash/index精确重叠（request `d057100d7b704181b4543b41088b79a1`），所以页面未显示冻结头之后的新事件；窗口尾最后交易到冻结头相隔6630块不等于API未查空白，但独立source完整性未核。其余71个pair为WETH→非WETH输出，原始数量不可与WETH直接比较。T003b冻结快照`2026-10-08T21:51:31Z`完成74/74首屏、86页/87次尝试（含一次丢响应后恢复），0连败；37 empty_page_unproven、34 boundary_reached、2 needs_more_pages、1 r009_overlap_reached，两个分页游标仍活跃。当前可见页解析出1099条decoded Swap log，页面数据可能跨pair同交易，且仍有cursor；不是独立验证过的全历史总体。R-010离线输出`2026-10-08T21:52:22Z`为414/801详情捕获、冻结e288的120条中8条有详情，4条满足旧定义严格sender/fee行；同币固定lot条件、三档gross达标及已证严格计入均为0。

## 统一阈值表与判断

| 目标 X | 同币观测gross ≥X | 异币已查sender WETH−fee proxy ≥X | 当前可证固定lot条件 / 30日 | 已证严格样本 / 30日 | 全OP策略日净利 |
|---:|---:|---:|---:|---:|---|
| 0.0001 WETH | 0/129 | 0/4 | 0/30 | 0/30 | 无法识别 |
| 0.0003 WETH | 0/129 | 0/4 | 0/30 | 0/30 | 无法识别 |
| 0.001 WETH | 0/129 | 0/4 | 0/30 | 0/30 | 无法识别 |

上述0只表示当前已观察/已证样本的计入额，不是全OP无机会结论、策略收益保证或亏损下限。四笔异币sender可见proxy依次为0.000025380440341144、0.000004937990936099、0.000000350685987961、0.000000004582501489 WETH，均低于最小X；它们不是全体分布，也没有USD定价。其余71个非WETH输出资产未经历史估值，不能按raw amount与WETH比较。

R-010的fee-adjusted固定lot保本阈时中位2310秒（38.5分钟）、P90 14690秒，是将后续获胜lot及拍卖状态固定后向前反推的条件曲线值，不是实时可见盈利窗口。source余额可能随时间累积或到账；实时只读判断必须同时观察当时 `maxAmountOut(t)` 与TPDA输入价格是否共同跨净阈值，不能拿后来事件的 `amountOut` 倒推实时可抢机会。严格样本仍要求阈值前至少两个实测区块及对应lot的source cap；当前已证计入额为0。

作为成本情景，V3每跳0.05%、0.30%、1.00%手续费可作敏感度假设；WETH/WETH至少需经中间资产往返两跳。未核具体池、深度和可用规模，因此这些档位不是实际费用、可执行报价或净利润，也不据此推gas。

### 最大WETH输入额两笔详情核验

选择方式：从当前冻结窗口已抓取的74-pair页面按Swap `amountIn`（WETH）降序，排除已缓存hash，取前两个distinct候选。此排名受仍活跃的两个cursor限制，不称全窗口全量极值。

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
