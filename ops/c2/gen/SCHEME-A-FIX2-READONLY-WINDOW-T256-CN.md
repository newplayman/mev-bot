# T256 新机无 key 只读验证窗口方案（待fix2冻结与一级放行）

范围：95d456a18为待替代fix1，最终只认fix2完整commit、7主文件/5测试与一级新增批准s0_pipeline选择点的精确diff/SHA。本文件不构成生产启动、付费试跑或LIVE授权。T254注册表采集授权/费用与此窗口分开，不消耗旧R5账。

1. 先决条件：fix2完成；第二轮非作者agy2 high审diff+原固定driver+实际客户端对象/标签不符启动拒/付费方法只能由既有router与observer_paid_min保留原账先记后发的反例；3条非作者raw路径/SHA/字段抽核。R6假时钟必须带实际限制，保存每次physical dispatch时刻及trigger→quote耗时；10请求瞬时mock不能判可达。>6s必须UNKNOWN，不改6s/3块/30s。既有三个C样本仍缺vault/scale，只接受其哈希/身份，不当完整registry PASS。
2. 0 RPC准备：读取T254产物和生产注册表，只复制到新唯一stage；原服务、cache、offset、pending、STOP、R5、钱包均不动。对原件SHA冻结；code epoch只声明被读取块的点状身份，不能以单点冒称历史无升级。算出缺eth_getCode/header raw的唯一合同数U、需补RPC数与两次API的具体用途；无用途不发。缺registry/codehash/replay/真实仓位任一项则列UNKNOWN，不造空态/造HF<1，不开物理窗口碰运气。
3. 窗口建议：独立目录、单前台轻进程（<300MB），20min总时限，唯一run_id；最大200次免费HTTP（包含失败及重试，chain/header/code/getter等全计）、Morpho API最多2次，二者不是保证用尽。实际串行>=1.05s、显式Mozilla/5.0，沿用整机2400/h与1rps共享闸。开窗前只读核共享小时余量至少为最终driver上界，暂停状态/原账/源码/服务PID/允许路径一致；不符不启动。403或429第一次即停，不换族端点绕过、不重试；保留现场。
4. 分层实际验证：A 导入/配置/输入加载/RAW_LOCAL_ROOT/registry/replay→候选构造→S0报价carrier全链，在stage执行，公共head/header/必要getter读取真实；付费和生产observer子进程用明确stub，不读RPC key或钱包key，sign/send严格0。注入UNKNOWN拒例应拒才算该断言通过；所有synthetic/stub字段逐步标识，不能作为真实可发送证明。B 真实输入无key预飞只在缺证补齐及最终上界核明后进行；如果需付费则单列CU预算请一级批本窗口，不借T254或旧observer试跑额度。t2 sender真实只读fullpath仍由t2在本人已贴范围自行核验，c2不代启。
5. 硬输出：逐请求物理开始/间隔/耗时/安全endpoint alias/来源namespace/方法/params哈希/id/raw bytes与SHA/实际计数；B/H/S/C/N、原获取时间/单调RTT/末读年龄、<=6s/3块/30s各数值，registry与gap账真实性、预算余量；mock与真实分别计数；任一SKIP/UNKNOWN不能写总PASS。健康/无机会明确记录，不能声称可发送或盈利。
6. 收尾：stage driver实际exit、sign/send/key_read全0证据；原服务PID/offset/cache/pending与原账SHA前后对照。只有授权的共享计数/暂停更新允许变化，逐项解释；不重启、不清理、不回写生产候选。先报独审/演练结果，后由一级终审登记和用户决定运行版本。

待fix2与T254交付后，将本方案第2项的U、各方法上界和唯一命令/manifest补成具体审阅包；在此之前不发窗口RPC。原T234的200免费+2API需要一级实际释放，不视为已用或另起无限预算。
