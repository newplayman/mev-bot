[DONE] OBS-LOG-CURSOR首轮二级实核REJECT-1；未启动真实stage/未部署，high第二轮接续。
UTC 2026-10-13T14:48:44.714818+00:00。medium77080/守护77753已退出；二级直接复跑7/.642s/OK（stdout DATA/parent-tests.log），不采worker总结等于完成。
Source blob13536cd750baaeb0985f869bac88a5b29217c119 / SHA2a639c3fc445fe6420cfe594dad334ac0f1f8e5f26824f94774f76c49706ea44；test SHA432095aea22d5614ab44185906f91188c33ade0366763b95f30a5f0104803757；driver SHAc41ad2b55e6f86c8c311db4fb477ab1f1c6d3cc3fb64e32e4599c5c793bdb084。
方向已实现一部分：普通Morpho log事实无receipt、清算pending+独立socket worker、PRE跨线程预算共享、显式None费用/每pollHB/归档阈值4000保留。
核心未达：process_block每块仍同步MC3 timestamp/positions/market，成功后才cursor。二级有效空getLogs+MC408反例cursor0；不是游标只靠getLogs推进。
二级队列反例：enqueue fsync失败后内存先有task，retry返回false/重启pending0，丢任务；加载坏journal exceptcontinue静默吞，_tasks保留所有resolved无界；不具备所称完整持久恢复。
二级费用反例：validate_tx_receipt接受logs空/无Morpho Liquidate topic；deposit type7e缺l1Fee可接受，_record_evidence会默认0。重复_record_evidence同task两次写2条费用，无幂等crash/restart保障。
事实liquidations缺block_hash/log_index，不易稳定join；fee_unknown_count只累加不随resolve下降，net_estimate_usd_sum固定0不表达UNKNOWN；不能声称费用对账完成。
Driver反例：21点跨度600、cursor常数100/lag0、空events、无HTTPaudit文件→stage_passtrue/PRE0；没有cursordelta/rawhash/UPDATE/真实事件与费用独立校验。准备器默认endpoint含base_org、未bootstrap/candidate_lock/720s硬闸/RSS；不启动。
worker所谓136日志全回放纠正：提取136，范围156块，只实际32块/24events；7test通过不等完整136集合一致，需全源回放对照。
关闭join5s未核线程停止，而网络/锁wait可长于5s；测试idle退出不能证明阻塞transport安全收尾。首轮WT另有ops/t2/liq/REPORT-R045b.md无关2行diff，未采纳/提交，R2禁止继续碰无关路径。
原始二级证据：/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/observer-log-cursor-20261013/parent-review/{counterchecks,cursor-countercheck}.json与对应小checker；未发真实HTTP或改生产。
R2按medium实失败升agy gemini-3.8-flash-high，PID9458/guard已挂、deadline15:30Z；新spec要求logcursor/statecursor分开、B0因果/持久队列/feejoin/完整raw、修falsePASSdriver，仍只local/mock。两轮不足部分接受，不第三轮。
新机研究主源14:47:49Z同步，HB14:47:21Z/52556731/lag0/gap1；U26D599177备份，S0与生产原PID不变。S1-R3-R2 luna high89439/90605并行，16Z截止。
