[ESCALATE] T606 T1K资金路径零RPC复验与V2层次事实（供T598必核，非新代码授权）

T1K在本会话明确：资金路径离线复验0真钱key/0RPC/0落盘；source143公开calldata合成key实签10字段核同，单笔+1/probe0/日累计floor反例、10revert、receipt错身份/nonce/data/fee/事件及300ms+1ns均拒。本记录是一级在本会话提供的复验事实，C2不冒自己复跑，不替代非作者原件或最终A。

准确V2层次：ac.decode_arb_calldata:248接受(2,3)；一级将真实bytes的venue改2且poolKey空仍可decode。r7入口_source_route拒V2，runtime1372再拒；尚未发现正式可达发送绕过。不能写“独立ABI decoder已拒V2”，不能把通用解析成功等同本轮允许发送。T598须核用户decoder要求与正式入口组合闸的合同口径，并在最终报告分别列decoder/route/runtime实测结论；若原文要求独立decoder本身拒，明确差异交一级，不自行替原文改定义。现阶段不要为此改decoder/pins，不重做C3。

本补充与T601四ID同为最终全链审必须明确回应项；若第一稿未消费queue，保留原审后同一非作者session补审，不伪改原件、不将未覆盖问题当最终ACCEPT。
