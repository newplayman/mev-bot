[ESCALATE] 7day 复用两轮：组件部分接受，首日真实重算未完成，金额继续冻结。
- R1 入口/输出路径/空verify反例见 ROOT-T164-7DAY-REUSE-R1-INTAKE-20261015.json。
- R2 high17014交付已抽查源码和原test_results：所谓首日0%差使用同一份已验stage1c自对账，不是raw重算。
- reconcile_day1.py:352–420 的3个raw_trace为内联构造，不能充当非作者链上抽核；本地raw_cache=False仍PASS不采信。
- 旧目录拒绝/缺raw非零/空verify非零等组件保留；不启动原地写入、不出7day金额。
- 两轮已满，不自派第三轮。下一步只复用一级冻结算法+原缓存，由一级裁接线方式。
- 原件与SHA/安全扫描：ROOT-T169-T164-INTAKE-20261015T1135Z.json。
