[BLOCKED] top1证据schema与main准入已实现并fake验证；账户/费用仍UNSET，执行待父审。
分支 liq/r035-threaded-feed；未合根、未运行20次；全程离线。
原始R029 gzip SHA256 9a6751c35daf52c064e9cdb5a28110751ccf5403261304108a3f1c939325a343。
G018 candidate_pairs SHA 333d2b42d7c70af564669b006d58f445fa4d996527a1bb858c54f179ef745688；top1 451816去重pair tuples，rank=1。
top1 raw候选1113/1113恢复；6 distinct tx的calldata literal含池且各自join一条成功validated V3 Swap，共6/6。
证据 ops/t2/liq/T001/R035-G018-TOP1-TRUSTED-EVIDENCE.json：含每笔tx hash、calldata全文/SHA/池byte offset、candidate pair、真实log字段。
源SHA：validated_swap_logs 8d991427e62ec89e1fe63b843d897b3b60f52f9c0d1bd63482a5031dd33b92b8；analysis_result 1fd2c8fa6bca38cd71e541eb731a49506623451980a1805e76c07e7d13819db6。
排名按unique pool+trigger_tx+candidate_tx+sender tuples；source SHA和typed counts纳入schema，不伪造pair标签。
main新schema校验rank/源SHA格式/typed counts/不同tx/候选关联/calldata SHA+offset/同池Swap join/阈值>=5/trusted集合精确相等。
fake main成功E2E走新schema；旧pooldoc准入兼容测试仍通过。
wrong pool、wrong selector、重复tx及不足5样本tamper均fail closed；真实top1证据也通过validator。
top1 max20模板evidence path与SHA绑定，4组trusted router-selector只来自六笔literal-hit；账户/费用UNSET、execution_enabled=false。
top2仍有12/1408 distinct literal命中，但尚未生成validated-log准入证据；本轮只实现top1。
之前返修保留：future timing为NOT_SENT_DISCARDED；ARMED reserve由carry-in/summary锁定；UNKNOWN锁定、NOT_SENT释放。
SKIPPED_THROTTLE走async FIFO；所有执行线程hotpath fsync计数；fake send与BR throttle通过。
reader存活时close显式失败且保留flock；fake阻塞estimate期间reader仍推进。
定向fake测试51 passed，1.18s；stdout SHA256 a4db7e6e7cabbf74f89a3ac6b93c7698f9d5bf5b75a4c7fbc68d8e6d27a08a3c。
本轮增量diff外置R035-G018-STRICT-SCHEMA.diff（不含报告），SHA256 a78dbaf61cae44c245c4b253276f5d17da5f31f9c69703afb597437ef87ef75c。
