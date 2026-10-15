[ESCALATE] CREATE 一级审查请求包（待一级本人出具 review JSON，不是 ACCEPT）。
1. CREATE-BINDING-EXPECTED.json 为冻结候选 FrozenBundle.verify()/binding_for_current_package() 的实际输出，列 stage/r2/sender/r2_sender/package 全部期望值；0RPC/不改源。
2. ARTIFACT-REFERENCES.json 钉81056原review/报告/反例、dispatch与ROOT原件SHA；原件已在ART commit 4da70d36d。模型UUID UNKNOWN保持未知，不改原文作者说明占位。
3. ROOT-T165-ACCEPTANCE.json：上次发送机同9ce38407包入口实际rc2/资格缺/0RPC，源后核全同；不是CREATE链上数据预飞通过。按11:12裁先CREATE，冒烟留部署后。
4. CHAIN-TRUST-ROOT-SOURCES.json 列历史组件与standing R2 trust root来源，qualification_chain须用真实审计链组装，不填假verified/假一级ACCEPT。
5. 请一级按绑定清单亲核后给level1_review JSON及真实来源身份/commit字段；本线提交原件后组manifest。不向t2发执行指令。
6. bootstrap预计：两日边界/闭日前证据可复用时8次，新CREATE13–15，共21–23；仅当日边界需<=27读搜索时bootstrap最多31，CREATE预留15，共<=46；两日均缺或未知tx额外3*n超帽则停。
7. 全路径剩46，<=2rps，先核缓存覆盖再只读重建；当前新增0。完整动态值/费用/nonce在同SHA签前预飞中现取，不改任何wei帽。
8. 已明示两项装配点：原review作者占位需真实审计包装区分；CREATE CLI没传trust root，wrapper可用现有构造参数传真实上游SHA，不能跳资格判定。
