[ESCALATE] T-001 C1：最终版五笔fork成功，但真实早退出未达50k目标
最终合约060d0fd4/runtime SHA256 3241ceb81bca02c006f73a94b5977600e69103bb8b08143d5654de2417bbbf8f保持不变；5/5真实回调已交付，第四与第五receipt父分别核status1/CandidateAttempted true。
第五B82994739 gas770833，USDG净利441255539raw、在位者495257639raw，差−54002100raw；历史B−1+目标timestamp方法、不重放同块先前交易的误差已披露。
第五receipt：/Volumes/My Passport/Local-Migrations/codex-t2/tmp/liq-fork-82994739-f1e8677e-receipt.json；SHA256 d57e8db30a3bc1f15d1bbe94d6f61815087a15089e2c8aa4d9a99ca40c237f07。
真实零债务健康早退：本地receipt status1，CandidateSkipped HEALTHY；gasUsed287472，intrinsic23792，execution263680；没有调用Morpho liquidate。
trace一级调用实测：Oracle price230769、Morpho position5045/market6929、IRM5356gas；Oracle本身已超50k，因此只优化其余计算无法使有债健康路径在此状态达标。
早退raw：/Volumes/My Passport/Local-Migrations/codex-t2/tmp/l1-contract-T001/early-exit-healthy-82994739.json；SHA256 a605bd9ed43f8d4452ea4322a25b79ff619348af589c93a7fc53047b78af0678。父已解析receipt/trace核上述值。
方法边界：复用第五fork缓存与最终runtime，local block number=82994741（B+2），但timestamp1791429791比目标1791429606晚185s；不是严格历史目标prestate，不编造+1s。
需一级裁决：SPEC A的早退目标≤50k是否接受“实测目标未达、继续严格每日预算/次数/单笔gas cap”的小额候选，或调整设计；完整C1尚不自判通过。
建议保留当前五笔验证runtime。零债务可先读position直接跳过oracle/market/IRM，但只改善零债路径，不能冒充有债健康≤50k；未实施。
可继续工作：C2时钟关联小补/独立核验、新6h零发送；C3离线授权/receipt/命令彩排；L2只读12h采样。无真钱部署、充值或发送。
第五基线更正：三级实读B−1余额6553485825，而非先前跨样本沿用6553491218；本次增量441255539与V2+V4 outputs−repay一致，要求最终统一五样本receipt Transfer对账。
父独立解析最终五receipt USDG Transfer流入−流出：B83906333=798287344、B83578664=41004799、B83560562=5348515、B83544471=25377227、B82994739=441255539raw；与route outputs−repay一致，仅fork净资产非主网实际收益。
