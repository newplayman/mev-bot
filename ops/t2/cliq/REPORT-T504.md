[ESCALATE] T504 最小sender R3最终native重基交件，完整A审请求待§5前置

候选 SOURCE-MANIFEST 0e042112788e1c828e215f01bdd33bf06f03f89b5398cbe413311f05fa97e7f7/35；OUT36c6f1fd/66。原件original/。根66产物+35源+9外pin0差，原32整合tests0/根抽2入口依赖tests0；静态无文件删除/自动清理调用（set.remove/datetime.replace/string.replace排除误报）。T47117原件未变、5改动/13新增有逐文件diff；无R8分叉。

代码重基与测试组件收，生产仍NOT_READY。本请求不冒独审结论，不启动生产。完整A审需覆盖**整条源码和全部原调用路径**，不是只看本次5文件：签名key读取与EIP55/value0/nonce/链/目标calldata、同桥protected minProfit、实际生产official_submit_post与R2Submitter回退/重试、wallet flock全程/跨sender账本/UNKNOWN、host连接账本、fees/receipt/settle、余额与链上minProfit不变量。T500 source ./src/arb_runtime_adapter.py+arb_candidate.py+sender_primitive.py有最终callgraph。签发原语本轮未改不代表整个R3已有A审。

已知待办：新proof必须覆盖真实nonce320，旧319不桥接；当前代码在RPC/锁前及锁内核当前日proof，缺即NOT_READY，此新约束能否与冻结rebuild/native真实11行状态兼容须实证。T505只读线将采canonical输入、冻结原程序核，不写daily_proof或任何账本事件。真实11行b1a09072原件见T502，合成夹具明示synthetic不伪生产。

历史两BOUND finalN+8与sender只准N+1冲突仍拒；当前v31d新记录若同样N+8，**可发送真实候选目前缺口仍在**，不能改已绑字节假BOUND、不能下调保护利润。应在完整A审时核清缺真实N+1候选所需用户/一级裁，不启动改影子/改TTL。

§5顺序保持：六h首报→POSTHOC>=70%→最终sender A审+实盘readonly→小额批量用户原文。此为源稳定的审查材料准备，请一级安排最终A审时使用本最终源；前置未齐不发用户稿、不让SMOKE原文代替arb批次授权。0生产签发/写账/锁/key/节点动作。

请求目录 `ops/c2/liq/t504-minimal-sender-t500-a-review-request-20261016T151328Z`。
