# G1 工程资格检查表（初核 2026-10-13T19:50Z；截止 10/16）

依据 INBOX 19:43Z、PROTOCOL 19:49Z 及一级当轮消息。旧“平静日≥3条”前置取消；按一级21:10Z裁决，原五项及新增第⑥项全部 PASS 才进入 LIVE 信封，当前不能声明资格通过。

| 项 | 状态 | 已核证据与缺口 | 接续 |
|---|---|---|---|
| 1 真实 S1 冒烟 | PASS（K1链路，非盈利资格） | K1 c17fa064…块52603200/status0/健康早退0xddeb/确认211/nonce2；实费476219120079wei≈$0.001157423，6allowance/自身position/合约资金N-1/N零差，旧UNKNOWN留证并追加结算 | REPORT-T112与T114；K1四行账d8663a62，0RPC重核；不重做真钱交易 |
| 2 原节奏 observer→生成器→签名器回放及赢家逐对 | PARTIAL / AUDIT_CLOSED | 独立462/462/406与3样例fields对账；真fb/recvUTC/真实sender硬闸未知，medium driver篡改市场/费用仍PASS拒收 | 两轮+根17行审核收口：SHA/join/篡改已证，但历史签名为selector-only、无真实sender闸；真fb/recvUTC仍UNKNOWN，应用流录制在跑 |
| 3 三条停机实触发 | PASS（历史 fork 范围） | P3_FORK_REHEARSAL_PASS.json 与 forkproxy/p3_rehearsal.out 载荷及文件 SHA 相同 a7a452ad042123e58f26497e10c7b8717e51d6052662742a2f2d2944af3ec44a；源码 53123de8e511dd43a8e2feab66eb75e84876699738a415651c8f47f2ea02aaa4 仍一致；三记录均 new_signature_or_tx=false | 直接引用既有一级 ACCEPT；不称当前新版 sender 重跑过 |
| 4 全量 HF<1 评估含低于 minProfit | PARTIAL / WAIT_INTEGRATION | 两轮源码4173ff15有界接受、默认关未部署；10专题/13反例过、127项有基线既有1失败，独立覆盖分母UNKNOWN | 待S0报价恢复再整合；核输入→各排除原因与低利润样本/offset，241与执行白名单分开 |
| 5 transmit 来自 flashblock + 链头差告警 | PARTIAL / FAIL（流来源） | 生产 c158 冻结源 SHA c32e25e4… 第1121–1128行使用 eth_getLogs，默认关闭逐块feed读取；无 flashblock 流实证。health_tick.sh:36–38 按 lag<150/失败 WARN（代码已证、当前运行效果未复核） | 准备免费WS/付费RPC双轨；不擅重启observer；真实录制 transmit 对照块/tx/时间/流 index |
| 6 G2残余F-R1/F-R2已修并独立复核 | PARTIAL / NOT_PASS | b0e517b3/5f89d804，safe94+pre22；真实K1 status0/streak1修正、资产负delta UNKNOWN、官方Slipstream身份录制回放；高审无正式REPORT且8闸未执行 | REPORT-T120；新机同SHA CLI缺production crashstate/0RPC退出1，fullpath dry未PASS；P7自动/observer3块6s30s/241分母未证，不登记LIVE |

逐文件完整 SHA/存在性与 P3 解析断言：DATA/g1-qualification-20261014/initial-evidence.json；P3 文件末 rc=0 需 raw_decode，不能当纯 JSON 损坏。
新内容型验证 = 独立复核 ACCEPT + golden fixture真实事件回放 + ≥1笔真实最小交易；取消机械65min，授权 SHA 绑定保持。已完成8031s两次只读仍保留历史证据。
新参数已获批准，但只在 S1 冒烟收口后交 t2-c112/codex；R5冻结manifest16项、新300预算used73余227；旧R3 used198/250只读保留。P7 = min(可清算量,深度/3)，无名义上限。

Denim后续只读迁移待办：10/21 Sepolia后评估；当前主网仍按现工程，G1⑤真实流来源仍需实证，不将计划升级当已上线，见RPC双轨方案末节/官方链接。

F-R3按用户现行发行方代理许可：不新增“一律排代理”过滤。发行方升级/暂停/黑名单等残余风险由一级写入LIVE信封由用户知悉承担，不推断异常最多亏gas；第⑥项不能替代这项风险告知。后续批次规格见SPEC-S1-POST-SMOKE-B0-FR-CN.md，现仅准备未派码。

2026-10-13T21:40:20Z G1⑤流诊断两轮收口：二级独立83+83帧完整Brotli复原、1077+353 RLP调用意图锚，既有rawSHA不变；不是应用provider真实transmit/规范块对照。recvUTC/提前量仍UNKNOWN，资格不PASS，见REPORT-G1-STREAM-SOURCE-DIAG-R2-ACCEPT.md。G1④本地实现已并行派default medium831/guard827，独立WT，合入/生产整合等S0 watch R2验收；不扩监控241或改策略。

2026-10-13T22:15Z 更新：④medium831首10安全替身测过但实际candidate1→0/坏ledger接受/缺collateral算HF0拒收，未合未生产；high21343/guard21339同R2、最新S0 a1fd3663基准、23Z。S0已换3410663，21点649s两线程与offset推进证实，但GraphQL排队仍阻塞quote；不是G1全量评估已PASS，见T044及两验收报告。

2026-10-13T22:53:38.751136+00:00 ④两轮部分接受4173ff15/30行二级修，默认关闭未部署；10专题与13反例过、完整127有基线既有1失败，未资格PASS，独立覆盖分母UNKNOWN。②medium52025只读审计原节奏与实际生成/签名入口、真实fb证据；S0报价阻断诊断high52009，两槽23:30Z。

2026-10-14T00:13:38.073193+00:00 G1⑤应用流R2两轮PARTIAL：真raw14=12head+2ACK/0FB，未证ABI UNKNOWN；根17行审版6测+3schema反例翻转/16MiB有界拒绝/无覆盖过，不生产/不transmit资格PASS。REPORT-G1-APPLICATION-STREAM-CAPTURE-R2-ACCEPT.md。

2026-10-14T18:03Z接续：①真实K1已PASS并于18:04只读文件重核；⑥同批钱码已实际运行。常设R2采纳observer≤3块/head6s/HB30s；⑤现新机209868停，不能沿旧health_tick lag150宣称LIVE fresh。②API20大赢家仍PARTIAL、历史因果quote0/20，③历史fork证据不代新版本回归、④全量HF账整合未全验。新版执行前全部残余须明确，不因已发smoke而全资格PASS。

2026-10-14T18:41:04.360303+00:00 T115：F-R1/F-R2/B0候选3eb/e94交付170单测，root真实K1录制回放揭status0一次误熔断，首验REJECT/独立6247在跑。readonly资产snapshot前返回/生产crashstate缺，真实golden和新机dry未PASS，常设资格仍关闭。

2026-10-14T20:25:11.326544+00:00 T118/T120：U26D599177原c32仍推进，长catchup读头/HB被挡，独立真头证明约2k滞后，缓存lag91假警论拒；新机209868停，⑤不能供LIVE fresh。⑥两轮部分接受，独立高审仅94+22子集/8审import失败，真stage缺crashstate；完整四验仍BLOCKED，见REPORT-T118/T120。

2026-10-14T22:41:46.700833+00:00 T128：e58/4564 fresh两轮+独立真实函数堵旧true-lag5漏放，8合成1rps场景费用UNKNOWN全拒、实机可发未证，⑤/首版四验不PASS。原子末读新scope只文档agy已派，不第三同scope送钱码，不启LIVE。
