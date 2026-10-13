[DONE] 接新一级B.4/B.5及19:49Z用户批准，完成G1初检/G2独立只读排队/G3范围/RPC双轨方案；未改冒烟manifest或生产。

> 后续19:54Z R5最高优先裁决覆盖以下19:54快照：G2守护5743已精准TERM暂停，native medium77558退出拒收，R4已BLOCKED无签发；R5派发与实际PID见T037。此报告交付的是G1/G2/G3/RPC方案，不是LIVE资格。

- 已读INBOX19:43Z与PROTOCOL19:49Z末节：取消平静日≥3前置；G1截止10/16、G2截止10/15 06Z、G3截止10/18；P7保持用户无名义cap。
- G1五项初表见G1-ENGINEERING-QUALIFICATION-CN.md：真实冒烟待t2结果；k=1旧回放真实flashblock锚缺失；三条停机历史fork证据PASS；HF<1全量UNKNOWN；现生产c158 getLogs不能证明flashblock transmit。health_tick代码按head_lag告警已核，当前运行效果未核。不能发LIVE资格PASS。
- P3 raw和摘要完整SHA均a7a452ad042123e58f26497e10c7b8717e51d6052662742a2f2d2944af3ec44a，载荷相同、三停机new_signature_or_tx=false、源码SHA53123de8仍一致；逐文件初核证DATA/g1-qualification-20261014/initial-evidence.json。
- G2隔离WT基准43c7568b已创建，agy medium默认独立复核，未写合约；逐项file:line，不准代理白名单冲突偷改。两旧槽仍占用，原生空槽派发+退出守护PID5743，最多等20:30Z，worker目标21Z；启动后DATA/g2-contract-review-20261014/worker.pid/started.utc才是worker实PID，当前不冒称已启动。
- S0 408 R2 high71514 Remote end closed/grpc2无REPORT/完整tests，首次非质量断线不算第二质量失败；partial已冻结，网络重试1 high95152/guard95543至20:10Z。原native wait medium77558/guard78692至20Z继续；均未验PASS/未部署。
- 新参数已经批准，不再标“等用户批”；只在S1冒烟收口后交t2-c112/codex实现，当前15文件manifest冻结、原预算198/250余52不动。一级报告用户已贴冒烟授权，二级等真实receipt/费用/nonce/余额/收尾证据，不由二级签发或开批。
- 65min条件已被内容型验证取代：独立复核ACCEPT+真实录制golden fixture回放+至少1笔真实最小交易；SHA绑定保留。历史两次8031s只读证据仍存，不当真实交易。
- BASE-RPC-DUAL-TRACK-PLAN-CN.md已给免费优先/错误或HF<1.03触发有限付费、提供商硬cap与本地月账、UNKNOWN停付费、官方WS节点流限制；未开户/付款/设置限额/用key2/启用付费。开户由用户；提供商控制台上限尚未实证，不宣可接入。
- G3四表范围完成，各≤1天/有样本才开发；在当前S0与G2后续调度，不追加无预算大RPC。最新HANDOFF_20261013T1954Z.md替代旧≥3/65min/等待参数批与worker状态，下一T037。
