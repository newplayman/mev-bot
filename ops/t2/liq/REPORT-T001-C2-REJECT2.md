[BLOCKED] C2接线第二次验收失败；按协议升级luna-high继续
冻结交付78f931c，40项定向测试，独立review抽2PASS但未通过完整验收；未合入父线、未替换Ohio旧观察程序。
独立review：gas预算预留落spent_by_day且neverdispatch/过期/STOP不释放；默认.3rps准备余量有限。R004放宽资源后可用1.5rps研究配额，不编造时序实测。
父抽audit：prediction.ts输入块时间冒充实际availability；只有signed intent而无would_dispatch也能计match；仅首尾heartbeat不证明连续六小时，存在因果/验收假阳性。
这是C2第二次具体失败（第一次empty nonce/到due后才预检签名见C2-REJECT），按协议从luna-medium升级luna-high；旧执行器已interrupt，无删除，旧运行进程/日志保持。
新luna-high执行器l1_timing_high，独立wt-liq-l1-timing-fix / liq/l1-timing-fix；父已整合78f+cef到新树，修nonce/提前签名、paper预留释放/恢复、因果strictprior/uniqueevent/dispatch/continuousheartbeat审计。
完整规格T001/C2-TIMING-HIGH-SPEC.md；独立审T001/timer-timing-review-REPORT.md；新交付须原stdout+SHA+clean+父抽后再有限只读smoke与受控新6h，当前本批RPC/SSH0。
ETA：目标30min内修复可核稿，新有效窗口预计10:00–10:15Z；C2最早16:00–16:15Z且≥3真实事件。C1约09:45Z/第四forkpending；C3阶段三离线软件继续，READY UTC UNKNOWN。
最早用户部署条件估计16:30Z以后，所有gate未齐实际仍UNKNOWN；旧9:18:58观察不冒充新版本6h。
硬线保持零真钱/不读key/不~/rh/系统/服务/feed/WS，无需用户权限解除。
