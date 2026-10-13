[ESCALATE] S0-RPC-429-SHARED-GATE-R2 high16208服务端503退出，无可验收完整交付；同high网络重试1已派并挂守护，生产未变。

- 18:22:16Z ps核16208/16387已退出，408诊断16949/17116仍PPID1运行。worker.log原文503 UNAVAILABLE、grpc2，缺REPORT/tests/raw timestamps/observer安全patch证据，不能验PASS；不把网络故障算第二质量失败。
- 未完成WT diff 376+/62-；冻结r2/parent-review/network-503-unfinished，不合ART/不部署。hostguard SHA0c489a535e4881ce8cb23c49c564db291383a5f309dbc672163a6629abeff786，test仍首轮274bdfe3...，尚未证实排队反例翻转，不运行未完成代码给PASS。
- 当前该任务首次非质量断线；本线1h内仅此一次，未触PROTOCOL同任务两次/同线1h两次的codex回退条件。继续同high网络重试1，不新增质量轮次；再非质量断线则直接codex luna high并记agy断线回退。
- 新worker23416/guard23604 PPID1，仍deadline18:45Z；SPEC在r2/network-retry-1/SPEC_CN.md、原R2spec+失败说明，输出同新目录不覆盖503原证据。必须完成真实S1/c158纯gate参与者、确定性C2排队反例、暂停安全、坏state及原预算测试。
- S0当前生产仍ad164e38/3077954，仅18:13:35最后实核HB loop1600正常，报价coverage0/429；不将本轮未再核状态说成已修复。S1冻结SHA822fd138...不变、second未PASS，最后实核预算125/250，未追加RPC、未签发。
- 独立408诊断继续medium16949/guard17116，同截止18:45Z；无重复派活。两项目前均在跑，通知到即验。若observer兼容需生产仍具体patch后另报一级批。
