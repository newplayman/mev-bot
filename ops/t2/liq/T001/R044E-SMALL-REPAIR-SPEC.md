unattended, do not ask Proceed. Execute the full task now; a plan alone is a failed delivery.
R044E原luna medium小返修一次，沿用原绝对截止2026-10-11T02:07:39Z，不能增预算。原bab92323实际统计根核通过，修验收缺口，不扩展研究、不做网络/RPC/SSH/钱包/生产/节点/secret/env/删除/reset/其他branch。不安装下载。源码/冻结输入只读，仅本题工具/测试/产物/REPORT。
根审问题：
1 tests前4个只是字面量/自写局部逻辑，与模块判据无关，不构成反例测试。把必要判据抽成模块function，真实调用function/模块run验证：全局bootstrap失败不归因特定tx、同池非同路线、无因果证据仍UNKNOWN、metric截尾核对；函数逻辑应用于真实run，不只为test造假，至少3项反例实际改变输入可翻转/保持适当UNKNOWN。
2 run中的冻结SHA仅生成match，没有missing/mismatch时raise且缺文件会略过。补fail-closed required文件缺失/SHA不符即停止，不写真实结果；测试必须实际故意修改hash/缺文件，隔离fixture，不碰原冻结。现存11 pinned与supplemental区分，不宣称所有同样pinned。
3 bootstrap10948/460写死，改从真实metrics.bootstrap_job_counts读，missing→UNKNOWN或明确停机，不能假造已证比例；D516应从D输入算并断言预期基准，不把constant当实际分母。
4 raw_cases前10种reason全MISSING_POOL_STATE占满，没有LOCAL_STATE_NOT_INITIALIZED代表。改选每family至少1例，保留source_line/rawSHA；root要抽三大family原文。report22行数字与重跑对齐，binary/sourceUNKNOWN继续保留。
5 report标统计已证、source/engine可修因果UNKNOWN；表名same_block_pool_*实际N−3..N需要改成same_window_pool，不能误导同块。tri_venue_unknown_rows目前计reason空字符串，改实际venue缺失数。
仅小修这些，实际输出重新跑、真实测试、manifest finalize，提交新SHA并退出。测试隔离OUT_DIR避免报告被fake覆盖；保持0RPC。无需重分析新样本，不notify一级、不派其他agent。
1. **脚本里禁止预先写死任何结论性句子。** 所有结论句必须由判据变量拼装、能随数据翻转。
   明确告知「结论为负是可接受、甚至预期的结果，不要粉饰」。
2. **禁止用形容词替代计算。** 任何「一致 / 印证 / 接近 / 优于 / 充裕 / 稳健」必须紧跟数值与差值；
   做不出换算就写「无法折算，原因是 X」。
3. **判据退化要自己发现并报告。** 分母接近 0、某档 n 过小时显式标 DEGENERATE 并排除出总判，
   不得混入总裁决。

