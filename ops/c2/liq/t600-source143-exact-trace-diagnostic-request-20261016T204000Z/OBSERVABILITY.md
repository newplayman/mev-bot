source143 callTracer诊断可观察性（待请求，不是采样结果）

冻结源码ArbExecutorV3.sol:200-202在_runLeg入口读取tokenOut的EXEC余额；269-272读取其末余额并用差额计算out/minOut；280-288的_handleV3Callback在付款前读取tokenIn的EXEC余额后_safeTransfer(pool,pay)；328-329的_balance对ERC20调用balanceOf(EXEC)。本源1244a476与runtimeadc63869同在冻结manifest4c2b5755；已存source143同NgetCode响应c9516511逐字等于14231B runtime；不重编、不把源码/manifest关联冒新编译复现。poolManager为immutable，创建码不含部署后已补丁runtime原字串，已明确记绑定边界。

待观察表：
| 位置 | 外层trace筛选 | 可提取值与边界 |
| --- | --- | --- |
| 每腿输出前后 | EXEC所属执行帧中、对应pool.swap调用前后的STATICCALL，to=该腿tokenOut，input=0x70a08231+ABI(EXEC)，成功output为32B | 对应腿EXEC实际可见输出余额前/后及差；三腿预期三组，不能把多次同币读随意配对 |
| V3付款回调 | pool.swap子树中pool→EXEC回调，随后EXEC→tokenIn balanceOf(EXEC)与transfer(pool,pay) | 付款前余额与名义transfer参数；单个前余额不证明实际扣款差 |
| 池收到输入 | 若真实pool.swap帧里有tokenIn balanceOf(pool)的前后STATICCALL | 可观测池实际可见到账差；不假定所有V3变体一定有这两读，缺则UNKNOWN |
| 代理 | 外层token STATICCALL的DELEGATECALL子树及同Ncode/impl/beacon槽 | 按外层语义读取返回，不把内层同一返回重复计数；零EIP1967槽不等无代理，旧实现code不等当前实现；未知实现不自判DIRECT/标准无税 |

每条观察保存完整树路径、父pool/腿序、call类型、from/to、selector/ABI参数、output原hex与uint、gas/error；返回值是真实执行返回，不是Transfer日志金额。对每次transfer分别寻找付款方扣款及收款方到账；不能仅用全局净额/期末零余额/nominal日志/预置审定字段断言零税。_runLeg是private，通常内联而无独立trace帧，须按pool.swap邻接和回调栈区分，歧义就记UNKNOWN。

callTracer的withLog=false故不依赖名义日志。请求tag为原N，执行context与返回树仍须核节点语义/ArbSys相关返回/原Nhash；不能把eth_simulateV1以N为base默认下一块的结果贴成同N。本包不发eth_simulateV1，不加blockOverride/stateOverride，也不向原raw塞evidence_kind/production_eligible/expires_at/transaction_scope。若真实输出不提供足够观察，结果就是“某腿某侧不可观察”，不是给消费接口写假字段。

本包没有逐腿零税结论、没有实时可达性或生产税批准；即使观察充足也只对历史source143精确点作诊断。未来candidate的证据审定与ART冻结循环另由T598复核，不以本包消除300ms中的任何实际耗时。
