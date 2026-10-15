[ESCALATE] T217 — 单次付费 observer 试跑已自动STOP并收尾；心跳新鲜度未过，未重跑

- 用户14:02:48本人批准仅限controller 0953b7b733b96eea46cb4145343519dbd4d267a2b43f1025747723dee62c9479/T216。14:03初核仅小时余量不足，未apply；自然释放后14:07:02新26/26、余116，14:08:46入口再核余150≥44，唯一apply exit0。未绕闸、不动S0。
- 新observer PID1501101、monitor1501102；controller与5模块最终SHA均等冻结值。14:08:47.818启动，315.291724s内ready=true（≤600）；14:14:03进入观察。14:15:33.260 watch90.005392s/3样本触发heartbeat_not_fresh，控制器写证后SIGTERM exact own PID；14:15:34.136日志确认停，14:15:41二进程均gone。**90s是观察窗，真实observer运行约406s**，未满600s，不算PASS。
- 三样本真实head52642149/164/178，lag38→34→32，slope−6.07155块/min（仅3点，不外推10min）。HB年龄0.161/20.158/3.704s；paused dispatch累计0。第4次检查因HB拒，无第4真实head，不把停机后新HB当失败瞬间证据。严格块timestamp新鲜度UNKNOWN，不能据此开LIVE。
- 最终seq880→1109/229付费attempts与229物理metrics对平：head37+call182+logs10；429=0/229、408=0/229。20CU/次，共4580CU/$0.001374；本轮20000阈值余15420。最终账SHA1ba808fc44b10f1074ecded61c03d026e214e837a8752b214d6b6433bd012852，冻结_check_paid_ledger_budget真账严格通过。watch-final当刻metric228/ledger229为最后在途请求，停稳后229/229已齐，不掩盖该差。
- 公共head意图共4（apply1+watch3）≤22，未为root快照增加RPC。当天4580CU/$0.001374，日余1895420CU/$0.568626；原月$0.002196+本轮=$0.003570，本地预存余额估算$9.996430（提供商实时余额UNKNOWN）。日1.9M/$0.57、月$10、余额$2、50/80%告警均未触发，未重置任何账。
- resync目标52641970，最终cursor52642151（+181），旧cursor52599934跳过区间[52599934,52641970)共42036块，唯一新增UNOBSERVED_STOPPED_20261015F；gap8→9，旧字节前缀保留且suffix逐字等授权一条。未回滚/删除gap，原件归档保留。
- S0 3696337/908277最终存活、命令hash同；S1 Mac pane31942与U26D599177于14:17只读重核身份同。未动S0/S1/U26D/钱包/密钥/R5。批准已用尽，无第二apply/无自动重跑。
- 一级14:17续令已落实：T218只读离线诊断agy medium63283/守护63282，至14:23:49Z，0RPC、不修生产/5模块，判定HB写入节奏vs读错路径/时钟vs卡顿，再给最小修法；新试跑须按T216演练+独审+新包用户重批。

原件DATA/observer-t216-authorized-once-q8bqaj2a：READONLY-PRECHECK-FRESH-EXEC.json、APPLY-EXEC.json、TRIAL-SNAPSHOT-01..08-EXEC.json、FINAL-READONLY-AUDIT-EXEC.json、DIAG-READONLY-CAPTURE-EXEC.json、ROOT-ACCEPTANCE-T217.json、S1-MAC-CLOSEOUT.json、U26D-CLOSEOUT-EXEC.json。
DATA=/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112
