[DONE] T-007 首版离线反事实分析（覆盖更新）
结论：冻结30日窗口的3个WETH/WETH pair现有捕获共129条事件，三档阈值的零费毛差计数均为0；e288仍缺冻结头前6630区块尾段。
机会证据：129条含e288 120、pair294a 9、pair64a 0；后两者页面已越过窗口起点，但独立完整性未核。71个异币pair仍不可按raw量估值。
下一步：继续有限只读影子验证；R-010详情采集与T-003b 74-pair分页仍在进行，当前离线快照为53/74 pair首屏完成、21待首屏。
待批：无；同币诊断不代表全74机会或净利。PRO详情/transfer实际请求另见下文记录；未发公共RPC/Alchemy。

验证命令与输出（首版历史快照，采集随后继续）：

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

证据文件：外置 `/Volumes/My Passport/Local-Migrations/base-research-data/T-003b/T-007/op_t007_interim.json`；同币三pair零费毛差摘要 `/Volumes/My Passport/Local-Migrations/base-research-data/T-007/OP-r012/same_asset_weth_gross_summary.json`；cross-asset详情摘要 `/Volumes/My Passport/Local-Migrations/base-research-data/T-007/OP-r012/candidate_summary.json`。截至离线同币摘要时间2026-10-08T21:34:15Z，R-010详情已捕获364/801；e288窗口数据120条但冻结头前6630区块缺口。另截至T-003b状态2026-10-08T21:38:11Z，首屏已完成53/74（29 empty_page_unproven、22 boundary_reached、2 needs_more_pages、21 pending_first_page；0 consecutive failures）。pair294a窗口9条、pair64a窗口0条，两者首页最旧条目均早于窗口起点；可记为“API源窗口已跨越起点”，但独立完整性未核。总129条仅为现有捕获诊断；其余71个异币输出尚未定价。T004 factory清单74 pair中3 WETH/WETH、71 WETH→非WETH；异币raw输出不可直接换算。两笔异币候选成功详情的 `tx.from` 直接WETH净流扣API reported gas+L1 fee后分别为0.000000350686及0.000000004583 WETH，均远低于最小X；它们是样本观察，不外推日利或策略收益。第一次详情API标记overflow，已用一次 `token-transfers` endpoint补全11条、cursor耗尽；第二笔7条inline完整。四次PRO GET全成功，包含同一第二hash的一次意外重复详情（如实列 ledger ID，唯一样本仍为2笔），没有继续调用。手续费只作tx.from direct WETH−reported fee proxy，内部native/operator成本未核。严格数要求阈值前至少两个实测区块及对应lot source cap；当前普遍证据缺失。继续有限只读影子验证，当前不支持实现/放行策略；helper实际手续费、换路、滑点与OP部署/成功receipt未确认。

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
