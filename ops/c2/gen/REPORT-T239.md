[ESCALATE] T239 T238 超时部分产物保留；25 小测试通过，不等同规格通过，非作者 high 已派

时间：2026-10-15T18:41:47.845573+00:00。两条重复截止通知只验收一次，不重复派作者。

T238 27929 超过1200秒仍存活；supervisor TIMEOUT 已落、双通知回执[0,0]。root 18:38Z 只对本任务执行器树27929/27933/27937/27951发TERM并确认ps无存活，不涉及生产。旧launcher超时仅退出未停worker的问题已在新独审controller改为硬停止自有worker树，保留原脚本。原作者到截止无REPORT/RESULT/测试/INTERFACES交付。

实际源码保留12文件（7业务+5指定测试），相对78f6ddf85新增1574/删41行，大于原440–720业务行估算；不以行数估算充当范围通过。root逐文件AST通过、禁删扫描0、保护9路径（其中一个基线不存在）SHA均一致。固定driver精确5测试入口实跑25项，fail0/error0/skip0，网络/子进程拦截触发0。原账与生产源未写，未发真实只读预飞。

不能接受实现完整：gen oracle缓存仅写入未见消费、新receipt drain未见调用；S0未见registry/candidates入口调用，单仓仍DEFAULT_PER_POSITION_BUDGET=120；candidates snapshot覆盖/原始时间/来源身份/完整IRM等尚待审。以上为root源码疑点，尚未冒称全部可利用反例，交非作者逐项反证/复现。25条小测试不能覆盖这些缺口。

已冻结独立WT commit 17c62214f2d54ad2c44dac26d6a17bc1ca7d2927（只保存待审产物，不合并主工作树）。已派非作者 gemini-3.8-flash-high PID 50892，exec33020/独立双wake79749，600秒硬截止自动停止自有树；明确只审不修，0生产RPC/paid/key/SSH/Anvil。OUT /Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/scheme-a-t239-independent-high-q_496kko；独审WT /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-cgen-scheme-a-t239-review-muurn19i。审查含固定25回归、>=3可翻转反例、原T233本地3raw核、逐项真实接线/预算/保护SHA。缺交付即UNKNOWN/REJECT，不把结论文字当证据。

root证据：T238 control ROOT-DEADLINE-STOP.json、ROOT-SOURCE-SCAN.json、ROOT-TRACKED.diff；T238 OUT/root-fixed-test-01/TEST.stdout及RESULT.json；T239 OUT/CANDIDATE-MANIFEST.json/CANDIDATE.diff。保留原产物，未第三网络重试或擅退codex；本次是首个有源码候选的非作者质量审查。后续修复限已批范围与两轮纪律，未触发真钱/运行授权。
