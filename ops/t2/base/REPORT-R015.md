[DONE] R-015 Morpho Blue（Base + OP）完整首版，2026-10-09T00:10Z；01:00Z进度已提前交，06:00Z首版提前完成。
决策：证据不足，当前不进入正式影子模式；未见已证的小仓位多块拖延，也不能据此判Morpho整体饱和。PoolTogether按裁决“证伪（近期）”已停止投入。
Base成功覆盖10,294块，4个仓位清算/2独立交易/2市场；两组健康变化均只有相邻块边界，严格净利及真实跨线延迟中位数unknown。
OP冻结30天来源分页已跨下界：16,217唯一日志键、Liquidate零命中；indexed head未证，不能宣称全网30天零清算。
139 USDC属USDC借款/WETH抵押、86% LLTV整批代理毛差；新WETH/WETH代理费后0.000412 WETH，但异常oracle、资金条件与受益归属未证。

## 覆盖与样本

| 链 | 实际范围与分母 | 结论限制 |
|---|---|---|
| Base | 成功联合[52345896,52356189]，10,294块；4事件/2独立tx/4borrower/2market | 目标30天[51059867,52355867]共1,296,001块，成功覆盖约0.79%；远端3个5000块段403、另一公共源429；近端向更早的3段也403，失败区间不记空结果。按R015允许先用已有覆盖段。 |
| OP | 冻结2026-09-08T23:08:17Z至2026-10-08T23:08:17Z，head157951060；复用旧4页、新322页，跨30天下界 | 窗内16,228行/16,217去重键/11重复/0冲突/0缺时间戳，排除下界外72行，Liquidate命中0。最新日志早于冻结上界512秒，indexed head未知；只证明来源分页收口。 |

OP所有321个新页连接检查通过；新head页与旧页11键重叠、后接旧page4游标，覆盖桥接有证据。一条普通事件由Blockscout与Alchemy单块日志对上；公共该请求403，未取得公共第二份日志。这个抽核证明该事件一致，无法证明全段索引无遗漏。

## 仓位、延迟与净利

| 市场/借款人 | 清算前全仓债务 | 条件规模桶 | 健康变化与成交边界 | 净利 |
|---|---:|---|---|---|
| USDC/WETH、LLTV86%，af59…f4eed | 3,146.713274 USDC | $1k–10k（USDC≈USD） | N−1健康、N成功清算 | 严格unknown；与以下两仓合批 |
| 同市场，b788…b31f | 51.310397 USDC | <$100（USDC≈USD） | N−1健康、N成功清算 | 严格unknown；不分摊整批gas |
| 同市场，df97…81bd | 9.952457 USDC | <$100（USDC≈USD） | N−1健康、N成功清算 | 严格unknown；不分摊整批gas |
| WETH/WETH、LLTV38.5%，17f5…f132 | 0.001490001307146883 WETH | USD未定价 | N−2健康、N−1不健康、N成功清算 | 条件交易代理0.000412019714185240 WETH-equivalent；严格unknown |

市场表采用loan/collateral顺序。全仓债务由对应块position shares、market totals、IRM view、利息与协议舍入复算；不把单次部分偿还额当仓位总规模。

名义USDC≈USD分桶：<$100 n=2（同一批）、$100–1k n=0、$1k–10k n=1、>$10k n=0；WETH未定价另n=1。两个有样本USDC桶的真实跨线延迟与严格净利中位数均unknown；空桶NA。新WETH仓同样unknown。前一块健康→成交块调用、已不健康块→下一块调用的起点不同，不能合并成精确延迟中位数。这里只能约束最近观测episode的相邻块边界，不能推首次历史跨线、期间连续状态或精确秒数。

USDC/WETH种子tx `0x214dee8ea2a7a8da16a8a3ad841f60619e1710a1c515fbbde2ad8d35baddccd1`，block52346290，market `0x8793cf302b8ffd655ab97bd1c695dbd967807e8367a65cb2f4edaf1380ba1bda`。3仓合计repaid3,207.976138 USDC、seized1.390763091206640352 WETH。交易内DEX均价代理毛差约139.025 USDC，旧整笔链费后约138.94 USDC；实际路径用了4,111.266280 USDC闪贷及约0.3158645165 ETH净资金支出。资金/收益归属、我们的执行前报价及回调成本未完整证实，故复现仍unknown，不能称零本金实净利。

