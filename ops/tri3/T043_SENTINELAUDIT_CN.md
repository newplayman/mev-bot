# T043 报价算术与源码机制审计（二级更正）

实际证据 T025_run4_tri_decisions.jsonl 为 47,913,689 字节，SHA256 2a71313fd9894bf90b7db54d16baa5bc5b2eb926d3721d41d2aff232a4d0f1df。
56,354 条记录中 state_complete=true 为 1,144；非零腿输出 1,128，其中 1,127 条 reported gross 不等于末腿输出减报告输入。16 条全零腿输出也不满足此式；合计 1,143 条不一致，1 条一致。gross_raw=-1 共 1,143 条。两代币分别统计，禁止相加原始单位。

源码 quote_types.rs 的 SignedU256 Ord 对所测符号/幅值边界保持整数序。two_leg.rs 的 search_optimal_size 使用 -1 初值且仅更大的 probe 更新，因此真实负值 <=-1 不能更新该初值。tri_size.rs 会将 refinement 返回的 -1 同真实网格负值比较；截止后又可能采用缓存网格 quote，但保留 refinement 的 input/gross，形成不同候选字段混用。构造夹具可复现这种机制；这些证明只针对所提供源码/有限模型。

历史每行实际走过哪个分支仍 UNKNOWN：原记录缺 quote_valid、quote 输入及截止分支遥测，实际二进制与源码的独立编译对应尚未认证。计数吻合不能自动证明历史根因。替代的末腿输出减报告输入包含 199 条正数，也不能叫套利利润；缓存输入混用本身就能制造假正差值。16 条全零仅为记录事实，不能在缺二进制对应证明时叫确定 quote=None。

18 个测试包含符号比较、哨兵与截止夹具、原始数据守恒；有限 Python 模型不代替 U256/EVM 数学或真实成交。修复原型建议只从实际有效 quote 取输入、输出、gross；无报价显式 invalid，保持 state_complete 与 quote_valid 分开。T045 提供独立可审补丁，本任务不部署、不改生产。
