[ESCALATE] T355：按一级T354放行原命令首启，因UDS路径过长本地退出

2026-10-16T04:10:37.632749+00:00。04:06:13Z按PREPARED原argv起tmux，tmux返回0仅表示会话创建，子进程2214551两秒后已不在；子退出数值UNKNOWN，不把tmux0当运行成功。日志 /home/ubuntu/ohio_research/g2-live-shadow-v3-20261016T035837Z/logs/20261016T040613Z.err 为“Error: UDS path exceeds Linux sockaddr_un limit”。
根核Signer::new在bin/g2_live_shadow.rs:773–781取 dir/uds/budget.sock；原语:189拒长度>=108。原full路径99字节可绑，nodestate路径109字节超限，错误发生第二签名上下文初始化。此前根预检仅跑help，漏检完整启动嵌套路径长度；现已补精确长度判据，不改原语/代码。
首报：9642=0/8548=0（本机ss只读，未探测8548）；headlag/events/audits/compare文件均0B，n=0，feed→newHeads p50/p90/p99、UNKNOWN样本数、nodestate batchRTT、领先量均UNKNOWN而非0；DIFF分母0为DEGENERATE，不报0%率。启动时load0.209，RSS峰UNKNOWN（子已退），无实际would/收益。宇宙仍2池且would/天不评估。
原run/合成测试key/锁/日志均原地保留，不读key、不删不覆写、不重启；共享连接账本未换，无permanent_stop。原旧00:26 run也未动。已备T356同SHA新短目录，只准备不执行，起跑前重新报一级。
证据 ops/c2/liq/t355-v3-first-live-20261016T040610Z/（原argv/原日志与safeps metadata）；0真实提交/0官方feed，尚未形成实时测量。
