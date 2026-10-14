[ESCALATE] S1 fresh 两轮已堵旧竞态，但1rps八格模型均因新块L1未知拒；新设计见 ops/c2/gen/S1-ATOMIC-FINAL-READ-ROOT-20261014.md。
A（建议）：允许独立 ExecutionStateEvidence，以一次 latest 聚合同块N/时间/baseFee/GPO与H祖先；0<N-H<=3，N==H UNKNOWN拒，不冒充完整块头或全局最终性。
A必留：实际observer 0<=N-C<=3、年龄6/30秒、缺口真实记账、codehash核验、原费用/限额/身份/STOP与四验；三级“无历史gap”及省略cursor lag已纠正。
B：维持完整HeaderEvidence，暂不采纳聚合方案；现版不具新机全路径PASS，不启LIVE。
请裁新证据类型与下一真钱实现scope及只读RPC预算；当前仅agy20287做0HTTP/0RPC公开部署runtime推导，R5仍209/300余91。
