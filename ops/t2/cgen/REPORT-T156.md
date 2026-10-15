[ESCALATE] T156 observer候选有实改与9测原件，成本准入判词拒，独立high已实际派。

2026-10-15T03:25:27.598018+00:00。作者high88279实际03:23:01Z exit0，候选598906f1d171c8a8e9f9a0f57569c64b97406521 / parent770cb093，source fa3bbd2b16a3132f453d258fd4fa97ca0176d892d94e62e8dc6ac53fd10ee207，rootSHA/HEAD/status clean实核。允许范围observer106行变动(总diff含新401行test)；paid gate等未改。
- 防删先scan：diff/test禁删0；全source文字两命中data_pos.removeprefix非os.remove调用，精确AST删除调用0，ROOT-SAFETY-FILTER.json留证，不把误匹配当违规。
- 原test_stdout实际Ran9/0error/OK。只接受作者9测结果，不采PASS_OFFLINE_CANDIDATE判词；原baseline手工loop，case09 run实际blocks_processed0，case02实际data_fresh=False、扩head可能多于30s，不能照抄全修复。
- 源疑点待独立：catchup无读取补last_head_read_time；启动poll失败后裸RPC fallback即便stop/pause；head0/回退也可能更新成功时间。Helper9测不能替调用者反例。
- 成本拒：43348call=43200+48+100的48/100无source上限；GraphQL刷新不等eth_call；receipt publicnode失败回退drpc实际存在，paid支持/成本未证不能算全免费0CU；预存10不是当前余额。报告$0.519288只算假设组合，完整需求UNKNOWN，不准试跑。
- ROOT-REVIEW-1.json原OUT逐项留证。独立agy flash-high worker98740/guard98738/wake98739已派，OUT/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/observer-head-scheduler-independent-60g13rxb，截至2026-10-15T03:32:48.330187+00:00；按用户新规独立必high，实际caller反例/计数成本来源，不改source/不联网/单槽不占RH。
- 不重复旧两轮手写proof spec；此为新实现质量1评估+独立验证，原source/paid gate未部署；独立完成后仅按证据给一次质量修订scope。
- R5最后209/300余91/24预算未用，真输入/full dry仍缺，S1 ff/caeb窄修不变；新机observer209868仍停，生产试跑与dRPC额度仍需设计审后用户另批，LIVE不放行。
