# Base observer 单次付费试跑新审阅包 T213（待用户本人重新批准）

冻结 controller **d1539e4c79d02230bf069cb5c43e232b901a8172f1884f0888c4a1512c5bdb79**，run_id `observer-bundlepath-20261015T1104Z-r1`。T210 单次批准已经用尽；本包没有启动真实 observer。新源码 [observer-fullpath-target-once-ipmx95ee/observer_trial_control.py](</Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/observer-fullpath-target-once-ipmx95ee/observer_trial_control.py>)，机器清单 [manifest](OBSERVER-TRIAL-REVIEW-MANIFEST-T213.json)。

- 对 8f129bf1 基线仅两行差异：`stage_bundle(bundle,module_dir)` 改为 `stage_bundle(args.bundle,module_dir)`；RUN_ID 常量改为新唯一名称。其余函数/阈值/五冻结模块不动，旧失败目录全部保留。原差异 DATA/observer-bundle-path-fullpath-code-u8oqd_fn/DIFF.patch。
- **真机隔离全路径演练已通过**：2026-10-15T12:49:11Z，在 ubuntu@18.188.1.151 的全新 staging，用同 SHA 调用真实 main preflight/apply，均 exit0；validate_bundle 5文件、stage_bundle、gap追加、cursor推进、两个真实stub进程启动/退出都有原始逐步日志。15个journal事件源SHA全一致。stub1434576/1434577均exit0且/proc已不存在，实际observer匹配0。
- 演练专用路径根 `/home/ubuntu/base/c112/staging/observer-bundlepath-0rpc-20261015T1252Z-ipmx95ee/exercise-actual`；路径中的1252仅名称，实际执行UTC以上述journal为准。所有可变路径都映射到fixture；synthetic approval/token仅测试/内存，head模拟1次。父进程网络入口硬拒、两个子进程仅运行不联网stub，真实公共RPC0/付费RPC0，新增0CU/$0。不能把演练中TRIAL_STARTED日志解释为真实observer启动。
- fixture cursor52599934→52600114（+180），fixture gap新增1；生产 cursor文件SHA58b7df65…、gap文件SHA c4f87ef6…及ledger SHA bf2c94a8…前后完全一致，真实ledger seq880→880。S0 PID3696337/908277存活及命令hash逐一不变；未动S1/U26D/钱包/STOP。三份生产文件原始捕获、两PID及stub退出证据可独立复核。
- 非作者 agy high 第1轮93938完成14检查/5样本却缺书面REVIEW，仅部分接受；第2/最后轮97365实际exit0，固定14/14、0失败、5raw样本，书面ACCEPT已交。root逐项对数字，剔除报告“8项”无定义口径/“解压”措辞等；实际为14检查/文件复制，未据文字扩大验收范围。未重跑真机演练、未改业务码。
- 演练全原件 DATA/observer-fullpath-target-once-ipmx95ee/{REAL-EXERCISE-EXEC.json,REMOTE-STAGE-EXEC.json,remote-raw/exercise-actual/exercise.jsonl,remote-raw/exercise-actual/production-before.json,remote-raw/exercise-actual/production-after.json,POST-STUB-PROCESS-CHECK.json,ROOT-ACCEPTANCE-T213.json}。独审 DATA/observer-bundlepath-independent-r2-5psr3k94/{REVIEW.md,CHECKS.json,SAMPLES.json}，supervisor原始exit与stdout在DATA/observer-bundlepath-independent-r2-guard-hai5qifc/。作者脚本原件保留；root演练副本只补READY握手/未知快照拒绝，HARNESS-DIFF.patch留证。
- **新批准后仍先重新只读重核**：PID/受保护身份hash、原deployment argv、5模块sourceSHA、profile/ledger锚/余额本地估算、日月/方法帽剩余、cursor/gaps/native与host pause状态，以及生产RUNROOT/MODULES/PENDING唯一目录未占用；任一未知或不符不启动。当前演练fixture审批/保护输入不是未来生产审批/保护输入，不得原样复用。
- 真试跑只允许observer，按当时链头−20起，停机跳过区间追加UNOBSERVED_STOPPED_20261015F gap，保全部旧文件；启动≤600s，就绪后观察600s。无自动重跑，失败仅停本次身份匹配observer并保现场。S0/S1/U26D/钱包均不动。
- 费用/风险沿T203/T210不变：max_paid_cu=20000为**监视停止阈值**（名义$0.006；检查间隔导致超调上界UNKNOWN，非dispatch原子硬帽）；全局日≤1.9M CU且$0.57、月≤$10、余额估算>$2、50%/80%告警；H21600/G21610/B51790、追平≤3.4/平时≤1.4rps、公共head≤22且≥1s，发出即记永不退款。621次/12420CU/$0.003726仅条件模型，不是全部启动/失败/重试上界；全日1728980CU/$0.518694及head帽无重启余量仍保留。最新只读原账12:49Z SHA不变/当日0CU、月/累计$0.002196、本地估算余额$9.997804；提供商实时余额UNKNOWN，真启动前再次重核。
- 真试跑验收原闸不放宽：cursor推进/HB≤30s/head新鲜≤6s/完整10min lag<150及原趋势/paused dispatch0/429率/仅授权gap。样本缺失或不可观测不记0错/PASS。监视器目前public blockNumber没有真实块timestamp，严格LIVE head-age资格仍UNKNOWN；持久化计数也不代表整机发包全覆盖。**本次monitor也是stub，未证明实际startup或600s watch通过，不构成S1 LIVE资格。** R5最后209/300余91及24封存不动。

交一级终审后再转用户的新批准原文草稿（不代表已批准）：

> 我本人批准 Base observer 单次付费试跑，冻结 controller SHA256 d1539e4c79d02230bf069cb5c43e232b901a8172f1884f0888c4a1512c5bdb79，按 T213 审阅包：启动≤10分钟+观察10分钟，max_paid_cu=20000监视停止阈值及其非原子/超调UNKNOWN风险沿T203；日帽1.9M CU/$0.57、月$10不变。只动observer，不动S0/S1/U26D/钱包。启动前重新只读重核，任一未知或不符不启动。仅此一次；失败只停本次observer并保留现场，不自动重跑。

DATA=/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112
