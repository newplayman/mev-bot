# G-K：RH wsNET/USDG 每日触发器

- 只读 Morpho GraphQL：动态解析 RH chain ID；唯一市场要求 marketId=`0xaa586d…330589` 且 chain、wsNET、USDG 地址与官方响应一致，不以 symbol 单独识别。
- 官方 endpoint `https://api.morpho.org/graphql`；raw request/response、UTC、HTTP status、URL、SHA、变量、解析 pointer、分页证明和 manifest 存于外置 data；数据目录由 `--out` 指定。
- 查询全 RH markets 分页及全 RH 近 7 日 Liquidation 分页，再按精确 marketId 过滤；用 `chain:txHash:logIndex` 去重。缺 identity/time/金额、API error、429、空缺页或无 countTotal 均 UNKNOWN；429 即停。
- 三值 OR：7日毛奖励 ≥$3,000；当前借款 USD ≥$5,000,000；滚动24h清算笔数 ≥3。只有任一条件证真才 trigger；未满足条件但有未知项时整体 UNKNOWN。
- 毛奖励使用 `repaidAssets / 10^decimals × price.usd × (LIF−1)`；仅接受 price 时间戳不晚于事件时点。LIF 官方定义见 [Morpho liquidation docs](https://docs.morpho.org/learn/concepts/liquidation/)；原文缓存 `sources/morpho_liquidation_docs.body`，HTTP 200，SHA `2974375412e3d0930ef4db6d17f843cfeb9ba4b474cb48ef932225f709737f64`，LIF 公式段；不把还款本金当奖励。
- 旧 wsNET 原件：外置 `gen/g002/last7d_morpho_liq_events.json` SHA `18e9c932a7ba5982fea8b05bbef594720feea64335da0ad7a409ee4df763a450`；命中项 `/0/market` 给出 marketId 与两侧资产地址。实时精确确认见 run `002_markets_0.response.body` 的 `/data/markets/items`。
- 每个请求最多150次、执行最多300秒；G-A/GI/GJ约定共享外置 `research-http-shared.lock` + 时间戳限速≥1秒；checkpoint 和原件保留。
- 实跑 2026-10-11 11:40:48Z–11:40:53Z：markets 409/409，RH 近7日 liquidation 53/53；目标市场44条，滚动24h 14条。仅事件数触发；借款 `$880767.6425771314`，官方 state 时间 `1791718822`；44/44 毛奖励USD UNKNOWN（无不晚于事件时点价格证据）。
- 到期 `2026-11-10T23:59:59Z` 起不 HTTP；测试在该精确时点确认 0 请求，`EXPIRED_NO_HTTP / NOT_TESTED`。shell runner 有全任务 PID flock。
- cron 待挂：Asia/Shanghai 08:17 = UTC 00:17；Mac 睡眠可能漏跑，无补跑保证。本次不改 crontab。入口 `tools/onchain_research/run_gen_gk_wsnet_trigger.sh`；配置 `gen_gk_wsnet_trigger.cron`。
- G015 三档：推进暂不支持（可达净利/基础设施成本比 UNKNOWN）；低成本待命作为有界观察选择（成本金额仍 UNKNOWN，不宣称零）；放弃无证据。爆发期权未量化，避免由未知推导净利或成本为零。
- 复现真实原件：`python3 tools/onchain_research/gen_gk_wsnet_trigger.py --verify-capture <run-dir>`；测试需设置外置 `PYTHONPYCACHEPREFIX`、pytest `cache_dir` 与 `GK_CAPTURE_DIR`，包括真响应离线重算、篡改拒绝和 GA 共享锁测试。
- 原件/来源/代码 SHA 索引：外置 `gen/gk_wsnet_trigger/evidence_sha256_manifest.json`、`source_manifest.json`；测试 stdout `pytest_final.stdout`。raw 不入库。
- 首验拒绝（commit `1f186745`）：旧 verifier 信任 result.market/coverage；旧 evaluate 未绑 canonical chain 和完整窗口；Collector 接受超 150 预算。该版不作为验收依据。
- 修复：verify 从完整 request/response ledger 重建链、市场分页、交易窗口和所有派生字段；严格校验请求变量/页边界/原件SHA/响应状态/GraphQL errors/manifest文件集合，重签结果不能改变借款、市场身份、页数或阈值。
- evaluate 只接受 chain ID 4663、固定 marketId 与抵押/借款地址；事件限于声明的 [start,end]，价格需在事件时点或更早，借款 state 缺失/超过24h为 UNKNOWN；重复 identity 冲突为 UNKNOWN。
- Collector 接受预算仅 1..150、deadline 仅 1..300s；共享锁等待计时、每个请求受剩余时间限制；单响应上限8MiB、全次32MiB。超限/请求失败保留UNKNOWN，不继续分页。
- 修订后真实原件重建在外置 `repair-20261011-final2/`，CLI 离线复核 stdout=`repair_verified_final.json`：3 请求、markets 409/409、交易 53/53、目标清算44、滚动24h 14，trigger=true；重签借款篡改与原始响应改字节都拒绝。
- 扩展测试 stdout：外置 `pytest_repair_final.stdout`（11 passed）；覆盖预算150/151、超时、错误/空/GraphQL errors、重复identity冲突、错链/未来事件、过期零HTTP。
- 当前可证触发仍只有真实滚动24h笔数14>=3；借款880767.6425771314未达阈值；毛奖励金额 UNKNOWN，不据此推断净利。shell 将 Python bytecode cache 指向外置 cache。

二级最终验收附注（T204）：aed13dca原17SHA/11tests、3原HTTP离线复跑/fake-borrow重签拒绝通过。父最终发现3个冲突identity仍true，作局部小修排除全部冲突，并排除7d外身份/缺price timestamp不估毛额；本线14tests（含真实capture）通过，新3HTTP dry-run原件复跑通过（RH55事件、目标7d46/24h16）。无关GA0修改/其依赖测试不导入，GK自己同host共享锁保留。已挂本机用户cron 08:17 CST=00:17Z（/bin/date证实+0800），原crontab两行完整保留；执行代码固定外置installed-final快照，SHA 79bbb25f3f38ea38464b59cb604c45ac53e2f2283574a54455b272a793a94923，每次worker+PID guardian/330s外层超时，expiry后0HTTP。cash/net仍UNKNOWN，LOW_COST_STANDBY仅观察。cron不是精确实时触发采样，Mac睡眠可能漏每日执行。
