# T144 真实输入恢复：二级纠正稿（不是部署指令）

冻结 56d57dd9 / sender b158e9f0；新机唯一 stage 实际构造 exit=2，缺 /home/ubuntu/base/c112-s1/morpho_crash_state.json。0 RPC/key/sign/send，尚非完整 dry-run。

1. crashstate 只能来自真实观测的 canonical Liquidate 事件和明确覆盖区间；保留既有 STOP/P7 锁/熔断与历史账，不把缺文件变为 paused=false，不把测试夹具、空列表或把 last_scanned_block 写成 head 当真实空窗证据。先核官方事件 ABI、生产 schema 与既有状态，再只写新 shadow 路径；覆盖不明仍 UNKNOWN。不能据当前报告的硬编码 topic 开请求。
2. LIVE 新鲜阈值不变：健康块 H 与执行头 N 为 0<N-H<=3，N==H 拒；独立 observer 的真实 cursor C 须 0<=N-C<=3；execution/header 状态年龄<=6s、producer heartbeat 年龄<=30s；gap 必须真实记账，不要求已明确标缺口的区间伪回填。3/6/30 不是重试次数/恢复周期/30s head 容忍。
3. HB/gap 的准确生产路径目前本方案未证明，必须从现有配置与 producer 原始路径映射，不采用猜测 runtime/heartbeat.json、out/gaps.jsonl。新机209868停止，U26D最后实核599177落后，不能当新鲜来源；恢复服务须另经一级明确批准。没有因为跨 UTC 日而自动取得重启授权。
4. head 57.8s 的已知事实是100s内仅3次head读取、cursor推进51块；同步阻塞的必要因果尚 UNKNOWN。现有 head-cadence 设计先作源代码对应、真实 producer 离线反例及全成本核算，一级审后再决定生产试跑。不得用30s head闸放宽 LIVE 的6s事实年龄。
5. 付费闸日1.9M CU且$0.57、月$17，同时受本次预存$10和余额<$2停止约束，50%/80%告警保留。总恢复/稳态成本 UNKNOWN 未补全前不部署；禁key2，密钥仅路径引用。
6. 现有只读 dry-run <=24 RPC 已获一级批准，不重复申请读权限；最后记录 R5=209/300余91，当前未再花。真实输入补齐与调用上界核完后，同 SHA 新机无 key 全路径 dry-run，计原账，任何未知/超闸即拒。独立复核/golden/新机dry/一级终审四验未全 PASS；签名发送只能由用户本人在 t2-c112 的有效授权决定，一级不能替代用户。
