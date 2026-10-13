[DONE] 2026-10-13T19:47Z：canonical cash0e1fe2a5离线producer部分接受；真实每日余额/价格/header来源未接，PnL UNKNOWN。

c2直核AMD实际3 cash tests/9 receipt E2E/live bins编译；原log SHA5202f726/18a03fa7/7a3d8cac。全量lib确为90PASS19FAIL1ignored（log12145c32），不称全量绿。
ABI executor/hash/topic/data核验、durable唯一op/hash去重、skipped不fill、receipt fee=gasUsed×effectiveGasPrice；缺余额/价格不输出净利润。源码/cause完整透传及独立canonical header仍待补证。
AMD /data/c2-liq-v2-canonical-cash-20261014/ 未见同期manifest文件；报告SHA说明不冒充同期测试源证明。下一同worker质量补证R2：确认18FAIL是否缺真实fixtures、补齐重跑原日志与pre/post源SHA，接只读snapshot producer接口/触发cause透传；20:10截止。
不改V2日3/48h6，不连真实RPC/feed、不签发；L3草稿待最终集成manifest而非分支SHA拼凑。

19:52Z worker续核：11个order_adapter缺真实golden已补；其余7个live_e2e含UDS超时/quote-mode启动拒绝，不能全归因漏拷贝。R2正重跑，保留原19FAIL。
