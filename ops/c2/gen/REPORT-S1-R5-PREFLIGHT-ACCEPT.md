[ESCALATE] R5源码与唯一一次签前只读预飞有界ACCEPT；新授权原文待一级终审，真实冒烟未执行。

核验时间2026-10-13T21:03Z，原始完成20:50:09.920146Z。最终提交7db2d1bbc3f82c538477a911925e9577c32b76cf；R5C仅storage helper 3加3删=6行，符合一级20:29≤10行裁决，sender/prelaunch共用。独立luna high /root/r5_independent_review（会话agent，无CLI PID）复跑114 tests、0fail/error/skip；真实小写旧目录、mixed-case profile、symlink入口三反例均0URL/0write，旧synthetic ledger hash不变。首轮REJECT及第二轮PARTIAL保留，不冒称其已过。

真实Base golden fixture SHA a0d4812e0cfdfe2aee943eb07a73e296d216b1e612f681a5250c96324c068f73，5事件/3tx/2markets/28s门控回放通过；不等于G1完整observer→生成器→签名器回放。

新机stage=/home/ubuntu/base/c112/staging/s1-smoke-r5-20261013；16文件manifest SHA e09b25454067fa22cff7b550c5b16c3f683535de97e153cf9d528c2b6a9cef1d。sender479aeede…、prelaunchab04a6d3…、config14764b91…，完整pin列授权原文和r5-frozen.json。stage仍用R4冻结host guard529614…，没有拿S0新版guard替换。未读取/复制/输出密钥内容，仅既有0600文件stat。

scope=S1-R5-smoke-read-only，A字节码/B owner/C allowance与受保护余额/D STOP均实际PASS，sender technical_preflight PASS、overall_pass=true、signed=false/broadcast=false/NOT_ARMED。历史通用E(idx128)不适用于签前证明健康早退的本次交易：当前eth_call已在清算/交换前返回NotLiquidatable；未调用generic全历史run_all、不把SKIP冒称PASS，也不由此批准真实盈利清算。

二级核PRE=UPDATE=raw=73、raw逐SHA匹配、全部drpc HTTP200，最小请求间隔1.11836195s，key2=0。新profile S1-SMOKE-EXEC-R5-20261013T1954Z：73/300余227，reserved_signing=null。旧R3仍198/250、旧预算SHA acb216ba086c46703867733044e778b4299c05c11408445d455a633ee89be3b9、旧http日志SHA 39b36925abc7ad12e871f525198a7d8450ba2c3127b4939c3809e239b582d8b6、raw198；after==before真实断言通过。

raw67/68：latest=pending=1；raw69：余额19989266450208068wei，以当前ETH/USD2508.23824482约$50.13784。raw1/63字节码一致且独立keccak=0x2cccd106c808763a1e068791fe28c2f7de9a07cfd89c2197014d35b116b897dc；raw66健康selector=0xddeb79ba；raw73 GPO实测L1费用上界4526508576wei。gas200000/maxFee11000000/tip1000000wei，最坏估计$0.00552948（不是实际已付费）。块52567618、原calldata SHA fc430afa155960fb685e7d8202e50173981c8de42325cb9ae08c75b953e62893，目标/borrower不变、含原1-hop路由，健康早退在swap前；不是empty route。

fees/results/attempts文件不存在仍写UNKNOWN，不以缺文件当0；未发生部署后owner交易的初始态依据为旧部署tx nonce0+receipt、当前latest=pending1、sender进程0、固定initial_state_proof ec0b5340…及allowance/token余额实读。raw71/72是旧部署交易和回执，绝不是本次真实smoke。签前须刷新这些易变输入；此前0交易证明不能用于以后已发交易后的账本回退。

原证根 DATA=/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/s1-smoke-r5-budget-20261013：independent-review-r5c/REPORT_CN.md、stage-check/preflight.exit(0)/preflight.stderr(空)/r5-checks/preflight-20261013T2047Z/{summary,sender-preflight,checks-a-d}.json、r5-raw、r5-http-requests.jsonl、preflight.audit.json、after-protected-and-health.stdout。

授权草稿 S1-SMOKE-R5-USER-AUTH-TEXT.md 已钉新SHA/profile、≤3笔/每笔≤$0.03/合计<$0.10、签前82请求硬闸、15块确认和收尾，窗口至2026-10-14T23:59Z；待一级终审→用户本人t2-c112重贴。当前真实smoke=0、完整内容型验证尚缺≥1真实最小交易，二级不签/发、不自动续用R4授权。
