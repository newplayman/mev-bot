[DONE] T632 T600冻结27条历史诊断一次完成；仅数据/诊断

T1K22:01明确批准后执行一次，无重试，未支出余5。批准记录SHA a10e86c2d2c8e0108c120b8d72966be9f48ab6f3b98c98768f7b59eb47589ba2；collector a319ffb0/index ae2810ae/27body不变。

原件：`ops/c2/liq/t632-t600-approved-frozen27-once-20261016T220346Z`。
- collector rc0/stderr0，实际27组req/resp逐SHA/id/HTTP200/result核同，54正文和carry/proof/approval完整落盘。
- carry logical 6282→6309、raw5659→5686、payload3571161→3854582（+283421B）；冻结read_carry离线验链通过。旧legacy531942dc逐SHA不变。
- 归档tar 277128fedd1349c726a1d180ecb8f1d0bdd58466906b786bf43a77a53ea1b6a1（378880B）。
- 原主请求 f3ea217a989fd68f44e845c8381a01d88cc98a4c3adcf5aaa0289dd3dfb29434；真实trace 30592B/SHA914329a6014b4de0d064b28cb9aa930917fdfa23e40d780f5f15a5b8b30d6631。
- 原N90211074前后hash均1e72fa08…，无override。真实部署code14231B/adc63869。trace顶层from/to/value均原请求且无error；可观察到0.1路径EXEC→RH WETH的STATICCALL balanceOf(EXEC)返回0。

该观测仅证明历史trace可见真实余额调用；未推导全路线/全部方向零税、未取得生产资格，不外推未来状态。资金全链仍REJECT/NOT_READY，本任务0资金/0sender/0生产启停。后续不得自动重跑/补读。
