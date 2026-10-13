[ESCALATE] S1两次同SHA签前只读预飞已验PASS，冒烟授权原文已备；observer条件闸回滚已执行并报，S0新408/等待问题继续推进。

1. S1 first16:34:40.411/second18:48:31.824，相隔8031.413s；15冻结SHA一致，198PRE/UPDATE/raw哈希逐项匹配，第二73请求min1.00109s/全HTTP200/key2=0。raw nonce1/1、余额$50.05173、codehash2cccd106...、健康selector0xddeb79ba、GPO真实L1fee上界4868890471wei；signed/broadcast=false。技术只读PASS不当真实发送已完成。
2. [一级审后转用户] S1-SMOKE-R4-USER-AUTH-TEXT.md已写完整原文，钉bd6ce236/ sender822fd138.../15文件manifest，19:15–20:15Z、≤3笔单≤.03合计<.10、健康早退、15后续块、nonce/真实费用/余额收尾。原250预算used198余52，至少12收尾不足完整一笔不签；不key2、不普通LIVE，须用户本人当轮t2-c112授权。
3. 一级18:50已准observer5line，18:51:58 2684789→3195547/610f4ee8...，备份c158/cursor/gaps，S0/S1/U26D未动。10min独立head探测两free端点403；监视请求格式与生产不一致导致外lag未知，自动failclosed按裁决19:02:46回滚→3209830/c32e25e4...。gaps始终1/24838不变；不把内lag41当外部PASS。
4. 改用生产请求格式dRPC200/head52564532，请求前cursor52564424，保守lag108；此probe在窗后且有队列等待，不能反称原条件已PASS。免费headprobe5/20，原observer pool2000累计694，S1预算不动。仪器问题及短暂Macsync重复已坦白留证；当前主sync60002钉3209830，备78102不动，不擅重新部署兼容。
5. S0 3185242十分钟20样本/615.979s进程及五SHA全正常、HBloop76→215、candidate0；watch旧HB直到窗末无新轮，不能称完整报价恢复。19:00:49首新watch22RPC/947.35s/408/coverage0，候选19:00:47 line339也408gate_tripped（offset未退/row用5）。不restart storm。
6. 408实现medium31554/guard31819尚在产出本地diff，未验收/未部署；自设19:00deadline已过留记，新增candidate408事实写ADDENDUM，不擅扩资金scope。独立新运行长等待只读diag medium63359/guard64290、deadline19:40Z，AST持续peer/有界排队证据，非第三原sharedgate修复。
7. REPORT-S1-R4-SECOND-PREFLIGHT-ACCEPT/REPORT-OBS-PAUSE-DEPLOY-ROLLBACK含原始证据与限制。S0≥3逐对仍未达，S1真实smoke0笔；下T035按退出通知继续，授权原文等待一级转用户，不签发。
