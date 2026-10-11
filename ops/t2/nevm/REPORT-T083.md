[DONE] T083 — N-D medium首轮核验：原始证据有限接受，实现拒收并升high一次
UTC 2026-10-11T06:23:56.472708+00:00
- medium rc0；source a0e94637；worker工作树git status实际空。
- 本线独立逐manifest读取解压283响应，283 SHA/bytes吻合；chainId999、spotMeta503tokens/330markets、PURR bid/ask与CoreWriter -32005四raw已核。
- 实际复跑pytest：13 passed in 0.04s；raw verify exit0。合成tests不代表7日可测。
- 60工厂查询零地址仅限定前三对/已查费层，不能推全网无池；USDC decimals revert，不填零。
- FAIL：live net_bps固定UNKNOWN；persistent/top1/actor字段未接入；score不可能由真实采集翻转。
- FAIL：bootstrap可耗尽smoke，n=0；先串行全历史扫描拖延quotes；七天完成仍WINDOW_PARTIAL；watcher仅osascript无t2-notify。
- 截止未传递进重试/限流；内存保存全samples；暂不启动无有效pair的7天collector。
- 审计：ND/T2_AUDIT_T083.json；已证283raw保留，不能代替N-D目标交付。
- v2首次medium实现失败→luna high一次45min；executor85117，runner85114/watcher85115实际ps已核；截止2026-10-11T07:08:28.914506+00:00。
- 同一worker独立分支修；要求真实可测pair、net计算/证据持续性、独立actor集中度、有限调度与t2通知；<=90s前台smoke。
- NC原任务继续；本线<=2luna。第二轮后自主部分接受，不第三轮；长跑仍待本线验收启动。
