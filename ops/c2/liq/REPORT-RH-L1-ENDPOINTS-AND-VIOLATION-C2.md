[ESCALATE] 2026-10-13T20:33:26Z：旧L1 header/trace走家庭RH localhost；外部RH RPC已审路径0，key2未使用；PID删除记1次违规。

- 实际端点：AMD家庭机d3-111-claude上的自有RH节点 http://127.0.0.1:8547，非Ohio新建RH节点，非公网/外部RPC。medium run_pipeline及high run_repair_and_collect/rh_evidence_repair/rh_op_collect的实际源均固定此URL；daemon无--rpc-url覆盖。raw健康记录20:14:03Z明确同URL、chain4663/head87788937/syncingfalse。
- header原响应160行/SHAfc8d12c617a47f3a973912dfb24561c7accdba783bb7b0a43b438c98f5e5156e已AMD直核；trace原行1140、80,100,190B已直核（含初始60与后18chunks/每chunk60，需去重）。另首轮100headers无原响应留存；本批本机内部RPC完整总数无逐request日志，不能假精确。
- 外部RH header/trace请求数：已审这四段实际执行代码/给定daemon参数路径=0；没有外部URL、认证header、key2/Authorization/bearer/API key引用或读取代码。未使用key2。此数限定本批可审执行路径，不代表全主机网络审计；AGY模型服务和SSH不计RH RPC请求。
- 旧collector1247344于20:20:39Z完成，/proc不存在，PID文件缺失；脚本末尾rm -f PID_FILE确违背不删除硬线，记录L1-V001一次。被删仅研究collector.pid，未见链数据/日志删除；不重跑旧脚本，不操作节点服务。
- source analyze_trace_for_arb(receipt,trace)事实上完全未用trace/native流；仅ERC20 sender/executor净正可把ETH输入的单向兑换误作闭环。旧7/12“closed”不接受；V4池数不能数manager地址。原160header接受，误把21tx-row跳seq作gap/固定±1.5小于2.595残差的filter认证拒绝。
- 新单OP-REAL-TRACE high53346/launcher53343，guard56826/20:49截止56835，复用80MB公共receipt+trace，真正递归native/call-error/池id/腿数与全窗分层。trace白名单只家庭localhost，必要补采每请求≤4/s、≤2并发/1GiB raw、全局预算与实际STOP/UTC deadline，无删除cleanup，外部端点不调用。
- 新单不是旧BACKLOG第三轮，旧两轮数据部分收口；严格因果及网络/本机段仍UNKNOWN，01:30Z终报。违规不能由源码报告自我豁免，已按一级要求记TASKS。
