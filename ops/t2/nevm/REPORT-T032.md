[DONE] N015 Algorand medium拒收；flash-high实际接续

- 源提交b0b1d3677770c056fe343dab61b149da739626ef；独立worktree git status为空，执行器rc0。
- 实跑 `python3 tools/onchain_research/n015_algorand_assert_test.py` exit0；原测试只验证局部字段/静态结构，非严格循环证明。
- 二级三raw id/sender/fee/app/inner-count及candidate audit原始/gzip SHA匹配，见ALGORAND/T2-RAW3-VERIFY.json。
- medium不可用：native手续费先计ALGO负delta，再只容许1个非零资产，漏检ASA盈利另付native fee的循环。
- 显式合成反例：ASA A out100/in110、ALGO fee2000；旧len(nonzero)==1判据拒绝，已实际复现。不是链上观测。
- 入选没有A实际gross出/入证明；只数app ID不是实际DEX swap；inner仅一层；owner由第一组sender猜。
- 所谓53/1301抽样round仅range计算，未对应实际下载round；25定向group不能声称均匀4.07%覆盖。
- 严格0、日化/净额、top1与三档文字不采信；严格候选、全链收益与可达均UNKNOWN。保留三raw局部证据。
- 按用户v2实派agy gemini-3.8-flash-high一次45min；冻结原缓存、新输出目录-high，修正gross/net/费用、递归/所有权、实际覆盖。
- runner5416/watcher5417；实际模型/PID/截止见HIGH/STARTED.json；UTC截止2026-10-10T22:21:32.342212+00:00。
- 一次kill0/ENDED核验：5个在跑>=3；含Algorand high、Cosmos high及Hydration/Cardano/MultiversX medium。
- TASKS/N003/状态板同步；无需重跑大普查，不派独立第三审或监督模型，收到watcher交付后继续。
