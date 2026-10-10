[BLOCKED] R044区间包根复核主体通过，原档原预算小返修真实watchlist与终点冻结；尚未启动新冒烟。
range提交fcb37a665291c995f0ddec82492f4df3288a7bfe，tracked clean，原worker58407正常exit0。
根实际复跑range adversarial4/acceptance21/controller4 PASS，含8.8blk/s/部分batch失败/慢RPC退出/union去重/95与94反例。
区间getLogs/async已替代旧逐块getBlock，12rps/12000与100000/429停保持，沿用d343二进制。
真实watchlist为_meta/pair_index/pools/v3_onchain_fee_venues，含1080池；当前后备parser得到4个顶层键，4个非法地址。
现engine显式订阅有效地址优先，后备bug不代表已发非法真实请求；本轮未连真实RPC。
engine断开时bridge只删clients，终点仍在sampler等待后cleanup取head，会混清理期间链增长；需冻结真实engine结束边界。
已让原档一次小修，不新档、不延长；修复不缩链上分母、不伪造空尾/clear gap。
PID60126/wrapper60125/独立守护60127，原截止2026-10-10T19:38:03.091223+00:00。
只离线fake，补真实watchlist/关闭后延迟sampler负例；spec T001/R044-ALCHEMY-RANGE-SMALL-REPAIR-SPEC.md。
修复过后直接新run900s冒烟；PASS先notify一级再2h；原运行与原始输出全部保留。
证据T001/R044-ALCHEMY-RANGE-REVIEW.json；TASKS和状态板已追加，不模型等待轮询。
