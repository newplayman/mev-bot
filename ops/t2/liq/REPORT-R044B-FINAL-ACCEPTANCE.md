[DONE] R044B 最小分析包终验接受d0709635；真实研究结果仍PENDING，不能宣称盈利/命中率。
原high小修PID40936于16:30:00Z exit0；实现7ed758db存在，tracked clean，仅原两份spec未跟踪；diff --check通过。
根抽2项关键测试通过（receipt extractor E2E、N+1因果边界；19 deselected），三级整套21PASS为三级证据。
独立复算同receipt：native +1e18wei →2001.948USD；−1e18wei→−1998.052USD；缺native→UNKNOWN，均与期望一致。
修复native/1e18；native字段明确pre-gas内部Transfer净流，gas+L1fee另扣一次；Transfer已体现税/flashloan费不再重复扣。
N+1 [0,1]为UNKNOWN，upper≤0才MODEL_UNVIABLE；NaN/溢出/bad index UNKNOWN；仍是模型、不证明真实成交。
READY已更新真实16:29:37Z/branch/实现SHA/21测试；最小包MINIMAL_PACKAGE_RUNNABLE_DATA_PENDING。
两腿缺真实方向、执行地址缺证、trace/native/同块价/tax/state/index缺证维持UNKNOWN，缺数据不以零利润冒充可判定。
analysis SHA256=c9481a4733e4d5100a665a449a068852b993b5de50542580d6512e0188c94889。
collector SHA256=ce7da91cac8519378ce63cebccdc51cbc0cc9d6fdc7fdcfb4fd2e219357b36f8。
实际PASS watchlist count/SHA为必传配置，已取消固定1080；coverage SHA/from-to/header/receipt/exclusions闸门保留。
后续根使用已冻结B source worktree/commit；部署A时GATE_PORT=18600、BRIDGE_PORT=18601，B只连同一localhost gate。
验收manifest与READY副本：T001/R044B-ACCEPTED-PACK-MANIFEST.json、R044B-ACCEPTED-READY.json；字段、SHA、反例和未决均冻结。
A luna medium37333/独立guard37334仍存活，原截止16:54:53Z；未用模型轮询，不派B新执行器。
Ohio冒烟/2h仍未启动；根待A交付即验收，900s PASS先notify一级再7200s，之后N..N+3采集+离线分析。
