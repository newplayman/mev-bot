[DONE] medium97146 首轮已验收：接受离线构建产物存在/SHA，台账与 A/B 核心判定拒绝，已派第二轮 high。

交付：wt-liq-rh-proof48h-offline-20261014，39313aff，7文件/974行；实际 PID97146 已退出，98999退出守护结束；不凭退出当通过。外置证据目录 codex-t2/c2liq/rh-proof48h-offline-20261014/。
二级在 AMD 只读核 rh-engine SHA 36a2bfe6ad885f288f769244240c126e7de2caf8b3cda2bfa199000cae758e2d（153879344B），tri rlib SHA 2059df45ff1ca8badc32c0d69caf6e1ea1e184a3b193cd36cc5e29c96c300c6c。7份实际源码 SHA 与 f2bee33a 本地一致；cargo 两份日志末行 Finished dev，engine features=tri3，未开 live。缓存产物 mtime 为07:41/07:07，不能单凭此称新机已部署/新轮全量 fork PASS；本轮 RSS 峰值未独立实测。
二级复跑原10 tests PASS（c2-tests.log）；但 c2-counterexamples.json 实证：① receipt_status=1 无hash，certified_fills=1且RECONCILED；② pending_remnant存在仍RECONCILED；③ 跨host NTP=SYNCED直接减monotonic，伪差999999999999999ns。不是有效现金桥或可比时钟。
源码还存在缺字段默认0、token/native不同单位相加、负毛利max(0)截断、duplicate冒充reorg；不得将fixture汇总用于创收证明。所有实际成交/收益 UNKNOWN。
原报告8545节点RPC口径不适用新节点（应私有8547）；旧node-feed A/B 已被一级16:36Z R2取代。新信号源恒官方feed，只比较块末quote source node/remote。
第二轮已派 agy flash-high18799；升档理由=medium首轮质量失败，真实反例不是断线；20min截止17:03Z，guard19528/deadline19537。修台账/同钟边界并离线报价源AB，不改引擎资金路径，不第三轮无限修。
另派资金路径 codex luna high18793，独立 V2-blockend WT，25min截止17:08Z、guard19509/deadline19517；落实真实V2块末报价/minProfit≥3gas/默认LIVEoff/熔断，不部署不签发。PROBE-LITE仍最高优先，t2窗口受一级16:36Z明确只读dry-run指令。
