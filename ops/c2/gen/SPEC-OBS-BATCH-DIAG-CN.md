unattended, do not ask Proceed. Execute the full task now; a plan alone is a failed delivery.
Do NOT use run_in_background / background shells; run everything in the foreground and finish.
你是c2-gen三级agy gemini-3.8-flash-medium。单一问题：终版observer生产追赶时外部lag<150但多数data_fresh=false，83–85k multicall两次408，是否是长catchup批次导致head/heartbeat刷新落后，以及最小修法是什么？只读离线诊断，不改源码、不部署、不监视45min、不重启进程。
只看：ART/tools/onchain_research/gen_c112_base_shadow.py（blobc15806a9），其run/catchup_to_head/process_block/_refresh_on_chain/write_heartbeat与ConnectionGate限速/错误分支；DATA_MON/raw_samples.jsonl与parent-summary.json/parent-after.log；DATA_VERIFY/runtime/continuous_samples.jsonl与stage_observer.log；最多上述源码及1个相关单测文件，禁止通读仓库/全机/大日志。
事实：U26D599177终版已获一级05:55Z条件预授权、07:17Z一级放行后部署。07:40:37→08:10:38Z61样本1801s，外部lag20–119均<150，推进847块，无新增gap/key2调用，fresh仅6/61，心跳最大年龄124.63s，07:54新增一次drpc eth_call408（83019bytes），初始40885515bytes。原始key2CU401属历史，新增0。二级尚未更换新机438283，S0不动；lag/gap明确条件已满足，但“正常窗口”对fresh/可恢复408解释待一级裁决。
要求：
1. 逐项file:line证明哪些循环/等待阻塞head轮询与heartbeat；internal lag0是否只因处理完旧head而非实时动态head；data_fresh阈值30s与一级lag150块约300s窗口是否不同口径，不能自行宣称调整阈值即可解决。
2. 用已有61样本与源代码算batch处理时长/真实吞吐/每块API需求/重试等待上下界；不能从样本间隔推精确未记录调用时长，UNKNOWN不记0。
3. 判明408是否单次超大multicallpayload引发免费执行timeout，证据不足仅给关联而非硬阈值；给≤30行最小补丁建议（不实际写代码），如分批multicall、catchup迭代定期head/heartbeat刷新，如何确保不改B0/k因果、不错记未完成块、不增加全机rps/不用key2。建议测试场景与成本/预期收益。
4. 对部署待决给清晰结论：现有数据支持lag/gap条件、无法支持什么强结论；不可扩大为实盘放行或自动部署。先写DATA/REPORT-OBS-BATCH-DIAG.md≤30行，包含原始证据路径和精确行号，t2-notify结论。
5. 不再发网络RPC、不SSH读取生产（现有证据够）；不修改代码/生产文件/配置/开关/进程；不读私钥/钱包、node18.191.158.48/~/rh/feed/路由；无删除权限，禁rm/reset/forcepush。本地临时仅DATA/TMPDIR外置，Mac<300MB，最多20min交付，不启动后台script，否则如上一monitor会被harness提前终止。

WORKTREE（只读）: /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-gen-c112-observer-stall-20261013
ART: /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/onchain-arbitrage-research-b5afe3
DATA: /Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/observer-batch-diag-20261013
DATA_MON: /Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/observer-u26d-monitor-20261013
DATA_VERIFY: /Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/observer-final-verify-20261013
TMPDIR: /Volumes/My Passport/Local-Migrations/codex-t2/tmp
