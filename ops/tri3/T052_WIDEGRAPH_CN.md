# T052 全量条件元数据图普查（二级更正）

实际formal-inputs3023池、focus1080池；交集690，formal独有2333，focus独有390，并集3413。20byte pooladdress803，32byte V4 poolid2610；token节点572，tokenpair947，其中至少2池645pair，完全无focuspair317，恰好2池的外部pair145。这145只按池数量定义，尚未筛hook/动态费用，不叫普通可做双池。

二级独立构图并精确按边池数乘积累加：493无向代币三角，263189无向物理poolcycle组合；方向倍增986/526378是拓扑定义，不是独立收益机会。Worker仅输出500样例，样例截断与总计数是否精确分开。图的局部状态、深度、调用者可达性与实际收益均UNKNOWN。

hooks字段20byte池803缺席；V4非零hooks164、显式zero2446。fee字段缺失0不代表有效费用全认证：dynamic flag73，swap log/slot0/注册fee及hook per-call override含义要另审。native零地址是合法结算currency，不能当ERC20钱包处理。分类依赖提供元数据snapshot，不认证每池历史身份/源字段status。

历史55cashpool在并集55、focus48；三腿cash37的代币边连通性37仅能说明对应token边存在，不能说明exact物理cashpool环全覆盖或当时无池。原文“absent23因当时缺池未成闭环”撤回：T050显示cash/run4无共同块，历史原因UNKNOWN。不能从更大图推出更多可执行利润或$/h。

主独算T052_primary_graph_counts.json；9tests实际复跑通过。模型不是全链覆盖证明，研究母体只这两个snapshot。No RPC / deployment / live actions。T054将作源码过滤条件下的下一层独立图比较。
