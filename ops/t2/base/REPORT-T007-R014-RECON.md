[DONE] OP同币对账完成：R-010 `n=34` 是全历史费用后代理抽样，T-007 `n=129` 是近期三pair零费毛差，口径与时间不同。
同一 e288 WETH/WETH pair 的已保存801条日志覆盖2026-03-19T00:23:09Z至2026-10-08T17:32:55Z；窗口前不重叠681条为2026-03-19T00:23:09Z至2026-09-08T17:33:31Z，毛差中位 `0.000450693 WETH`。近期交集120条为2026-09-08T23:35:01Z至2026-10-08T17:32:55Z，中位 `0.000000998 WETH`，近期观测显著压缩。
R-010 fee-proxy抽样中有4笔落在近期同pair窗口，fee后代理中位 `0.000003201 WETH`；n=4仅作交集核验，不能作近期分布估计。
月度事件/fee-proxy样本数与中位数见表；观测支持“该pair近期毛差压缩”，不能证明原因是竞争，不能外推全OP或完整索引总体。
未发网络请求；净收益、source实时可用性和异币价值仍未知。

## 对账口径

R-010 的 `34` 是50笔均匀时间抽样中，`tx.from` 直接 WETH 净流与 pair `amountOut-amountIn` 相等、无其它直接 ERC-20 delta、`tx.value=0`、transfer列表完整且 reported fee 算术匹配的样本；代理值为该 WETH 净流减 `gasUsed×effectiveGasPrice + L1 fee`，并假设 ETH/WETH 1:1。R-010 的费后代理中位是 `459,982,148,392,134.5 wei = 0.000459982 WETH`（n=34）；全历史抽样范围2026-03-19至2026-10-08。它不是完整账户 PnL：内部原生币流、受益人归属及 operator fee 未闭合。R-010 另有33笔可算固定lot费后保本秒差；该33与经济费后代理34是不同筛选分母。

T-007 的近期129笔来自3个 WETH/WETH pair（e288 120、294a 9、64a 0），仅计算事件毛差 `amountOut-amountIn`，没有逐笔fee。129/129低于 `0.0001 WETH`，中位数 `0.000000833 WETH`。为消除pair差异，再对相同 e288 pair交叉：R009现有分页capture的801条e288事件覆盖2026-03-19T00:23:09Z至2026-10-08T17:32:55Z；冻结30日窗口内能与近期summary对上的 e288 样本n=120，毛差中位 `0.000000998 WETH`，120/120低于 `0.0001 WETH`。窗口前同pair n=681、毛差中位 `0.000450693 WETH`，约为近期中位的451.5倍。R-010 34笔fee-proxy样本中4笔也落在近期同pair窗口，值为 `[0.000005647, 0.000008623, 0.000000754, 0.000000740] WETH`，中位 `0.000003201 WETH`，四笔都低于0.0001 WETH；样本太小，不能当近期总体fee分布。

差异因此并非一个可直接对比的“34 vs 129”：R-010 34是全历史分层交易详情子样本的fee后 sender-visible代理，而T-007 129是近期三个pair的未扣费事件毛差。即使限制到同pair，近期e288日志毛差相对该pair窗口前明显下降；34笔抽样的近期交集方向一致，但仅n=4。证据支持“e288近期观测毛差压缩”，不单独证明竞争加剧的因果，也不能据此判断全71异币pair。T-007的地址索引freshness不完整，e288最近日志早于冻结cutoff 3小时41分，部分空页无indexed-head证据；结果是已见样本趋势，不是完整市场分布。

## 按UTC月的可比序列

毛差列为已捕获 e288 事件的 `amountOut-amountIn` 中位数；fee-proxy列仅为R-010 50笔均匀时间详情中的严格子样本。近期列为T-007冻结窗口三pair可见记录。每格同时给样本数与该月实际观测起止UTC日期；9月、10月及T-007覆盖均为部分月，不按日数外推。JSON保留raw wei中位数的精确值；偶数样本使用两中心整数值的算术均值。

