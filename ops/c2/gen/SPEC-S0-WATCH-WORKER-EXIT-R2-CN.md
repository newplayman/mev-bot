unattended, do not ask Proceed. Execute the full task now; a plan alone is a failed delivery.
Do NOT use run_in_background / background shells; run everything in the foreground and finish.
三级agy gemini-3.8-flash-high，同任务medium81129首质量失败1次，第二质量轮；不派下级、不第三。截止2026-10-13T22:00Z。
WT=/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-gen-s0-watch-worker-exit-20261013@519d8938
ART=/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/onchain-arbitrage-research-b5afe3
DATA=/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/s0-watch-worker-exit-20261013/r2
PARENT=/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/s0-watch-worker-exit-20261013
必读ART/ops/c2/gen/SPEC-S0-WATCH-WORKER-EXIT-CN.md、PARENT/REPORT.md/diff.patch/manifest.json，parent-review/counter_runtime.py/counter-runtime.json/stdout/exit、regression-audit.json/stdout/exit。初诊修source3b9141b3…/watch78523f2a…尚未合ART/部署；继续作者同WT，不改其余source。
二级3source/testSHA已匹配，相关实际回归已复跑全过，但两个真实入口反例质量FAIL：
A watchlist_precompute_loop API抛ValueError('unknown corrupt response schema') 被except Exception归api_error每60s无限重试；fakeEvent两次wait最终STOP，fetch实际两次/60+60/rc0。未知schema/错误不能按API暂态永远重试；仅真正可识别暂态允许有限调度，未知/预算/坏账须显式故障HB和failclosed、不再派HTTP。API429亦应尊重600s/既有hostban，不能pause min(interval,60)绕开rate pause。
B unified watch worker模拟共享rpc.seq +=9后RuntimeError，最终failureHB rpc_requests_count=0/watchlist_size=0/coverage0；已有实际次数被清0，unknown不能0。崩溃HB需保留最后有证指标另列last_known，并将本轮未知的count/coverage/groups/rows等UNKNOWN，不用临时0冒作实际空窗，原physical请求账仍真实不可重置。会话exception raw可能含请求内容，日志只freeendpoint安全字段/可读traceback，不允许任何key内容。
同scope要求：
1 不扩大源，只s0_candidate_loop.py/watchlist_precompute.py及必要tests；保持现场原精确异常UNKNOWN，不新SSH/网络/生产/签发/钱包/key2/安装/删除/提交，不改hostguard/S1/原120/450/2400/1rps/600sban，不扩重构。
2 首专题GateTimeout/429/408三test用了invalidmarket0x123使dust全部滤空、rc3但没证明实际precompute分支/requests/600ban/下一轮。补有效真实schema/非dust/真实入口mock，daemon mode max_iterations=None看后续两轮和stop_event，不用单轮rc3当“线程持续存活”证明。429实际transport入口mock及fakeclock记录600s/期间0dispatch；队列GateTimeout不新增ban。STOP使无新dispatch并有限join。
3 当前candidate每poll通过局部write_hb包装报告watch_alive；首counter inverted最后候选HB还是True/exitNone，却宣已False，修测试线程同步避免竞态伪证；最终失败前最近HB快照可以true，但需实际后续poll写false/exit码，unknownworker死不成正常成功。声明有限退出行为与生产candidate无maxiterations继续诊断边界，不声称立即全pipeline退出。
4 savecache保留临时文件改rename是对的，但failed.<int(time)>同秒可覆盖旧证据，改唯一time_ns/uuid等路径防覆盖，0unlink。WBfault写盘失败需至少stderr证据，不吞错后报HB已持久。
5 原worker报告专题33/全量46与raw实际33/59等不一致，按实际stdout/exit原数写；peakRSS用真实测，不编生成。父后续regression实际数以audit为准。本轮完整专题/相关P0/watch+408回归实际输出，KeepDir+Path.unlink转保留，不执行删任何fixture，所有证据外置<RSS300。
交REPORT<=40行/diff/manifestSHA/blob、actualcommands stdout+exit、两个反例翻转与新daemon入口requests/backoff/HB/offset样例。三级不部署，二级验后按已有S0预授权处理；残余不足第二轮部分接受不第三。
