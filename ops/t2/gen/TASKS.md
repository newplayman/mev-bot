# TASKS（t2-gen）

| ID | 内容 | 执行器 | 理由/升级证据 | 分支 | 状态 |
|---|---|---|---|---|---|
| G-001 | MODT 实例/机制核实与只读监视器；验收后后台启动 | codex gpt-6-luna high | agy两次未达要求：40分钟交付不全、第二次Remote end closed明确错误；G001/ATTEMPT1_CN.md及ATTEMPT2_CN.md；按完整协议强制high | gen/g001-modt | Luna接续；已有源码及raw可复用；10:14Z；优先监视器/实时样本/测试/SHA |
| G-002 | RH 7日非swap净流入及机制 | agy gemini-3.8-flash-medium | 第一次bbdeeba1抽查未通过：选最大USDG收款者称净利/固定ETH价/样本榜补位；同级修正 | gen/g002-money-fix | G002/FIX_SPEC.md及agy-fix1.log；10:13Z；检查多地址资金/未知负债/实际排名 |
| G-003 | 有偿公开函数及股票开盘价差 | agy gemini-3.8-flash-medium | 初稿退回后同级修正7ac355e0，通过2项实际抽测；判定证据不足 | gen/g003-bounty-fix | 完成并合入；REPORT-G003.md；3函数/1feed，非穷尽；原始及抽测输出gen/g003/fix1 |
| G-004 | 全API链长期不健康仓位 | agy gemini-3.8-flash-medium | 同级8df5094a修正，2项抽测实际通过；二级文档修正3611da7c，结论证据不足 | gen/g004-unhealthy-fix | 完成合入；REPORT-G004.md；13/14链文件快照，连续HF/多场所退出UNKNOWN |
| G-005 | RH30日新池错误定价 | agy gemini-3.8-flash-medium | 第一次b18ce688抽查未通过：3窗口/Census当30日证伪、初始化零流动性当无机会、断言全局0套利；同级修正 | gen/g005-newpools-fix | G005/FIX_SPEC.md及agy-fix1.log；10:28Z；允许Pocket1rps保守预算，补创建与首注资同块/覆盖 |
| R-G02 | RH公共HTTP共享池与能力验证 | codex gpt-6-luna high | agy两次：c53367ee验收失败、修正Remote end closed明确错误；RG02/REVIEW1_CN.md及ATTEMPT2_CN.md；按完整协议high | gen/rg02-rpc-pool-fix | Luna接续未提交部分修正；10:32Z；优先10:50Z一小时窗口内安全可用配置 |
| G-006 | ETH三MODT偏离加急核实/新增清算/挑战流程 | codex gpt-6-luna medium | 用户明文加急指定；e9e94bc3真实RPC/源码/历史及SHA抽查完成 | gen/g006-modt-eth | 完成合入；REPORT-G006.md；10:34Z前交付；伪影指阈值误读，非价格假数据 |

更新10:50Z：G006 followup56dede8f已合入47f92f26并R-G03收尾；R-G02 f5871ad0技术合入d1d616e3，禁删事故ESCALATE。G002两次agy失败后Luna medium接续发生禁删，停止代码变更，仅新增只读结论；G005第二交付bf57502c内部数字矛盾，Luna medium仅只读审计/新报告。G001落实R-G03按实例70%阈值，补RH/Monad覆盖边界。
