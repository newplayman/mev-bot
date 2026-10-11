[DONE] R045r 两轮后部分接受：Vault候选事件观察
1. 候选500ff421，执行器2026-10-11T04:32:58Z exit0，tracked clean（派发spec未跟踪）；根6 passed (0.07s)。
2. 根独立复现首轮反例：同tx同头不同日志集，现success=0、完整指纹冲突=1；先前success=2的误阳性已撤回。
3. 生产fixture覆盖3成功回执的(emitter,poolId)分离、合法重复、状态/gas/收发地址/位置冲突、观察错payload、removed与空样本；实际CSV/JSON断言通过。
4. 根完整双缓存重跑exit0，六产物SHA逐字同；14项输入/源码/测试/coverage来源/产物清单SHA通过；raw3三条普通Swap负例来源行及完整payload独立核过。
5. 真数据40231份receipt记录、71365观察行，两个候选topic总行0/去重0/成功背书0/shape0；零样本DEGENERATE，仅NO_OBSERVATION_IN_CACHE，不代表全链不存在。
6. 真实完整指纹冲突0/无效指纹0；本题比较logs集/状态/位置/gas/from/to，未独立穷举任意坏ABI、负数头字段、未知removed类型，不声称通用输入全fail-closed。
7. Swap签名仅本地census string；PoolBalanceChanged仅无primary来源的候选topic、不解动态数组；不声称Balancer在RH部署。
8. 固定Psummary SHA核过，batch覆盖3104/944778=0.328543%、缺941674区间块；不是全链覆盖，源SHA不符fixture返回UNKNOWN。
9. poolId不推出地址/weight/fee；身份、余额、完整Transfer/trace/decimals/报价、利润/资本/可达性UNKNOWN。收口不做第三轮。
10. 证据T001/R045r-ROOT-ACCEPTANCE.json/out/r045r/data/root_manifest.json；0RPC/0交易，R044F缺请求参数tape与同源证明仍阻塞。
