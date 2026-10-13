[DONE] 用户13:52Z断线回退新令已记录并核对PROTOCOL末节
本机核验UTC：2026-10-13T13:48:38Z；用户消息标记13:52Z。
- 同一任务agy Remote end closed/grpc code2等断线两次，或本线滚动1h内断线>=2次，该任务直接改派codex CLI gpt-6-luna high。
- TASKS理由固定写“agy 断线回退”，记断线日志/时刻、独立worktree/PID/守护/截止；不再请求一级裁决。
- 质量验收失败仍agy medium→high；本次不将质量失败计断线、不将早于1h的旧事故计本次滚动窗口。
- 其余agy不可用/额度异常按未被覆盖的协议处理，不扩大回退条件。
- 近期NE_PREP/GNOSIS_RECHECK/AVAX_RESUME_AUDIT/NDF_HEALTH日志无Remote end closed/grpc2签名，现无已证触发门槛。
- ND-F短单62620/守护63359仍存活，日志在等有界SSH数据传输，无断线证据，不重复派活。
- 20min原短单上限照常约14:04Z，退出后验收；N-E明日槽位/ND-F终窗继续。
- 证据：PROTOCOL_C2_CN.md末节“agy断线回退”、上述四短单agy-medium.log及exactPID。
