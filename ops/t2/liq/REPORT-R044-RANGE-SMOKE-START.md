[DONE] R044区间包小返修根验收/Ohio核SHA完成，新目录900s冒烟已启动；尚未PASS。
版本4b58d6d87d963910bb51ac137207bb2db0961731，tracked clean；沿用engine SHA d3430b5002964365c476582d60bb9ab1eadec9146039e0867133f2d86cd2e7f3，不出新binary。
根复跑真实watchlist/冻结2项、range adversarial4项、acceptance21项全部PASS；同档原截止内完成。
真实1080 pools解析465去重20byte地址（464普通/V4 manager1），无poolID/顶层key泄入过滤，非法地址拒绝。
窗口在engine订阅开始、关闭时冻actualhead；cleanup不刷新分母，关闭后2s与cleanup新增RPC=0的fake反例过。
bridge只做区间getLogs+head（地址分批共享gate），不逐块getBlock；range ledger并集裁窗覆盖>=95%、未补gap如实FAIL。
engine事件完整性与bootstrap成功率单列无门槛，jobs_failed缺失UNKNOWN；残余tail不缩分母/不伪造PASS。
Ohio15 runtime工具SHA全一致，binary d343一致；env文件stat0600、研究端口启动前空闲；只source不打印/复制/URL argv。
run 20261010T193151Z-alchemy-range，目录/home/ubuntu/ohio_research/r044-shadow/run-20261010T193151Z-alchemy-range；旧三轮run/原包/原始输出全保留。
启动UTC2026-10-10T19:32:46.845997+00:00，controller61877/独立guardian61878；Ohio engine609767 alive=True。
实际bridge启动证据{"chain_id": 4663, "state_updates": 0, "window_start_block": null, "delivered_ranges_count": 0}；当前仍bootstrap，结果PENDING。
900s有效冒烟outer1800+kill10；共享12rps/12000元素，429/总限锁存停并notify，不自动重试/轮换。
CPU/RSS每10s含bootstrap，连续3次>80%停；不用模型长驻轮询。
根控制器独立重算range union/内部missing/预算/实际运行证据，PASS先notify一级再7200s正式（outer8100/100000元素）。
正式退出后才对账/收原始decision/B分析，不提前报准确率/净利；不含hook、旧tax UNKNOWN。
不加载私钥/不签名/不发送/不碰Ohio~/rh；T001/R044-RANGE-SMOKE-START-EVIDENCE.json与root/template保留。
