unattended, do not ask Proceed. Execute the full task now; a plan alone is a failed delivery.
Do NOT use run_in_background / background shells; run everything in the foreground and finish.
你是c2-gen三级agy gemini-3.8-flash-medium，仅核最终observer版本的10min真实链头运行证据，不返修代码、不部署生产、不派下级。
已证R2原adf78e94真实链头666s、326块、199个事件/121个事件块、46采样lag实际0–1。原始DATA_R2/stage_u26d日志与远端SHA二级已核。二级小修原代码<=30行：缓存只留当前事件块；限速/单实例锁共享主机临时根；head>30秒未更新标脏，lag>=150标脏。最终源码git blob c15806a9c406093145e6f39cd1c971fc93d91ca0、SHA256 c32e25e4ad5a36b9077ad431a75455e19ae114cbf8b1eb1ff7acd7808adde0b2，ART提交5c41774a。13mock复跑与独立1000块缓存/跨runtime共享锁/陈旧head补验通过。不能把旧版实跑当新版本证明。
1. 只读本worktree源码/测试与C2报告REPORT-OBS-STALL-R2.md；不改这些文件。U26D创建全新observer-final-stage-<UTC>研究目录，复制最终代码与必要依赖。只允许研究staging文件写入，不改gen_c112_base_shadow.py生产路径、run_7d或现有进程1463113/438283、S0 2133741/908277。新机只读了解路径，不能部署/重启。不得接触18.191.158.48、~/rh、LAN路由、feed、钱包/私钥、key2与真实交易。
2. U26D运行nice10、--no-key2、--duration660，1个candidate、≤3GB、总≤20min（bootstrap另记），所有RPC真实免费publicnode/drpc；限速文件与锁必须位于主机统一tempfile.gettempdir根，实际记录路径。候选已支持全机同路径锁，无法获取锁报告BLOCKED，不绕过。预算含bootstrap≤2000请求，任何签名/广播RPC禁止。
3. 用已有DATA_R2/stage_u26d/run_stage_with_sampler.py作参考，但必须采样UTC、pid/RSS、heartbeat timestamp/head/last/lag/freshness/成功块/Morpho事件/请求计数/gap/receipt缓存RSS。另以共享HostRateLimiter节流的小量独立eth_blockNumber（每30秒左右，<=30次）核心跳中的head不是陈旧自报；全窗口外部链头−last_processed<150，head更新时间<30秒，runtime heartbeat fresh，至少1个真正Morpho事件块完整处理。不得mock/bootstrap替代实际RPC、写假样本/伪head/反复跳头粉饰lag。采样遇RPC失败即如实记录，不能UNKNOWN=0。
4. 验证receipt_method/publicnode固定blockReceipts+drpc回退与事件txHash/hash费用数据，至少抽样1个真实Morpho事件取固定blockreceipt核原日志（额外调用<=3，算总预算）。缓存不累计历史块，RSS不得持续每块线性增长（记录前/中/末，未测缓存内部可用源码与RSS证据注明）。保留原始raw logs，隔离out/runtime，不写生产ledger。
5. 达到全部实跑条件才写VERIFIED_FOR_TIER2_DEPLOY（不是你部署）；若窗口无Morpho事件，可延长至总≤20min，仍无则BLOCKED，不能把单独历史回放冒充live条件。
6. 修正R2报告“所有lag0”（实际0–1）与“probe证明403不同源”（只证明两个免费端点普通读可用，mainnet403根因UNKNOWN）的过强表述。结论用简体中文，≤30行，写工作树ops/c2/gen/REPORT-OBS-FINAL-VERIFY.md并副本DATA。附最终SHA、远端目录、运行PID/开始结束/窗口、原始log与采样SHA、全窗口最大真实lag、Morpho事件证据、请求数、RSS、key2新增0的证据。源码不git commit不修改，二级只合报告。
7. 生产部署预授权仅由二级验收后执行：先U26D1463113，观察30min正常再新机438283；不能越过这个步骤。新机生产源码路径R2草案可能写错（草案/home/ubuntu/mev-research/...，实际既有~/base/c112目录），只读核/proc/438283/cwd和过滤脚本文件定位，绝不抄错路径覆盖。
8. 运行前贴资源预算；临时本地数据仅外置DATA/TMPDIR；Mac<300MB，无删除权限，禁rm/reset/forcepush/他人分支/秘密输出。超过45min没交付报UNKNOWN/BLOCKED，不派第三轮修复。发t2-notify：实际验收准备结果，不把退出码0作PASS。

WORKTREE: /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-gen-c112-observer-stall-20261013
DATA: /Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/observer-final-verify-20261013
DATA_R2: /Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/observer-stall-r2-20261013
C2报告: /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/onchain-arbitrage-research-b5afe3/ops/c2/gen
TMPDIR: /Volumes/My Passport/Local-Migrations/codex-t2/tmp
