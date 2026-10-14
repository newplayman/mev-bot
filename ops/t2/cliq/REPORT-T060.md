[ESCALATE] T060 c2-liq：按用户新决定启动G1/M4与LAT-3S，旧返修已验部分（2026-10-14T12:35:19.919160+00:00）

1. 已重读PROTOCOL12:21/INBOX12:23/12:25：作废10/15 12Z无AB早关建议；节点看G1＝节点机级CPU上decode→revm套块→找套利→签名同事件内部全链p50≤5ms，必须记CPU型号。M4本线最高优先、断线立即重派。LAT-3S终报14:30Z。
2. M4-G1-CORE-REVM-R1 agy gemini-3.8-flash-medium实际70900/wrapper70892/launcher70879；guards70910/70911，截止12:46:52Z。本轮≤18min，长编译/计算挂AMD后台/守护，真正Rust计算，不复制expected_res，不用子段分位相加当total。
3. M4-G1-SIGN-ASSEMBLY-R1 codex gpt-6-luna high actual70915/launcher70912；guards70916/70917，截止12:46:52Z；例外理由写测试签名/交易编码接线。仅进程内合成test-key/非RH fixture、无真实钱包/secret、禁transport。只有同CPU、同事件完整core+sign齐才G1可判；签名局部PASS不当全链。
4. LAT-3S-R1 agy gemini-3.8-flash-medium实际71165/wrapper71155/launcher71154；guards71169/71170，截止本轮12:46:54Z。须先交码/test/实际启动30–60min后台collector及退出guard，14:30Z终报。
5. 三单独立WT/spec/evidence与安全PID在/Volumes/My Passport/Local-Migrations/codex-t2/c2liq/g1-lat-priority-20261014T122850Z/items.json及root-safe-count.json；当前实核3在跑（agy2/luna1），max4无下限。三级新spec均防删/禁宽ps/新路径。
6. LAT同client单调clock：9642中继/8548 node heads+logs/第三方免费logs；禁新官方feed、禁用seq当block，真实tx_hash/blockhash/日志join、firstsocket时间戳与CPU/处理滞后/队列/drop证明无积压。不等同最快官方原生feed，缺data UNKNOWN。
7. 根已核[Alchemy RH eth_subscribe](https://www.alchemy.com/docs/chains/robinhood-chain/robinhood-chain-api-endpoints/eth-subscribe)文档列logs；[Alchemy CU](https://www.alchemy.com/docs/reference/compute-unit-costs)普通WS推送0.04CU/byte，订阅10CU；[Chainstack RU](https://docs.chainstack.com/docs/request-units)按setup及push计请求，账户模式影响RU。文档支持≠本账户实测支持，仍由collector核链/免费配置与single WS。
8. 第三方本单64主动请求/8MiB push/derivedCU≤340000局部硬封，单连接/首次4xx429立停，free路径缺即保留node/feed两路，不复制key/不用key2或dRPC付费轨、不把缺CU/实账单填0。Key只允许collector按现有env_file引用运行时加载，代理不可cat/source/打印。
9. 节点本机优先受AGENTS§5限制：不让codeagent上node，也不执行ROLE未列闸脚本；LAT可先prod独立轻reader，M4先AMD构建/实测写CPU差异，节点本机可审包先完成再列具体需批动作。没有迁移签名key，没有实盘/服务动作，node CPU完整G1暂UNKNOWN。
10. B8 READSAFE fallback9232b0cc原6+新12tests根复跑18PASS/0.030s，修读取流/8MiB cap、request intent/半响应timeout证据/mono起止/永久halt/历史sync闸；仅离线helper接受，无新RPC。原十请求4688B/992010Panic停止仍partial，Route01真实费用/eligible UNKNOWN。
11. 新诊断：992010 minProfit=uint256MAX，原源码assets+minProfitWei可能overflow→Panic0x11（HYPOTHESIS，未核执行PC），不改冻结包/合约/参数或重取。原target83350115=0x4f7d263，文件a944与bytebade分开。
12. LC runtime fallback52757 wrapper0但不认完成：root8 fake-tests PASS/0.04s，仅adapter接口。真实_close_segment仍release()不传failure_class，两个新stage保留、未达到单一权威stage/真实raw分类接线，滚动留存部分UNKNOWN；拒部署，不为LC占G1最高优先资源。
13. LIQ-LC-BUILDER-DELETE-20261014：执行器自报曾apply_patch Delete File删除新草稿build_stage.py，后新不同路径builder；与V007无关。根查询精确调用匹配0，日志439/530只有自报，登记SELF_REPORTED_NOT_TOOL_VERIFIED，具体影响/草稿恢复UNKNOWN。上次notify“删除动作已核”过强，已更正；没有证据表明触及生产快照。
14. 旧任务17536/28930/29164/39691/47509/52554/52757退出/截止消息仅归档，不再起旧采集/提醒。T058/T059旧节点建议以本报和最新协议覆盖。T059内容保留作历史，当前入口本报。
15. 本报原件/Volumes/My Passport/Local-Migrations/codex-t2/c2liq/fallback-root-accept-20261014T123207Z/verification.json、capture-root-18-tests.stdout/exit、lc-adapter-root-8-tests.stdout/exit；当前角色授权与安全硬线不因报告扩大，下一轮先核本批三个实际产物与进程。
