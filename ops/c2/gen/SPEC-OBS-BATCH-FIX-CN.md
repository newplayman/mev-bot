unattended, do not ask Proceed. Execute the full task now; a plan alone is a failed delivery.
Do NOT use run_in_background / background shells; run everything in the foreground and finish.
你是c2-gen三级agy gemini-3.8-flash-medium。单问题OBS-BATCH-FIX：仅本地修复observer追赶期间心跳/链头陈旧与超大multicall，准备可审查补丁，绝不部署或网络/RPC/SSH；45分钟截止。独立worktree已钉终版c15806a9，现U26D599177仍跑原终版，新机438283暂停，生产裁决待一级。
只读 tools/onchain_research/gen_c112_base_shadow.py 的ConnectionGate/rate limiter/process_block/catchup_to_head/run/write_heartbeat和 tests/test_gen_c112_base_shadow.py，已有离线诊断DATA_DIAG/REPORT-OBS-BATCH-DIAG.md、监视DATA_MON/parent-summary.json与parent-after.log。禁止通读仓库、派下级或改其他文件。
已证：61样本1801.31s推进847块，外部lag20–119、gap1不增、key2新增0，但fresh6/61/HB最大124.63s；2次drpc eth_call408分别body83019/85515bytes。源码run整个catchup完成后才查询新head/write HB。诊断2.13s/block是平均，不保证单块/单批耗时；超大payload关联408，具体服务端阈值UNKNOWN。
要求：1) 保留30s真实head新鲜度判断，禁止只刷新timestamp、放宽阈值或假报lag0；catchup用时间片/有界块数返回run，保序及逐块cursor/gaps，时间片之间真实head RPC后HB；昂贵单块或单个RPC的阻塞残余须报告，不能承诺10s绝对上界。退出/时限在批次中及时响应。
2) multicall按编码大小和合理子调用上限分批，同一hex_b钉死、不删市场/仓位/查询、不改变结果映射顺序、块timestamp一致性；任一chunk异常不推进块cursor；证明拆分/合并与原成功单bundle结果一致。沿用endpoint<=1rps、主机<=1.8rps/no-key2/receipt cache1。不要随意增block-level API轮询量导致追赶更慢；离线测算102markets常规整块原2请求到拆分后请求数、免费速率下理论吞吐，若低于链速0.5block/s请明说无法消除积压，避免每块102markets强制拆成4包。
3) 有意义mock验证同块chunk排序结果与未拆一致、超过大小分块、chunk失败cursor不进、批次时间片后真实刷新head和HB、失败head标脏/stop/duration/gaps/receipt回归。只运行轻量相关单测，TMPDIR外置，PYTHONDONTWRITEBYTECODE=1，无真实网络。不要重写生产整套架构。
4) diff小而明确；不gitcommit，不改ART、不动S0/S1/生产。REPORT-OBS-BATCH-FIX.md<=30行首行标签，附SHA256/gitblob/change.patch/测试原始输出，区分修复可验和剩余吞吐/阻塞限制。源码blob原c15806a9c406093145e6f39cd1c971fc93d91ca0/SHA256c32e25e4ad5a36b9077ad431a75455e19ae114cbf8b1eb1ff7acd7808adde0b2。
硬线：不真实签名/交易/资金/私钥/key2/删除/重启/生产配置或服务/节点18.191.158.48或~/rh/路由器。所有证据缓存仅外置DATA。
WORKTREE: /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-gen-observer-batch-fix-20261013
DATA: /Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/observer-batch-fix-20261013
DATA_DIAG: /Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/observer-batch-diag-20261013
DATA_MON: /Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/observer-u26d-monitor-20261013
