[BLOCKED] R010四源纯RPC已正式采样，等待30分钟终态证据。
- 本会话用户14:52Z明确授权source三个env；已读INBOX R010（14:55Z），替代feed基准，2026-10-15T14:33Z之前任何机器不再连接feed。
- 新luna-medium r010_rpc_compare，branch liq/r010-rpc-compare；执行器理由四源并发/方法总节流/凭据隔离/有界线程收尾。
- Ohio只读source ~/rh/secrets.env、~/rh/rh_shadow_secrets.env、~/rh/secrets/rpc_bench.env；仅这三文件豁免，其他~/rh内容及wallet/privatekey仍禁触，值不打印/不记录/不进命令行。
- 四源官方/Chainstack主/影子/Alchemy；eth_blockNumber与eth_call共用每源<=2rps门，若endpoint相同共享总门；429退避/4xx停止，不换IP/代理绕限。
- 先离线测试rate/deadline/source隔离/异常脱敏与精确N对齐，再父抽查；新任务不得复用会删raw的FeedRecorder。
- 现场最多30min、有硬deadline；当前PID/start/end/源可用性/各p50/p90/p99 UNKNOWN，不先报成功。C2/L2/T8原进程保持。
- R009四连接早已结束，本任务只读核PID/ss无feed；旧偏差按R010不重复上报，不新feed尝试。最终写本报告/状态板并notify。
- 方案已收敛：四源共同future N，getBlockByNumber精确number/hash，null→firstseen区间；统一1.05s总方法门、共同N调用wsNET oracle price()，每成功轮次一call，足量后才报percentiles。
- 未冻结预查问题已反馈修订：旧块目标/未核number/error冒null/disabled续发、slot与真实start差、慢滴硬截止、source路径白名单/no-proxy及输出覆盖；现场尚未启动，不把draft当完成。
- 独立审查新luna-medium r010_preflight_review，专属T001/r010-preflight-REVIEW.md；先定向反例与真实fixtures再现场，旧R009偏差按R010不重发。
- 首冻结99edda5a作者9fixtures/父2抽查PASS；独立审6009f078判BLOCKED：慢响应超过deadline、同endpoint403后别名继续请求。首次正式失败已记TASKS，同级返修；现场未启动，不读真实凭据。
- 预审通过a649后stage父实核三SHA；首启动shadow bootstrap失败exit1/0RPC，安全确认唯一RH_SHADOW_RPC_HTTP_URL，旧raw空目录留存；重新发现逻辑d475已stage新dir但未启动。
- 第二正式失败d475：host substring误收not-chainstack.attacker.invalid，独立da68a87d；按两败升级新luna-high r010_rpc_final，旧执行器已停，新分支strictsuffix修复/复核/现场继续，无新授权需求。

- strict suffix最终d8bace42 / report HEAD5a79ebdb，作者12fixtures PASS；父两项反例实跑PASS，独立历史review保留，窄host delta父审T001/r010-host-delta-parent-REVIEW.md。
- 父独立SSH三SHA匹配、RAW_ABSENT后放行；正式目录 /home/ubuntu/ohio_research/liq-r010-rpc-20261009T153442Z。
- START 15:39:16.222180Z；runner PID3931239 / timeout3931237；停止新HTTP16:09:10.989636Z / 外墙16:09:15.989636Z；四源首chainId均200/0x1237，统计待收尾。