| UTC月 | R-010 e288已捕获日志 n（日期） | 同pair毛差中位 WETH | R-010严格fee样本 n（日期） | fee-proxy中位 WETH | T-007近期三pair n（日期） | 近期毛差中位 WETH |
|---|---:|---:|---:|---:|---:|---:|
| 2026-03 | 43 (2026-03-19–2026-03-31) | 0.002561502335 | 3 (2026-03-19–2026-03-28) | 0.002497753283 | 0 (—) | — |
| 2026-04 | 117 (2026-04-01–2026-04-30) | 0.000475116433 | 7 (2026-04-02–2026-04-27) | 0.000484070738 | 0 (—) | — |
| 2026-05 | 124 (2026-05-01–2026-05-31) | 0.000479600311 | 8 (2026-05-01–2026-05-30) | 0.000465758665 | 0 (—) | — |
| 2026-06 | 117 (2026-06-01–2026-06-30) | 0.000709743847 | 4 (2026-06-03–2026-06-28) | 0.000622539665 | 0 (—) | — |
| 2026-07 | 125 (2026-07-01–2026-07-31) | 0.000220779684 | 1 (2026-07-02–2026-07-02) | 0.002986025616 | 0 (—) | — |
| 2026-08 | 124 (2026-08-01–2026-08-31) | 0.000040654572 | 5 (2026-08-12–2026-08-28) | 0.000037081277 | 0 (—) | — |
| 2026-09 | 120 (2026-09-01–2026-09-30) | 0.000007918972 | 5 (2026-09-01–2026-09-26) | 0.000008623159 | 98 (2026-09-08–2026-09-30) | 0.000005488924 |
| 2026-10 | 31 (2026-10-01–2026-10-08) | 0.000000458270 | 1 (2026-10-08–2026-10-08) | 0.000000740461 | 31 (2026-10-01–2026-10-08) | 0.000000458270 |
解释边界：R-010费用样本每月n=1–8，7月特别只有1笔，故其月中位不稳；该34笔不构成随机的月度费用估计。近期129笔虽然全低于目标阈值，但全部未扣fee。更高层的30日empty pages以及Blockscout索引追赶程度未证，因此不能把趋势推广成“OP整体已经饱和”或“策略收益为零”。

## 输入、复算与产物

离线输入均已存在，不新增API/RPC：

- R-009 e288原始分页 `/Volumes/My Passport/Local-Migrations/base-research-data/T-003b/OP-r009/pair_weth_weth_148870810_logs_page1.json` 与 `pair_weth_weth_page_002.json` 至 `pair_weth_weth_page_017.json`；合计801 unique events。
- R-010均匀抽样详情 `/Volumes/My Passport/Local-Migrations/base-research-data/T-003b/OP-r010/sample50_economics.json`（50 details，34 strict fee proxy；capture summary 2026-10-08T20:35Z）。
- T-007冻结coverage `/Volumes/My Passport/Local-Migrations/base-research-data/T-007/OP-r012/coverage_summary_checkpoint_20261008T215734922595+0000.json` 及88份PRO raw pages；窗口 `[2026-09-08T21:13:55Z, 2026-10-08T21:13:55Z]`。
- 离线程序 `research/base/analyze_t007_r014.py`；JSON结果 `/Volumes/My Passport/Local-Migrations/base-research-data/T-007/OP-r012/monthly_same_asset_reconciliation_r014.json`。

实际复算命令：

```text
$ PYTHONDONTWRITEBYTECODE=1 python3 -m py_compile research/base/analyze_t007_r014.py
(exit 0, no output)
$ PYTHONDONTWRITEBYTECODE=1 python3 research/base/analyze_t007_r014.py
{"output":"/Volumes/My Passport/Local-Migrations/base-research-data/T-007/OP-r012/monthly_same_asset_reconciliation_r014.json","r010_captured_801_gross_median_wei":"425846804895464","r010_pre_window_e288_n":681,"r010_pre_window_e288_gross_median_wei":"450692954272510","r010_pre_to_recent_median_ratio":451.5020599275043,"r010_recent_e288_under_1e14":120,"r010_captured_801_n_gross_lt_1e14":239,"r010_fee_proxy_n":34,"r010_fee_proxy_median_wei":"459982148392134.5","r010_recent_same_pair_fee_proxy_n":4,"t007_recent_3_pair_n":129,"t007_recent_3_pair_gross_median_wei":"833193360020","t007_recent_3_pair_under_1e14":129,"t007_recent_e288_n":120,"t007_recent_e288_gross_median_wei":"998207969073","recent_payload_conflicts":0}
```

程序复核约束：801条R-009已捕获日志按 `(pair,txHash,logIndex)` unique（这是该capture的样本范围，不称所有月份全量总体）；T-007窗口按同键合并并比较 blockHash/gross；R-010严格行必须满足直接WETH delta相等、fee匹配、无transfer overflow、value为0且无其它直接token delta。所有数字均为raw事件/详情派生统计，不能替代完整链上账户收益或未来实时可执行状态。
