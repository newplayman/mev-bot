[DONE] R-015 进度首版更新（2026-10-08T23:38Z）；完整首版继续至OP分页收口，最迟06:00Z。
PoolTogether 已按一级裁决记“证伪（近期）”并停止投入；月度压缩序列及样本边界已写一页结论。
Morpho Base现有4条清算/2独立tx：USDC/WETH两小仓前一块健康；新增WETH/WETH仓N−2健康、N−1不健康、N清算，两组均未见可证多块拖延。
139 USDC属WETH/USDC 86% LLTV整批代理毛差；新增同币代理费后0.000412 WETH，但异常oracle、库存及受益关系未证，实净利与零本金复现unknown。
Base10,294块非30天全集；OP继续历史分页尚未命中Liquidate。当前证据不足，既不判Morpho整体饱和，也不启动正式shadow。


## 已验收证据

- PoolTogether结论：`docs/base/POOLT_TOGETHER_RECENT_CONCLUSION_CN.md`；不再补价、采样或推进影子模式。
- Base历史：`REPORT-T004-R015-BASE.md`，已合并三级5dedd476。500/1000/2000/5000跨度在近端实际返回成功空列表；30天起点三个5000块段403及另一公共源429，停止该扫描。有效覆盖联合为[52345896,52355777]，9,882块/目标1,296,001块，约0.76%；空成功区间与请求失败区间分别记录。
- 健康前态：`REPORT-T004-R015-DELAY.md`，已合并676493e9。保存4个前态块、32个成功读取，同块仓位/market/oracle/IRM view，协议虚拟份额、债务向上取整、抵押限额两次向下取整、三项Taylor利息已复核。二级独立离线复算实际输出 `ROOT_HEALTH_RECHECK PASS 12 positions 4 blocks 32 successful reads`；raw SHA256 `ea3d6c8b3bfa7c8a4b89a3204a48cf45d2326c7f1b8edec6f34522c8965df84a`。
- 前一块三仓 debt/limit（raw USDC）分别3146713274/3151539475、51310397/51409461、9952457/9968301；均健康。成功Liquidate仅证明调用点不健康，不证明精确秒数、首次历史跨线或oracle单因果。
- 三仓同交易、同市场、同caller，独立交易n=1；名义USDC分桶为<$100 n=2、$1k–10k n=1，其余空。不能用此集中度或小仓毛差推总体分布；最终收益归属及每仓独立执行gas unknown。
- OP：59a36f78及55fbaaf0已合并；冻结head157951060，窗口2026-09-08T23:08:17Z至2026-10-08T23:08:17Z。复用旧4页、新head页与旧页11键重叠桥接后继续cursor；64新页只是运行时检查点，不能视为30天全集。一条地址日志由PRO与Alchemy兜底单块eth_getLogs独立对上，公共该单块返回403；仅核该事件不证明整段无遗漏。

## 后续与资源

01:00Z进度已提前落盘，06:00Z前收敛完整首版。OP继续600次PRO begin（含失败）、300MB、共享0.1RPS、连续3失败、06:00Z硬停；免费额度剩余20k即停止。旧PID67581在page64完整落盘后SIGINT正常退出；修正版PID70163/session5384从保存游标续采，attempt_count继承64。23:22:44Z二级读取实际state为67成功页/68含在途attempt，新版守卫已装载；未重复旧页。
Base只尝试最多12个近端5000块新区间（30begin/10MB/3全池失败），不重试30天失败段，不重启原sampler、不Alchemy10块扫。核心再补最多20begin，只填跨线因果和资金流关键缺项，复用既有raw。
所有访问经rpc_pool公共优先、Alchemy最后兜底；无签名、部署、交易、新增付费来源或新增待批项。错误入口borrowRate引起首轮失败已记录并改borrowRateView，失败不作市场证伪证据。修正报告官方源码行号引用；`git diff --check`实际通过。

## 23:38Z新增验收

Base forward新增412块/1event，union[52345896,52356189]共10,294块、4event/2tx/4borrower/2market。向更早方向3×5000块均403，停止，不记成功覆盖。集中度仅在此样本：caller或tx.from按事件Top1/3/5=75/100/100%，按独立tx=50/100/100%；batch 1/2tx，含3/4event。已合并96e9f210/2e6252fa/999f7137/a9b16d7b。

新增WETH/WETH市场LLTV38.5%，债务0.001490001307146883WETH，USD未定价。N−2严格同块health债务1490001292780712、limit1540000000000000，健康；N−1oracle0.9相对N−2的1.0，仓位不健康，N成功清算。最后一次观测状态变化与成交只相隔下一块，不能借−8健康点推长延迟；交易内精确跨线与连续时长未知。

已合并78bd67e3/bca7195b并核关键diff：旧oracle/余额脚本人为覆盖端点head已移除；原响应保留并降级路由可信度，N−2补点用实际base_public head52356599（request83e4d4be5a0043098acfa1f24540668b）和同provider4目标读，含health共8begin。helper USDC raw259787627206按6decimals为259,787.627206，二级纠正旧报告错误小数点；它仍是旧路由下暂定余额。独立费用/单位抽核实际输出 `ROOT_FEE_AND_UNITS PASS 1869541790618 wei 259787.627206 USDC; balance route caveat retained`。

新样本gross0.000413889255975858WETH，扣一次L2+L1费后条件proxy0.000412019714185240WETH-equivalent；身份/总资产归属与异常同资产oracle经济来源未证，不记严格实净利。USDC/WETH已有两<$100与一$1k–10k名义桶、同币WETH仓USD桶unknown；所有桶严格净利中位数unknown，空桶NA，不记0。当前未证明“小仓位普遍延迟多块且净正”。

资源冻结23:30:53Z共享窗口：384unique begin，356success/27error/1pending；含并行任务，非单个脚本exclusive。Alchemy8begin，其中4个no_public_endpoint_configured系指定Alchemy alias内部健康检查，不是公共池全失败证明；实际code兜底原因historical_depth_unverified、OP单日志兜底all_public_failed已核。PRO余额76580/100000，23.42%使用量为limit减remaining推导，非直接used字段。OP最新动态state继续，最终另取冻结快照。无新增待批。
