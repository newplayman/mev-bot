# Base observer 单次付费试跑新审阅包 T210（未获启动授权）

冻结controller **8f129bf1539db9fb88a37d105eab7949c3c623e30b9a385ca894e5c94d338bdf**，原8dfa批准已用尽，本包须用户本人重批。源码[observer_trial_control.py](/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/observer-native-pause-root-fix-7y8i7yx6/observer_trial_control.py)，差异[DIFF.patch](/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/observer-native-pause-root-fix-7y8i7yx6/DIFF.patch)，机器清单[manifest](OBSERVER-TRIAL-REVIEW-MANIFEST-T210.json)。未部署、未启动。

- 一级10:39准二级≤30行：实际增19/删5=24，AST只有_pause_state改。native读取endpoints.*.backoff_until/total_requests，host读原暂停/dispatch时间戳，单位分开；缺失/不可解析/非有限/非法类型一律异常，不当未暂停；native active期计数改变拒，过期后计数改变保守拒，已跟踪native行消失拒。其余函数/常量/5模块/费用/阈值不动。
- 非作者agy high87625实际3/3、0fail/0error、RUN exit0；17项缺/坏字段和缺文件拒，网络/进程禁止钩子0次，生产只读原件SHA未变。原件只有1份，3例含派生fixture；host是显式fixture。旧8dfa的14/14是基线证据，不冒称新SHA也重跑14。原输出DATA/observer-native-pause-root-independent-mix1g_r1/，root验收ROOT-ACCEPTANCE-T210.json。
- 5模块仍252113d7/source26dec2d7，目标stage与T203相同；只动observer，不动S0/S1/U26D/钱包/STOP/其它服务。用户重批后先重新只读核PID/受保护命令hash、原deployment argv、5模块/source SHA、profile/账锚、余额估算、日月及单方法剩余、cursor/gaps/pause状态；任一未知或不符不启动。
- 试跑单次：从当时链头−20起，停机/跳过区间追加UNOBSERVED_STOPPED_20261015F gap，保留全部旧文件；启动≤600s，就绪后观察600s。无自动重启/重跑；失败仅停本次身份匹配observer并保现场。
- 成本上限沿T203：max_paid_cu=20000为监视停止阈值（名义$0.006，检查间隔导致超调上界UNKNOWN，不是dispatch原子硬帽）；全局日≤1.9M CU且$0.57/月≤$10/余额估算>$2/50%与80%告警不变。H21600/G21610/B51790；追平≤3.4/平时≤1.4rps；公共head≤22且≥1s；费用发出即记、不退款。
- 模型仍621次/12420CU/$0.003726（正常600s+bootstrap/history条件模型），不包括所有启动等待/失败/重试。全日1728980CU/$0.518694及head方法帽无重启余量见T183。最后真实只读账10:24:30Z：day0CU/$0、month/total$0.002196、本地估算余额$9.997804；只是历史快照，执行前重核，提供商实时余额UNKNOWN。
- 验收原闸不放宽：真实head/响应时效、cursor推进、HB≤30s/head freshness≤6s、10min lag<150和原趋势闸、paused dispatch增量0、429率、只新增授权gap。缺样本/不可观测不记0错或PASS；当前controller public head只有blockNumber，真实块timestamp未知，不能以此认严格LIVE head-age资格。持久化计数不能扩大为整机所有路径物理发包全覆盖。
- 本次三例通过只解决native schema兼容，不证明其它真实前置全PASS。S1真实crashstate/observer新鲜输入仍未恢复，R5最后209/300余91/24封存，不启动S1 LIVE、不代t2批资金。

交一级转用户的新批准原文草稿（不代表已批准）：
> 我本人批准 Base observer 单次付费试跑，冻结 controller SHA256 8f129bf1539db9fb88a37d105eab7949c3c623e30b9a385ca894e5c94d338bdf，按 T210 审阅包：启动≤10分钟+观察10分钟，max_paid_cu=20000监视停止阈值及其非原子/超调UNKNOWN风险沿T203；日帽1.9M CU/$0.57、月$10不变。只动observer，不动S0/S1/U26D/钱包。启动前重新只读重核，任一未知或不符不启动。仅此一次；失败只停本次observer并保留现场，不自动重跑。

DATA=/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112
