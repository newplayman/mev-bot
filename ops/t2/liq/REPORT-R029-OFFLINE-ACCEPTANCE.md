[BLOCKED] R029离线候选首次验收未通过，已同档返修
时间：2026-10-09 22:19:55Z；候选4a363a47，独立树clean，作者suite11PASS/stdout已读。
原manifest全部11文件SHA+大小根校验PASS；17509帧/82818提取/2574真实匹配为作者候选统计。
根抽样：同块多tx去重、真实frame24→txhash→RPC，2passed in0.03s。
根反例FAIL：summary SHA全0与真实frame不同仍产生1个verified match；分析器expected_sha未使用。
标准txhash vector测试缺固定独立期望；内部decode_error/unsupported未充分计入，不能宣称全量零报错。
首次success后的null覆盖旧null可能污染相位；全raw/summary一致性、时钟字段校验需补。
official: n=495, p50/p90/p99=1338.522/1777.887/2019.426ms（候选值、未放行）。
chainstack_main: n=493, p50/p90/p99=566.016/1118.579/1379.522ms（候选值、未放行）。
chainstack_shadow: n=497, p50/p90/p99=556.975/1091.308/1321.141ms（候选值、未放行）。
alchemy: n=497, p50/p90/p99=1015.668/1201.185/1331.652ms（候选值、未放行）。
以上为fullbody首次成功响应减feed接收时间，同块去重，正号RPC晚于feed；eth_blockNumber另列，预取调度不能当服务内在延迟。
相位窗口有效n=150/40/47/4，左删失345/453/450/493；小样本相位分位数不能混称PASS。
同一授权agy flash-high返修PID12567/session22572，15min截至22:34Z，仍在原35min预算内；不重采集不联网。
规格T001/R029-OFFLINE-REPAIR-SPEC.md；反例/manifest校验/候选RESULT同目录归档。
当前未合分析代码；待新冻结后验收。R017daemon继续，R030未合未真钱。
