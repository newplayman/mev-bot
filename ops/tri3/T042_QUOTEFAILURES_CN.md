# T042 报价失败字段审计（二级更正）

只审所提供源码和历史记录，无 RPC 或部署。56,354 条记录：state_complete=true 1,144；false 55,210。complete 中腿全零 16，非零 1,128；gross=-1 1,143；其余正 gross 1。原记录正 net 0 是字段分布，不能用来否定三腿路线。

tri_runner.rs 的 state_complete 只代表池状态/窗口等前置检查，通过后仍可能 quote=None。None 分支将腿输出填零；tri_size.rs 会吞掉 quote_cycle Err 并返回 None/哨兵。此源码对应关系不等于实际二进制与历史每行分支证明：原记录没有 quote_valid、quote_error、截止时刻、quote 自身输入。16 条全零为可复核事实，实际 null-quote 数量与具体错误类别 UNKNOWN。

tri_size.rs 中 refinement 使用共享 search_optimal_size（另见 T043 two_leg.rs），其 -1 哨兵及截止后的缓存 quote 回退可能造成 input/gross/legs 不同候选混用。1,127 条非零输出且 gross=-1 是歧义候选，不能一概归类成真实负报价。pool state 与 tick window 来源分别见所供 leg_quote.rs/tick_window.rs；不将静态路径当历史时点身份认证。

9 个测试为离线守恒与模拟字段检查；模拟错误夹具不是实际错误频次。实际报价成功、可执行净利、我方 EV、成交仍 UNKNOWN。建议添加 quote_valid/quote_error/input/output/branch 标记及同一候选字段一致性，不部署或修改原始证据。
