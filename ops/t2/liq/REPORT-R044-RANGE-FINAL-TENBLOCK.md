[BLOCKED] R044区间冒烟FAIL已核并归档；一级19:56Z补免费档10块spec，同档重派不计失败。
run20261010T193151Z-alchemy-range 19:55:04Z停止，engine有效900.036s/exit0；controller61877/guardian61878/engine均退出，18600/18601空闲，未启动2h。
根核ledger1286条=1完整+1285失败；首片85250409..85250411共3块，之后from85250412一直不进，末to85259191。
原HTTP400 body保留于rpc.responses.jsonl，JSON-RPC code -32600明确Free tier单次getLogs up to10block；不是429/额度耗尽。
根核gate5179请求/元素、rolling peak12、quota0/hard_stop=false、禁方法0；getLogs1290=首片5地址批+1285失败。
其余method：call2599/head1289/chainId1；无逐块getBlock，未超12000。
覆盖率3/8786=0.034145%，未达95%；engine窗口事件3/3=100%，本轮统计口径已一致。
bootstrap846/(846+95)=89.9044%，initialized845，成功率单列不设门槛；不报利润/命中率。
完整smoke归档6439997bytes SHA 75bc7f2d0fc23e9e3e2cd20e7d89b8f7ea0a6e325f321b6e7d387767a61abbaa，本地codex-t2/r044-shadow/20261010T193151Z-alchemy-range-smoke-evidence.tar.gz。
原运行包/raw/HTTP错误全部保留；完整error例与原ledger计数见T001/R044-RANGE-FINAL-TENBLOCK-EVIDENCE.json。
按一级新spec getLogs每片inclusive<=10块顺序补齐、不带address或topics取全logs，本地按实际watchlist/订阅过滤。
每片全部抓取/发送成功才推进cursor；错误原JSON对象/HTTPstatus脱敏落ledger，连续10次失败停，head成功不得reset。
429/cap第一次即停；仅响应大小实证超限才拆<=5，不换端点/key/付费/放大限额。
同档flash-high新独立树liq/r044-alchemy-tenblock/base4b58d6d8，spec遗漏不计失败/升级，40min有界任务。
worker65471/wrapper65470/独立guardian65472，截止2026-10-10T20:38:11.169584+00:00。
执行器只离线fake/代码，不SSH/不读env/真实RPC；沿用d343binary，不改Rust，不含hook，旧tax UNKNOWN。
根验收后新run900s/PASS先notify再2h；12rps/12000与100000硬限不变；派完结束本轮等独立通知。
TASKS/状态板已追加，旧失败输出不删除、不自动重跑。
