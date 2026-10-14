[ESCALATE] T061：LAT stats 入口已实核、第三路补采已派；G1 仍 UNKNOWN。

- 用户 13:16 给出的 Mac→实盘机 ProxyCommand→节点单次 curl 已成功，只读 `/stats`，不建隧道、不改节点。
- 13:21:13Z u1：requests 15688 / rate_limited 0 / retryable_errors 0 / CU 142274 / capped=false；u2：15688 / 0 / 0 / 154869 / false。
- pub1/2/3 既有累计错误为 20/30/23，限流为13/0/23；不能要求历史计数全0。第三路闸按所有 upstream 相对新鲜开测基线的增量、回拨、capped、缺字段与统计过期判停。
- 原 JSON 只在内存解析，仅白名单数值落盘；未读、复制或输出 key。
- 根证据：`/Volumes/My Passport/Local-Migrations/codex-t2/c2liq/g1-lat-quality-r2-20261014T130636Z/root-l1stats-baseline-20261014T132113Z.json`。
- LAT R1 实际只跑194.33s，64MiB总上限退出；raw 67302843B、1421 log matches，不能称32min/三路结果。
- LAT R2 新目录 `/home/ubuntu/ohio_research/lat3s-20261014T131850Z`；根核 collector125341/starttick24486385、guard125377/starttick24486585存活，同boot42a9c274-746e-4176-95ea-ff8ef9f206e0，CSV/raw增长；计划13:50:55Z封口，尚未达≥30min。
- 原官方4030167/relay4015257仍存活，未起停它们，未新增官方 feed 连接。
- R2 collector/guard/tests SHA已根核；AST删除调用0，独立mock10PASS/exit0。只收两路滚动及原数据部分；旧第三gate错误读取不存在顶层字段，不可用于第三路放行。
- 新第三路 LAT-KEY3-STATS-SIDECAR-R1：agy flash-medium actual16595 / launcher16587 / guards16599,16600，18min至13:41:53Z；唯一新WT和spec见TASKS。新用户stats入口范围，非同parser第三轮。
- 新单只开1条第三方logs WS，原机collector按文件引用读key；Mac护栏按start/每10min/end单次SSH读stats并投递安全数值，新增任意上游rl/error或capped→仅停第三路。
- 同机独立sidecar与既有两路使用同CLOCK_MONOTONIC/boot，保留双进程读取端边界；不为强求单进程重启既有两路；实际第三路尚待启动原证，不把派单当已采集。
- M4 R1 AMD真实exit101，8编译错；len()不是decode，staticvector不是套块后报价，拒G1验收。
- M4 R2 actual4341、AMD shell2346999/start36731346仍在途；原mutation/bench exit101已见，修复后新日志未终判。源码预审仍只执行一笔decoded、raw与P5块未绑定、坏prestate可填0，尚非完整同事件套块。
- 预审反馈已写R2 WT `ROOT-R2-PREACCEPTANCE-20261014T1326Z.md`，编译通过也不自动证明全块与G1。
- 签名单段源157ece12…、lib64d2843f…本地/AMD一致；24文件前后OK；release原stdout SHA5cb0af02…、exit0、2000次签名恢复2000通过，p50=372184ns、p95=434445ns。
- CPU实际Intel Xeon E5-2686 v4 @2.30GHz，不是节点机CPU；签名子阶段不相加成G1、不推算节点结果。
- 13:24已核在跑agy3（4341/4372/16595），≤4，无下限；M4最高优先，LAT14:30Z，节点按G1最新裁决、不按无A/B早关。
- 本轮无真实签发/资金/LIVE/STOP/生产启停；仅批准的stats节点curl、客户端测量与AMD离线核证。下一验收先实际SHA/源/test/背景进程，不凭退出通过。

补充 2026-10-14T13:38:26.875197+00:00：第三路首版独立反例拒收（empty/capped baseline可放行、latest覆盖）。仅停16595模型，唯一high返修28001已起，截止13:54:48Z、guards28005/28006；第三WS尚未取得启动原证，不能声称已开测。原两路继续。LAT闲等模型4372仅自有进程TERM，采集125341/125377未动。根13:32前缀按全部log重聚合2310块，node-log−matched-relay p50=-0.629ms/p90=0.256ms/p99=2.573ms/max7.181ms，>113ms=0；仅未封口/未核canonical条件样本，不是官方最快延迟。
