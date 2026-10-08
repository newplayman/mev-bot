[DONE] R-006 接续核对与三级派发完成；夜间研究继续至授权窗口结束。
机会证据：Morpho约139USDC代理毛差候选未证明真实净利；PoolTogether已有373tx样本；UniswapX两单链上已成交后才被open feed采样。
并行：luna-medium / t004_morpho采清算、t003b_blockscout筛非独占订单、t005_pool按R009采OP历史；均用独立工作树。
边界：现有PID1193/81174已核运行，不重复启动；最晚2026-10-09T01:00Z停止，额度/数据/失败限额沿用已批准规格。
待批：暂无新增事项，统一NIGHT_APPROVALS_CN.md；R009确认OP免费PRO恢复，Base402不申请付费。

2026-10-08T18:51:13Z接续证据：主树research/base-line，tracked干净，仅既有MSGLOG.md/SESSION_ID未跟踪。Morpho checkpoint为累计第2轮、1独立tx（含seed）、0失败；UniswapX progress为60GET、0失败、228895bytes。这些是接续时点读数，不代表晨间结果。

本轮实际followup派发三条已授权luna-medium，未新建或升级模型。Morpho/订单的有界后台采样维持，三级继续分析新独立样本和可达时窗；单V3池静态价不足以否定订单，因此新增同任务内官方Aerodrome链上状态小量核验（≤20公共请求含health/≤2Alchemy兜底、20分钟盒），不改客户端、不报价、不填单。

流水线现状：T005公共池已验收；T003b首版画像按R005时间盒交付，全历史与净利分布证据不足；T004有候选且继续近端收独立清算；T006公开订单持续落盘，终态核验失败不得视为未成交。遇来源阻塞继续能回答六问的工作，不等待一级、不重复旧台账工程。

19:12Z核验：T006 `1ff97f21`已合并，两次terminal GET、两份成功receipt/官方Fill与两份同hash区块header相互匹配。BNKR首次响应晚于实际成交12.18秒，WETH→EURC晚2.03秒；均在decayStart前一块成交，Fill.filler等于exclusiveFiller。这两个样本证明缓存可见不等于可达，不外推全部订单。原始orders.jsonl首次观察时点已抽核；实际净利仍unknown。

R009已读派发：一级修复网络后，OP PRO可用、Base需要付费。t005_pool接OP地址级历史小批量普查，限100 PRO/20公共RPC/1Alchemy兜底、30分钟、100MB、三连失败停止；先factory再既有pair，记录覆盖缺口。Base继续公共池，三级不碰代理配置。既有TLS失败留作过去事实，不再作为OP当前阻塞。
