# TASKS（t2-gen）

| ID | 内容 | 执行器 | 理由/升级证据 | 分支 | 状态 |
|---|---|---|---|---|---|
| G-001 | MODT 实例/机制核实与只读监视器；验收后后台启动 | agy gemini-3.8-flash-medium | 第一次40分钟已有部分原始取数，仍缺监视器/报告/测试/提交；证据G001/ATTEMPT1_CN.md及日志；初始后台入口空日志不计失败 | gen/g001-modt | 同级第二次进行中；SPEC=G001/SPEC.md；日志=G001/agy-attempt2.log；09:46Z 起；09:58Z已发现源码，待完整验收 |
| G-002 | RH 7日非swap净流入及机制 | agy gemini-3.8-flash-medium | 最新R-G01要求并行；有边界数据研究，首选agy | gen/g002-money | 进行中；G002/SPEC.md；G002/agy-attempt1.log；09:50Z；检查现金桥/覆盖/真实样例 |
| G-003 | 有偿公开函数及股票开盘价差 | agy gemini-3.8-flash-medium | 第一次2e4c121a抽查未通过：有限样本写全链不存在/证伪，测试断言硬编码结论；同级修正 | gen/g003-bounty-fix | G003/FIX_SPEC.md及agy-fix1.log；10:10Z起；补证据边界/全地址/有效测试 |
| G-004 | 全API链长期不健康仓位 | agy gemini-3.8-flash-medium | 最新R-G01要求并行；快照复用与机制核实，首选agy | gen/g004-unhealthy | 进行中；G004/SPEC.md；G004/agy-attempt1.log；09:50Z；检查持续时长/退出成本 |
| G-005 | RH30日新池错误定价 | agy gemini-3.8-flash-medium | 最新R-G01要求并行；事件与现金流研究，首选agy | gen/g005-newpools | 进行中；G005/SPEC.md；G005/agy-attempt1.log；09:50Z；检查同历史区块参考与已成交收益 |
| R-G02 | RH公共HTTP共享池与能力验证 | agy gemini-3.8-flash-medium | 第一次c53367ee未通过抽查：限速失败降级/冷却绕过/证据范围夸大，见RG02/REVIEW1_CN.md；同级修正一次 | gen/rg02-rpc-pool-fix | 修正进行中；RG02/FIX_SPEC.md；RG02/agy-fix1.log；10:09Z；独立wt-gen-rg02-fix；验收前不采用 |
