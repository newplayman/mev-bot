[BLOCKED] R044 Alchemy冒烟FAIL已验收归档；一级18:56Z改spec同档区间getLogs重派，不计失败。
run20261010T182357Z-alchemy于18:54:46Z controller报告SMOKE_EXIT_1；engine exit0、有效900.050s、wall1418.062s；未启动2h。
根独立核ledger窗口85212091..85219969，完整201/7879=2.5511%，缺7678块、502块交付失败；不达95%。
window时间807.264s与engine有效900.050s不一致，旧窗口仅作原始证据，不冒称精确全run覆盖。
gate总请求/计费元素12000/12000、rolling peak12、禁方法0；marker TOTAL_UPSTREAM_ELEMENTS_EXCEEDED，本地cap正确停，不是Alchemy上游429。
方法：getBlock6446/call3357/getLogs2164/blockNumber19/gasPrice13/chainId1；预算已用尽，不重跑/不换端点。
bootstrap1029/(1029+193)=84.2062%，initialized846；RPC3370次errors0。成功率单列，不是此次FAIL门槛。
根核corpus2220条、decisions2220行、tri2763行；三者块全部85210630..85211971（tri起85210637），均早于窗口start85212091。
所以窗口engine_processed0/bridge窗口事件121=0%，与全运行2220行不矛盾；上条口头说“2220是corpus”需补：同时也是decisions行数。
2220行内signals总227、4个影子order payload在嵌套signals中；不是4次真实发送，不据此报净利。
bridge历史回填/同步RPC循环导致订阅和退出饥饿；delivery_error样本no close frame received or sent，退出后bridge仍消耗请求至cap。
CPU143样本覆盖1423.51s，峰值2.0%单核/RSS77.55MB，无持续超限；controller/guardian/engine全退出、18600/18601空闲。
原包和新run全部保留；完整smoke本地归档20318251 bytes SHA ee6972db8c36396153c3b27f20831dc11feec1c0faba78a327c695ab1421afc1。
归档路径codex-t2/r044-shadow/20261010T182357Z-alchemy-smoke-evidence.tar.gz；review/raw/counts路径见T001/R044-ALCHEMY-FINAL-REVIEW.json。
按一级新spec~8.8blk/s，bridge每~1s按watchlist地址区间getLogs，空块自然覆盖，overlap union/部分batch失败不算完成；不逐块getBlock。
单调窗口对齐engine订阅与结束，async RPC不阻塞WS/TERM；engine事件完整性/bootstrap单列不设门槛，missing jobs_failed UNKNOWN。
同档flash-high独立树liq/r044-alchemy-range/base bfc9c9e9；不计spec失败、不升级，新明确重做窗口40min。
worker58407/wrapper58406/独立guardian58408，截止2026-10-10T19:38:03.091223+00:00。
只离线fake/代码，不SSH/不读取env/不连真实RPC；沿用d3430b50 engine，不出新binary、不含hook模型。
交付后根验收→新目录900s冒烟→PASS先notify一级再2h；12rps/12000与100000/429即停不变。
TASKS、状态板已追加，旧模型/旧运行已退出；本轮派完等待独立完成通知，不模型轮询。
