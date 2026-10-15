直接执行到交付，不出计划、不请求确认。K1-7D第二档codex gpt-6-luna xhigh，第2次验收后外部健康阻塞接续；不是第三次质量重试。20min内只做断点接续+真后台启动，整体截止2026-10-16T07:34:35Z(epoch1792136075)绝不延长。原spec SPEC-LUNA-XHIGH-2.md和C060仍有效。

ART=/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/onchain-arbitrage-research-b5afe3。独立WT只做调度，重活仅ssh d3-111-claude AMD /data2。旧OUT=/data2/c2-nevm-k1-7d-20261015T193435Z/luna2，旧worker3104410/guard3104583父级已核退出。21:42:34Z seq11532 eth_syncing返回同步对象，触健康闸，最后无PENDING，停止正确，不是质量错误。父级21:47:16Z一次现核恢复：syncing=false、chain4663、执行头age0.982s；原件在 /data2/c2-nevm-k1-7d-20261015T193435Z/health-c2-20261015T2148Z。启动必须再现核，不依赖这份旧快照放行。

硬线：0key/secret/钱包/签名/广播/部署/资金/外API/生产服务改动/~/rh；禁删任何文件或缓存（含pid、unlink、rmtree、TemporaryDirectory）、禁宽ps/修改他人job。只自家127.0.0.1:8547只读白名单，nice>=10，AS<=4GiB，最多2CPUworker，单网络<=5rps。syncing严格false、head age<=30s、健康缓存<=10s；HTTP/transport/健康异常立刻停整个新worker，不自动重启/重试，不为做完绕闸。只新唯一目录luna-health-resume/（若存在选新后缀），旧文件原封保留。

已完成需复用：luna2/days/2026-10-08候选1183、stage1/stage1c均1183、K1 172；10/09候选624、stage1/stage1c均624、K1 138；candidate_phase_status均complete=true。父级独立核全部阶段文件SHA与两日各receipt/trace样本SHA。10/10仅部分coverage。整个七日EXEC/竞争统计尚未跑，最终完整日0/7，不将两天K分类当EXEC完成。

执行：
1. 新目录复制必要管线，断点读取前两天已完成stage1/stage1c/daily_k1_rows/cand_meta，核SHA与真实样本依赖后跳过已完成采集/处理。新client缓存索引必须含旧luna2、luna1/run2、r2、ROOT/MULTI，完整method+params+rawSHA后复用。10/10已落盘getLogs同样复用，不重新网络扫前两天。原未知/错误证据保留，eth_syncing不能缓存；本次显式恢复只准新现核健康后重开，不自动复活旧worker，不抹旧FAILED_CLOSED。
2. 接续10/10与10/11边缘，再全七日route/EXEC/P-P+1/integerfloor→competition→汇总。复用原108sim且明确源seq所属目录，不误用新ledger解析旧seq。先真实缓存单样本验证新路径/旧day载入/原始seq解析，再启动真后台和exact PID/start/path截止guard。只在健康通过时启动；再遇健康异常即停并交BLOCKED，不循环探测。
3. 只读离线汇总时补齐原交付字段：逐日Top1实体/占比/去Top1、分层权重EXEC笔数与金额占比、我方毛利正/双证后扣floor正笔数。技术容量只累计可选的双证净正机会，失败/缺证/未知成本不当0。缺任何日或某关键字段保持PARTIAL/UNKNOWN，不能靠simulation行数>=EXEC行数或仅census COMPLETE放行全研究。胜率仅等速先验，上下限/未解码trace与实体覆盖要披露；V4须(PM,PoolId)。不展开新的市场口径。

交付<=40行REPORT/RESULT.partial/WORK_STATE、输入SHA/复用阶段与cache来源manifest、现健康原文、真实样本证据、新worker+startticks/guard+startticks/path/截止。若20min不能做完，实现与有效数据保留，真实缺项明确报告，父级按阶梯v3裁决，勿用假daemon。所有大产物只AMD，不提交git，不派代理。完成后CLI退出，后台长计算不依赖CLI存活。
