# C038-L：账本程序钉SHA、跨日自动重建、授权到10/16 23:59Z
来源一级08:35Z/INBOX末节，资金/账本/发送路径代码例外交t2-liq既有codex luna high；现在优先执行，10:30Z前交REPORT-C038-L供c2 ESCALATE。不是实盘授权，不拟给用户/不激活/不签发/不读secret/不改AGENTS/不停录制。
现C038已两轮隔离40/40+20/20、真实间隔4395s；root独立228PASS1deselected、35SHA；它不能解决跨日日账本。新candidate变化不得冒充旧SHA/旧65min同候选证明。
1. 授权钉审过的账本重建程序SHA+输入来源约束(journal+链上只读)而非每天变化的ledger内容SHA。controller每次prepare自动算到当日00Z后校验覆盖/来源/合计；动态产物SHA/through/输入摘要写证据，固定config SHA不变。不得跳过未决nonce/合计闸，不因跨日清空累计；不能把UNKNOWN账本重建成0。
2. 约束唯一batch1/rh_official/零值EOA自转账/最多20/日USD1/累计USD3保持；授权窗口起至2026-10-16T23:59:00Z，跨日不用新授权；nonce现取、报价区间2384.22925–2635.20075/<=300s/越界STOP、新旧哨兵并集、余额>=cap+gas保留。过终窗STOP。只写候选，不生成或发送授权。
3. 今日新暂存配置rehearse一次全闸+20官方；明日伪时钟单测验证当日carry自动重建、SHA/来源/总和篡改拒、累计不丢不重复、午夜边界及10/16终窗拒。本要求来自一级08:35Z：今天演练+明日时钟单测；区分原C038>=65min实测与新C038-L新增测试，不把伪时钟称真实65min。
4. 一级前置③：验拒提交/429/连接UNKNOWN只官方一次submit，无fallback/无send重试，nonce保留、不发下一笔；只允许有界只读对账。零转账金额损失0，可能已入链一笔gas按cfg gas_limit*maxFee及上界USD计算，整个信封日1/累计3；mock记录发送调用证明，禁止为实测发任何字节。
5. 前置④：当前_recover每250ms轮询可能4/s还含block/head/nonce；查实际dRPC调用量并代码约束本项读取预算，不能只文案承诺限速。二级已查官方https://drpc.org/docs/howitworks/ratelimiting：公共通常120000CU/min/IP，高负荷可降50400CU/min/IP，网络可定制；最低每call10CU，batch<=3，timeout2s，非固定RH承诺。建议公共canonical只读串行<=1call/s(无突发)、<=60/min、单batch<=1800读取，429/403/挑战即fail-closed、不绕IP/换供应商/付费/不断重连，重试计入预算；同机IP其他调用量若未知如实记UNKNOWN。范围内实现并测试token/refill/429/超额STOP，不改服务。若做不到10:30Z交实际partial阻塞，不虚称完成。
6. ①已公开证：T028Alchemy/bearer_file canonical只读nonce/receipt/block/head/estimateGas及balance，send只routes字段；v5drpc/none canonical不是逐字段相同，源证明见C038-CONFIG-PARITY.md。②按一级实测关闭(rh_official发0x00 HTTP200 typed transaction too short到解码层、chainId0x1237)，来源一级，不伪称你/c2发过；保留真实小额发送仍未实证。
更新controller/runner/generator/manifest及全套pin、代码同源stageSHA、docs TTL/C038报告；代码仍等一级审不代其他人提交。把所有改动具体路径、实际回归命令/退出码/闸表/完整SHA放REPORT-C038-L，重建程序source pin缺项会阻塞，先解决代码和可核结果再交审。临时构建/证据外置；只读RPC不碰~/rh/密钥/钱包内容，不生产启动/停机。
