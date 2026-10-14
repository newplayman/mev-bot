[ESCALATE] T062：LAT 终表为已证部分；官方最快参考 UNKNOWN；M4/G1 未通过。

| 同机接收差（正值=左侧更晚） | n（块） | p50 ms | p90 ms | p99 ms | max ms | >113 ms | >226 ms |
|---|---:|---:|---:|---:|---:|---:|---:|
| node-log − 节点 relay | 6619 | -0.659 | 0.180 | 2.383 | 9.465 | 0 | 0 |
| Alchemy第三方 − relay，共享日志事件每块一笔 | 2359 | 24.781 | 59.756 | 168.388 | 364.395 | 57/2359（2.416%） | 13/2359（0.551%） |
| Alchemy第三方 − node-log，同一共享事件 | 2359 | 25.319 | 60.383 | 170.276 | 366.421 | 58/2359（2.459%） | 14/2359（0.593%） |
| relay − 官方直连，处理滞后<5ms | 0 | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN |
| node − 官方最快 | 0 | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN |

- 线性分位数；第三方仅4个V3池+指定V4池共同覆盖，按 blockHash/txHash/logIndex 匹配、每块取最早node共同事件。正负尾部保留，不加两组分位数，不外推全市场/网络纯RTT。
- 前两路实际1923.27s、7段/454983769B、14302日志/6619块、drop0、eviction230645、unsupported107。32分钟达标；eviction/未支持与kernel WS缓存盲区单列，非完整无积压证明。
- 三方有效匹配4722日志：早R1 2797、R2 1925；共有2359块。一次重启第三2018日志，与已结束的两路collector无新重叠，不混进延迟n；原官方/relay生产录制一直保留。
- node−relay仅测节点执行路径相对自产转发流，不说明节点相对官方最快；共享WS blockhash已比对，独立receipt canonical复核未做，状态为观测部分接受。
- 官方 actual runtime4030167/start22446922；4015179为已退出旧launcher。真实目录rh-official-record-fix-20261014T073859Z/official；runtime4a7f70f0/recorder920b1808匹配旧源。
- 官方匹配唯一tx5038，处理滞后=(parse_done−recv)/1e6，min27.017744/p50 114.7747695/p90 370.7402576/p99 1332.42998784/max2708.628435ms；合格<5ms为0/5038。仅这些已匹配段不能作无积压官方参考，其他未匹配段UNKNOWN，不作全窗不存在合格段的外推。
- 原始样本官方−relay=150.328635s，支持该笔积压；不据此独断server/network/consumer根因。官方脚本根复跑7PASS；两CSV远端SHA c8128694…/cc782850…吻合；报告称本地CSV备份但实际仅summary/manifest，已以远端原件为准。
- 节点/第三方表根重算读7761307B；原件SHA+共享事件CSV在prod `/home/ubuntu/ohio_research/lat-final-root-20261014T142207Z/`，Mac摘要在外置 `codex-t2/c2liq/lat-final-root-20261014T142207Z/root-final-recompute.json`。
- 原第三R2实际先14:03:30触8MiB数据上限退出；pub1 retryable20→21是14:04收尾统计警报，不是实际退出首因。
- 一次重启授权来源必须写“一级14:08裁，沿用户13:10Z key3限量跑”，非用户新批准；helper旧首通知误标已发更正并存authorization-source-correction.json。
- root直接接管原有已测collector的小参数修订与有限守护：新PID179098/start24801950，单连接14:11:29–14:16:02；350s运行闸、保守2MiB上限先触，实得2018日志/2032084 payloadB，u1/u2首尾闸PASS，pub只记录，0重试。
- 先前两连接6m27.51+17m7.21=1414.73s；加新273.11s累计约1687.84s（28m7.84s）<1800，已结束，不再重启。4030167及relay4015257/start22355442末次仍存活，无新官方feed，无改两路录制。
- 新首尾stats/源码f3096f6a…/launch/远端manifest与root guard55678收尾原件见 `codex-t2/c2liq/lat-key3-authorized-restart-20261014T141111Z/`；全部key仅原机进程内文件引用，无复制/输出。
- CU实耗=UNKNOWN：sidecar derived_cu=20只累计订阅、未累计delivered bytes，不能拿20当真实CU；ws_request_count=3含连接动作，主动订阅实际2/连接。L1代理CU只代表L1代理计数，不等于第三WS计费。
- M4 CORE R2 7c5efacd实际AMD build/bench exit0、4变异PASS、前后源manifest94c5fbfb…同；CPU E5-2686v4（非节点CPU）。但2000次tx_success=0/tx_revert=0/ArbSys=0/真实后态可用0，全部INPUT_MISSING；所谓.6544ms是失败路径，不能称完整套块/报价或G1≤5ms。
- 源码仍只inspect一个decoded tx，raw来自26060062、P5预状态81347327/328，差55287265块；向量池0x1/0x2不是真实池。只保留组件构建/测试，不认“全warmup/真实后态联动/黄金分割查找”判词；原CORE两轮冻结，缺原输入时不第三轮同spec。
- 新canonical witness R1采到六raw人口（2/4tx、4标准签名、2个0x64未支持），保留原件；root独立反例：fields_match=false仍ADMITTED_READY、trace txHash/order未核、resp.read无界，拒consumer准入。唯一high R2 59585于14:27 grpc2/HTTP500传输失败，未修成；旧修复未成；一级14:40同块200块新口径取代，见T063，不续旧混块基准。
- 签名单段此前root2000次recover通过/p50 .372184ms只作组件证据，不与失败core分位数相加。G1仍UNKNOWN，节点去留仍按最新G1裁决；无资金/签发/LIVE/STOP/节点服务变更。
- 独立核证汇总：`codex-t2/c2liq/lat-official-relay-join-20261014T134404Z/root-official-remote-recompute-20261014T1402Z.json`、`g1-lat-quality-r2-20261014T130636Z/root-core-final-20261014T1425Z.json`及上述终表/护栏目录。

交付墙钟 UTC：2026-10-14T14:32:39.813164+00:00。