新增tx `0xcc5953dfdd0ba1e8f6bfa7fa5fd62cce7ff5f8ac5fb8309ac3a6eba2046b9bbe`，block52356126，market `0x9197544ad59609e7b6c00b441b2f1fd7e0bf11fc6ea234642b6434949cf14df6`。同资产oracle从1.0变0.9，经济来源/创建交易/地址关联未证；人工市场、测试或自清算只是待核假设。seized−repaid=0.000413889255975858 WETH，整笔L2+L1费只扣一次=0.000001869541790618 ETH；共同受益及WETH≈ETH假设下净额代理0.000412019714185240。不能把该正代理值当完整实净利或可重复市场收益。

协议与receipt支持同资产本金机制候选：Morpho先交抵押品、后收借款还款；这笔seized足以覆盖repaid，理论不必预垫WETH或兑换。实际走了外部route，381,201,778,954 wei WETH净留在helper，归属/用途未知，ETH gas仍非零。helper前块USDC暂定余额raw259787627206，按6decimals为259,787.627206 USDC；它来自旧路由守卫偏差读取，保留但降级，不作为零库存或确定资金条件证明。

## 集中度与行动判断

仅Base这4事件：caller或tx.from按事件Top1/3/5=75%/100%/100%；按2独立tx=50%/100%/100%。batch1/2tx（50%），包含3/4事件（75%）。caller、sender与收益接收人分列。OP来源没有Liquidate样本，集中度、规模桶与利润分布NA；两链都不外推日收益。

当前不满足“普遍多块延迟且净利为正”的进入条件；也不具备“小仓位净利≈gas”的证伪证据。停止本轮额外取数，保留两笔线索和只读机制结论。后续若继续，应先获得更多独立且具有正常oracle经济含义的样本、可达报价与完整成本；当前不启动正式shadow，不部署或发送交易。

## 资源、验收与索引

最终canonical共享窗口2026-10-08T23:06:00Z至2026-10-09T00:05:13.748301Z：598unique begin，570success/27error/1未收尾，含并行任务。PRO实际323begin=322success+1未收尾，成功页322；script counter322不能替代canonical总数。未收尾ID `bba15c3e9819499395ffe4f99a8cc774`，begin23:22:08.650950Z，无outcome/raw映射，与旧进程切换相邻但实际是否发HTTP未知；不补造、不重发。现无采集进程，322保存页的游标连接已核。

Alchemy8begin均成功，其中4条no_public_endpoint_configured是指定Alchemy alias的内部健康检查，不能当作公共全池失败证据；实际OP单日志兜底all_public_failed，Base历史code兜底public_historical_depth_unverified。公共池优先，未来历史状态读先取得真实provider/head；旧两个脚本曾用事件块覆盖端点head，已修正，旧响应保留并降级，不冒充归档能力验证。

PRO配额切换：旧额度page291剩71,330/100,000（请求午夜前、响应午夜后），新额度page292剩99,940，最终page322剩99,040；不跨日相减，不重置323任务计数。323/600begin、raw38,508,853bytes/300MiB，未达80%信用守卫；0.1RPS、失败与06:00Z守卫未解除。原sampler不重启，未新增付费来源或待批。

二级实际验收：health12位置/4块独立复算PASS；receipt L2+L1一次及USDC6位精度抽核PASS；final snapshot SHA256一致；关键diff、文件存在、分支status、git diff --check通过。collector PID70163已无输出，exec session已关闭；会话未保留数值exit code，不伪称0。三级均luna-medium，提交及细项见以下报告。

- [Base覆盖、集中度、资源冻结](REPORT-T004-R015-BASE.md)：5dedd476/96e9f210/2e6252fa/999f7137/a9b16d7b/a8e39785/4445c02c。
- [OP分页与来源约束](REPORT-T004-R015-OP.md)：08027ad5及最终资源口径修正；外置`T-004/OP-r015/final_snapshot.json` SHA256 `1d34a3391763065ab4dbcde54111b223d7bc8782e75599183a175db187534868`。
- [逐仓健康度、资金流与路由偏差](REPORT-T004-R015-DELAY.md)：676493e9/78bd67e3/bca7195b；二级修正源码行号及USDC单位。
- [规模桶与未知项](REPORT-T004-R015-SUMMARY.md)：b32a7709/4f99ee5c；未合并异起点步长中位数。
- [同币本金机制候选](REPORT-T004-R015-PATH.md)：84309f30/515959e7；route留存与收益归属分别注明。
- PoolTogether一页结论：`docs/base/POOLT_TOGETHER_RECENT_CONCLUSION_CN.md`；月度压缩是竞争变化线索，非进入时点的因果证明。
