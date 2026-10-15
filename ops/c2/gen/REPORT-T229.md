[ESCALATE] T229：t2 T228 d2b8d96f3离线事实核齐，非作者high尚缺；MCP连续429须一级定复核路径。

- commit d2b8d96f3344830e07721962cd1603f4a4e2c325；仅fresh_gate+两测试3文件，sender.py仍f6cd2af0字节同。fresh_gate aacd6698a62d240baa447f417a3b84902e266e93824c48e06ecbd56636a5f41b。
- root只做小型纯函数核实：T225原始fixture SHA e9ade7d1不变，五个异常输入全部变FreshnessError拒；结构基线仍接受。五事件signature keccak5/5匹配，借款/撤抵押topic2，其余topic3；安全扫描source与两测试无自动删除调用，mkdtemp留存。
- 作者原输出8/8 SchemeC、3/3受影响回归对上文件SHA；112项全test_sender有1fail/1err：缺冻结artifact、Anvil三次revert断言未触发。未称全绿、未重跑该大套/Anvil，也没顺改费用/熔断策略。
- t2原报告只记MCP连续HTTP429，无复核报告/任务id/Retry-After原件。本线未再次提交、不切模型/账号、不自行回退codex；两次429不算复核质量轮，也不能算独立ACCEPT。
- 已准备固定diff/源/原输出/root6probe的高档复核capsule（DATA/scheme-c-t228-root-t229-z5aealgm/REVIEW-CAPSULE-READY.txt），spec见T229-SENDER-RAWLOG-FIX-INDEPENDENT-READY.md。无worker启动。
- 协议ops/c2/PROTOCOL_C2_CN.md:71：“agy不可用（429 / RESOURCE_EXHAUSTED / 断连）→报一级再定，不自行回退codex。”请一级确认限流范围/恢复后复核路径；若MCP只是入口限流，沿既有CLI提交也须确认未规避账号/提供商限制。本线不将“换入口”自行视为已授权。
- 当前仅接受离线修复事实，独立high门未过/真实预飞未做，observer/sender未启动；T226桥仍待用户批，未扩范围。0生产RPC/新增0CU/$0/不读key/不签发。
