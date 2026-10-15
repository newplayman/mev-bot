[ESCALATE] T164 92116未交runtime证据；轻核纠正MC3重试假设，getLogs重试费用交第二质量独审。

2026-10-15T05:36:11.178964+00:00。92116已退出，canonical exit0/双投递[0,0]；worker日志实际print timeout，OUT仅SPEC/META，无probe/TRACE/RESULT/测试exit，判未通过，不接受SUCCESS判词。
- root仅20行轻核，原件 /Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/observer-receipt-root-check-hri8l6hp：实际probe exit0，socket尝试0，先真实fixture成功控制1MC3，再同块receipt空证据连续4次实际_process_one_block。
- 4次cursor恒101、stop=False、gaps0、failure1→4；累计eth_call=0/getLogs=4/blockReceipts=1/txReceipt=4。先前“receipt失败重复成功MC3”假设在此路径被否定：receipt在MC3前。需要计入的是重复getLogs（实际paid路由仍待独立核），不将MockGate当提供商实账。
- 真实encode_aggregate3单timestamp 260bytes，追加slot0为452bytes，增量192；拒旧96文字。控制价格3125/实测gas估算0.3125，仅fixture。
- 上述4次不足证明无限重试；源码lowlag非archive不触发skip条件，完整重试上界仍UNKNOWN。不能把max_stall_retries=3直接当总上限。
- 已缩scope派第二质量agy high独立worker6099/supervisor6098，OUT /Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/observer-receipt-route-independent-wp963iw8；截止05:39:49Z，单槽，只复核root计数+真实ConnectionGate route两层，禁止新码/联网/生产，canonical独立control双唤醒。
- HEAD55617/1a71保留仅优化范围接受；费用全需求、失败重试与吞吐准入尚未证明。源/费帽/余额闸/S1/R5未改；R5最后209/300余91、24未用；新机observer仍停，未授权试跑/LIVE。
