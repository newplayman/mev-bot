# G1 工程资格检查表（初核 2026-10-13T19:50Z；截止 10/16）

依据 INBOX 19:43Z、PROTOCOL 19:49Z 及一级当轮消息。旧“平静日≥3条”前置取消；按一级21:10Z裁决，原五项及新增第⑥项全部 PASS 才进入 LIVE 信封，当前不能声明资格通过。

| 项 | 状态 | 已核证据与缺口 | 接续 |
|---|---|---|---|
| 1 真实 S1 冒烟 | R5_TECHNICAL_PASS / WAIT_USER_R5 | R4预算正确签前停；R5最终7db2d1bb独立114PASS、golden fixture回放、20:50一次签前只读PASS，73/300余227；0真实smoke/NOT_ARMED | 一级21:02Z终审ACCEPT且已交用户；等待用户本人t2-c112贴出，不催不开批；真实交易及收尾原证交付后再验 |
| 2 原节奏 observer→生成器→签名器回放及赢家逐对 | PARTIAL / AUDIT_CLOSED | 独立462/462/406与3样例fields对账；真fb/recvUTC/真实sender硬闸未知，medium driver篡改市场/费用仍PASS拒收 | 两轮+根17行审核收口：SHA/join/篡改已证，但历史签名为selector-only、无真实sender闸；真fb/recvUTC仍UNKNOWN，应用流录制在跑 |
| 3 三条停机实触发 | PASS（历史 fork 范围） | P3_FORK_REHEARSAL_PASS.json 与 forkproxy/p3_rehearsal.out 载荷及文件 SHA 相同 a7a452ad042123e58f26497e10c7b8717e51d6052662742a2f2d2944af3ec44a；源码 53123de8e511dd43a8e2feab66eb75e84876699738a415651c8f47f2ea02aaa4 仍一致；三记录均 new_signature_or_tx=false | 直接引用既有一级 ACCEPT；不称当前新版 sender 重跑过 |
| 4 全量 HF<1 评估含低于 minProfit | PARTIAL / WAIT_INTEGRATION | 两轮源码4173ff15有界接受、默认关未部署；10专题/13反例过、127项有基线既有1失败，独立覆盖分母UNKNOWN | 待S0报价恢复再整合；核输入→各排除原因与低利润样本/offset，241与执行白名单分开 |
| 5 transmit 来自 flashblock + 链头差告警 | PARTIAL / FAIL（流来源） | 生产 c158 冻结源 SHA c32e25e4… 第1121–1128行使用 eth_getLogs，默认关闭逐块feed读取；无 flashblock 流实证。health_tick.sh:36–38 按 lag<150/失败 WARN（代码已证、当前运行效果未复核） | 准备免费WS/付费RPC双轨；不擅重启observer；真实录制 transmit 对照块/tx/时间/流 index |
| 6 G2残余F-R1/F-R2已修并独立复核 | WAIT_SMOKE_CLOSE / NOT_IMPLEMENTED | 一级21:10Z已定：sender独立factory推导池地址、中间币白名单及逐资产收尾均为LIVE前必修；当前R5健康早退在swap前，裁决不影响本次冒烟 | 与B.0-2参数同批，冒烟真实收口后才派t2-c112 codex luna high；独立复核ACCEPT+golden fixture回放，未修不能进LIVE信封 |

逐文件完整 SHA/存在性与 P3 解析断言：DATA/g1-qualification-20261014/initial-evidence.json；P3 文件末 rc=0 需 raw_decode，不能当纯 JSON 损坏。
新内容型验证 = 独立复核 ACCEPT + golden fixture真实事件回放 + ≥1笔真实最小交易；取消机械65min，授权 SHA 绑定保持。已完成8031s两次只读仍保留历史证据。
新参数已获批准，但只在 S1 冒烟收口后交 t2-c112/codex；R5冻结manifest16项、新300预算used73余227；旧R3 used198/250只读保留。P7 = min(可清算量,深度/3)，无名义上限。

Denim后续只读迁移待办：10/21 Sepolia后评估；当前主网仍按现工程，G1⑤真实流来源仍需实证，不将计划升级当已上线，见RPC双轨方案末节/官方链接。

F-R3按用户现行发行方代理许可：不新增“一律排代理”过滤。发行方升级/暂停/黑名单等残余风险由一级写入LIVE信封由用户知悉承担，不推断异常最多亏gas；第⑥项不能替代这项风险告知。后续批次规格见SPEC-S1-POST-SMOKE-B0-FR-CN.md，现仅准备未派码。

2026-10-13T21:40:20Z G1⑤流诊断两轮收口：二级独立83+83帧完整Brotli复原、1077+353 RLP调用意图锚，既有rawSHA不变；不是应用provider真实transmit/规范块对照。recvUTC/提前量仍UNKNOWN，资格不PASS，见REPORT-G1-STREAM-SOURCE-DIAG-R2-ACCEPT.md。G1④本地实现已并行派default medium831/guard827，独立WT，合入/生产整合等S0 watch R2验收；不扩监控241或改策略。

2026-10-13T22:15Z 更新：④medium831首10安全替身测过但实际candidate1→0/坏ledger接受/缺collateral算HF0拒收，未合未生产；high21343/guard21339同R2、最新S0 a1fd3663基准、23Z。S0已换3410663，21点649s两线程与offset推进证实，但GraphQL排队仍阻塞quote；不是G1全量评估已PASS，见T044及两验收报告。

2026-10-13T22:53:38.751136+00:00 ④两轮部分接受4173ff15/30行二级修，默认关闭未部署；10专题与13反例过、完整127有基线既有1失败，未资格PASS，独立覆盖分母UNKNOWN。②medium52025只读审计原节奏与实际生成/签名入口、真实fb证据；S0报价阻断诊断high52009，两槽23:30Z。

2026-10-14T00:13:38.073193+00:00 G1⑤应用流R2两轮PARTIAL：真raw14=12head+2ACK/0FB，未证ABI UNKNOWN；根17行审版6测+3schema反例翻转/16MiB有界拒绝/无覆盖过，不生产/不transmit资格PASS。REPORT-G1-APPLICATION-STREAM-CAPTURE-R2-ACCEPT.md。
