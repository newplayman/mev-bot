# Observer 单次付费试跑审阅包 T203（未授权、未部署）

- 只申请 observer；S0/S1/U26D/STOP/钱包均不动。用户本人批准后才执行，当前 observer 保持停。
- 冻结controller：8dfa25ec24dfffb18d36f112f2f6af9870658fe851b69f1dbe286ec015a9a29f；源DATA/observer-suffix-final-code-zg2vkz_7/observer_trial_control.py。
- 非作者high53818实际14/14、三raw seq878–880累计20/40/60CU、真实core告警不计CU、旧序号与重复拒、startup证据先写/stop stub一次。ROOT-ACCEPTANCE-T203在DATA/observer-final-hash-corrected-review-dalj83il；为离线窄修验收，不含生产试跑。
- 五模块/主source仍252113d7/26dec2d7，详T183/T186清单；目标stage /home/ubuntu/base/c112/staging/observer-252113d7-0rpc-20261015T072609Z，未经本次生产重新核对。
- 执行前仅只读重核实际PID与受保护PID命令hash、当前profile与ledger锚、余额估算、文件/source SHA及gap计数；任一未知/不符即阻断。既有07:28/08:31快照不冒称当前值，不读key文件内容。
- 计划单次从当时链头−20，停机与跳过区间追加显式UNOBSERVED gap，旧文件不删；启动与监视精确PID写证。无自动重试，失败仅停本次自身身份匹配的observer并保现场报一级。
- 试跑启动阶段上限600s；就绪后观察600s。公共head检查上限22（≥1s间隔），付费方法仍H/G/B，profile追平≤3.4/平时≤1.4rps。
- 全局硬帽保持日1.9M CU且$0.57、H21600/G21610/B51790、月$10（严于$17）、本地估算余额>$2、50/80%告警；发出即记/不退款。当前日/月剩余须新只读核，未知不启动。
- 单次试跑申请建议max_paid_cu=20000（名义$0.006）；现controller按startup约5s/观察样本30s检查，属监视停止阈值，不是每次dispatch原子硬帽，超调上界UNKNOWN，不声称试跑绝对花费≤$0.006。绝对全局日帽仍$0.57，新增最坏取决于当日剩余。
- 稳态600s配置模型H150/G150/B300+bootstrap1+历史20=621次/12420CU/$0.003726；这是条件模型，不覆盖未就绪600s/失败重试/超调。全日模型1728980CU/$0.518694见T183，head方法帽无重启余量，不以总余量推单方法余量。
- 验收：真实独立head/age与cursor推进；HB≤30s、head≤6s、10min lag<150并按原趋势闸、paused dispatch0、429率原闸、gap仅授权新增；样本不足按UNKNOWN/DEGENERATE而非0错PASS。LIVE另须3块/6s/30s，不因试跑放宽。
- 本包只申请参数与风险审阅，不替代用户本人付费试跑批准，不是t2资金启用指令。

DATA=/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112
