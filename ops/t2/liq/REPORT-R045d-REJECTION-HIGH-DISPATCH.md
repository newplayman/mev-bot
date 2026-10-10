[BLOCKED] R045d f7848814根验收FAIL；已按v2升级flash-high，不合入旧结论。
- 根复跑10tests OK，但生产V4完整(-100,+99)反例将token0->token1解成token1->token0；主要方向错。
- 根仅修V4方向、保留原图matcher：两笔57fa7d81/f6a4e9f7由mixed变graph4cycle，原“0四跳”不成立。
- 原matcher任意重排edges却称连续闭环；图闭环与真实日志顺序、经济执行顺序须分别记录，缺trace保持UNKNOWN。
- 原合约净流205726是token raw units；未核decimals写205726 USDG/获利属于单位与收益错误。
- 根拒绝证据T001/R045d-ROOT-REJECTION.json；原报告/数据保留。官方源PoolManager/Pool链接在spec。
- high需真实ABI生产测试、trusted manager、严格解码/receipt与log去重、精确单位/UNKNOWN、全量重跑与动态报告。
- 离线0RPC；只可少量读官方代码冻结，禁止key3/Ohio/真钱，旧data不覆写。
- 新PID5531、独立守护5532，截止2026-10-10T22:21:49.196028+00:00；档位high仅一次。
- 新spec/dispatch T001/R045d-HIGH-*；R044保持优先。派完结束本轮。
