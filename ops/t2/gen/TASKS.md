# TASKS（t2-gen）

| ID | 内容 | 执行器 | 理由/升级证据 | 分支 | 状态 |
|---|---|---|---|---|---|
| G-001 | MODT 实例/机制核实与只读监视器；验收后后台启动 | codex gpt-6-luna high | agy两次未达要求：40分钟交付不全、第二次Remote end closed明确错误；G001/ATTEMPT1_CN.md及ATTEMPT2_CN.md；按完整协议强制high | gen/g001-modt | Luna接续；已有源码及raw可复用；10:14Z；优先监视器/实时样本/测试/SHA |
| G-002 | RH 7日非swap净流入及机制 | agy gemini-3.8-flash-medium | 第一次bbdeeba1抽查未通过：选最大USDG收款者称净利/固定ETH价/样本榜补位；同级修正 | gen/g002-money-fix | G002/FIX_SPEC.md及agy-fix1.log；10:13Z；检查多地址资金/未知负债/实际排名 |
| G-003 | 有偿公开函数及股票开盘价差 | agy gemini-3.8-flash-medium | 初稿退回后同级修正7ac355e0，通过2项实际抽测；判定证据不足 | gen/g003-bounty-fix | 完成并合入；REPORT-G003.md；3函数/1feed，非穷尽；原始及抽测输出gen/g003/fix1 |
| G-004 | 全API链长期不健康仓位 | agy gemini-3.8-flash-medium | 第一次0f1c87eb抽查未通过：createdAt当不健康时长/单工厂无池推全链零深度/费用假设及结论矛盾；同级修正 | gen/g004-unhealthy-fix | G004/FIX_SPEC.md及agy-fix1.log；10:13Z；检查历史HF/归因边界/实际退出证据 |
| G-005 | RH30日新池错误定价 | agy gemini-3.8-flash-medium | 最新R-G01要求并行；事件与现金流研究，首选agy | gen/g005-newpools | 进行中；G005/SPEC.md；G005/agy-attempt1.log；09:50Z；检查同历史区块参考与已成交收益 |
| R-G02 | RH公共HTTP共享池与能力验证 | agy gemini-3.8-flash-medium | 第一次c53367ee未通过抽查：限速失败降级/冷却绕过/证据范围夸大，见RG02/REVIEW1_CN.md；同级修正一次 | gen/rg02-rpc-pool-fix | 修正进行中；RG02/FIX_SPEC.md；RG02/agy-fix1.log；10:09Z；独立wt-gen-rg02-fix；验收前不采用 |
