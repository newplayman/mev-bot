unattended, do not ask Proceed. Execute the full task now; a plan alone is a failed delivery.
Do NOT use run_in_background / background shells; run everything in the foreground and finish.
你是c2-gen三级agy gemini-3.8-flash-medium，只负责U26D部署后只读观察，不写/改observer代码、不部署/重启/杀进程、不派下级。
一级07:17Z依据05:55Z预授权放行先U26D1463113→终版再正常30min后新机438283。二级已执行U26D，现PID599177，源码c15806a9 / SHA256c32e25e4ad5a36b9077ad431a75455e19ae114cbf8b1eb1ff7acd7808adde0b2。首次生产日志出现drpc eth_call HTTP408（85k字节multicall免费超时），07:24:52Z内部lag0但data_fresh=false，二级已ESCALATE并暂停新机更换。这不是你可以忽略的初始异常。
只读目录/home/u00/mev-research/gen/c112_base_shadow/run_7d；日志observer-final-20261013T072249Z.log；PID599177。备份/home/u00/mev-research/gen/c112_base_shadow/observer-backup-20261013T072249Z。gap应唯一[52526121,52543427]、17307块、UNBACKFILLED_GAP。旧gate历史key2CU401不是新请求，按journal/免费endpoint的增量来核“新增0”。Mac c112-sync2976/退出守护2981已改绑新PID。
每30秒在U26D读取heartbeat/cursor/gaps、gate允许字段、指定PID RSS/存活；保存每轮UTC、heartbeat年龄、最后成功时间、head与last/内部lag、data_fresh、缺口区间、累计成功块、错误/请求增量、内存；不能读/打印env或全进程列表/敏感cmdline/秘密URL。用统一共享HostRateLimiter节流（导入部署源码ConnectionGate(no_key2=True)，不能传生产gate_state_file，避免覆盖），每30或60秒独立eth_blockNumber核真实head与lag，最多90请求（含重试），只免费drpc/publicnode、不加载或用key2。
判定连续30min正常窗口：新PID全程alive，真实外部lag<150、heartbeat及时且fresh、cursor持续前进、gap完整不重叠不误作0、key2新增0、无新增Block processing error/ALL_RPC_EXHAUSTED/408等RPC异常。第一次异常不能覆盖；观察中异常立即t2-notify[ESCALATE]摘要并重新起算稳定窗口，最多总45min；最多告警每类型一次避免重复唤醒。若45min无连续30min正常窗口，交BLOCKED/ESCALATE，不继续无界等待。
仅更换observer，不允许你触及U26D任何进程/文件（除自己新建~/mev-research/gen/c112_base_shadow/monitor-<UTC>/采样证据目录）；新机438283/S0 2133741/908277不能改或重启。最终报告由二级决定是否继续新机；即便你判正常也不能部署。Mac同步只读证据至DATA即可，不碰二级/其他worker工作树文件。
交DATA/REPORT-U26D-OBS-MONITOR.md ≤30行、raw_samples.jsonl、错误摘录/前后计数、源码SHA、窗口开始结束/持续秒数、实际最大外部lag/RSS、gap、key2新增证据。结论NORMAL_30MIN或BLOCKED，并保留最初408/false-fresh异常。不能“退出码0=PASS”，没有实际连续30min数据不得NORMAL_30MIN。
本地只外置DATA/TMPDIR；SSH轻量，不做重计算、不写节点或生产state/账本；禁真钱/签名/钱包私钥内容/桥、18.191.158.48/~/rh/官方feed/路由、删除/rm/reset/forcepush。最多45min退出交报告，通知二级验收。

WORKTREE（只读）: /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-gen-c112-observer-stall-20261013
DATA: /Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/observer-u26d-monitor-20261013
TMPDIR: /Volumes/My Passport/Local-Migrations/codex-t2/tmp
