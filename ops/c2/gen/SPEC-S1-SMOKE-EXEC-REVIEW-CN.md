unattended, do not ask Proceed. Execute the full task now; a plan alone is a failed delivery.
Do NOT use run_in_background / background shells; run everything in the foreground and finish.
你是c2-gen三级codex gpt-6-luna high，只读审查S1-SMOKE-EXEC-V1候选发送/nonce/广播代码（PROTOCOL真实交易路径代码例外）；不是执行原spec或追加RPC，不改代码。一个问题：当前候选是否可以安全部分合入，指出阻断真实冒烟/合入的具体漏洞，最多35行。45分钟截止，不派下级。
只读本worktree git diff -- tools/base_liq/sender/{sender,prelaunch_check,test_sender,test_prelaunch_check}.py，以及原必要helper；原spec ops/c2/gen/SPEC-S1-SMOKE-EXEC-V1-CN.md；DATA_SOURCE报告和remote-evidence。禁止通读仓库，禁止网络/SSH/RPC/签名真实key/广播/生产写/删除/gitcommit。
重点从实际代码逐项file:line：smoke独立开关live=false、无审批在key读取前拒、真实共用提交与receipt路径、nonce与单round3笔跨restart、stop/余额40/亏10/实际cfg低预算/30market硬闸、selector0xddeb79ba固定块/正确txindex replay而非post-block状态虚证、status1/未知trace/15块timeout/费用全含L1/对账不平立即停止、授权参数是否仍被真正用户当轮授权保护。不能把mocks通过等同安全。
原三级报告codehash和初始ledger PASS、L1 UNKNOWN，58+58+3x12=152>共享budget100，prelaunch PASS_WITH_SKIPS不是全PASS。审核实际预算是否仅单process限制可重启绕过、签前3项能否fail-closed、生产stop path与stage path是否混淆、所有48h旧数据/PASS初始态可信性。不做新的网络检查，不修复、不再预飞、不可拟可执行授权。
可以本地独立复跑unittest discover -s tools/base_liq/sender和S0相关100测试（轻量<=300MB），原始output存DATA_REVIEW；不要删除test、不执行发送CLI。报告给ACCEPT-部分/REJECT明确结论和证据，存在关键发送闸漏洞则建议候选隔离不合入；不凭总测试数通过。
WORKTREE: /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-gen-s1-smoke-execution-v1-20261013
DATA_SOURCE: /Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/s1-smoke-exec-v1-20261013
DATA_REVIEW: /Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/s1-smoke-exec-review-20261013
REPORT: DATA_REVIEW/REPORT-S1-SMOKE-EXEC-REVIEW.md
